"""Exercise authenticated discovery and selection in isolated SQLite.
Never call real provider services or use production keys.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import discovery
from main import app, get_db, require_jwt, update_user_model, UpdateUserModelRequest
from models import Base, User, UserModel


@pytest.fixture
def api(monkeypatch):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as db:
        db.add_all([User(id=uid, api_key=uid) for uid in ("a", "b")])

    def isolated_db():
        with sessions() as db:
            yield db

    calls = []

    async def fake(client, provider, api_key, account_id=None):
        calls.append((provider, api_key))
        if api_key == "broken":
            raise discovery.DiscoveryError("Provider unavailable")
        return [
            discovery.DiscoveredModel(provider, name, name, "free", True)
            for name in ("vendor/one", "vendor/two", "vendor/three")
        ]

    monkeypatch.setattr(discovery, "discover_models", fake)
    monkeypatch.setattr(discovery, "_cache", discovery.OrderedDict())
    monkeypatch.setitem(app.dependency_overrides, get_db, isolated_db)
    monkeypatch.setitem(app.dependency_overrides, require_jwt, lambda: "a")
    with TestClient(app) as client:
        yield client, calls
    engine.dispose()


def connect(client, key="sample", provider="nim", label="default", user="a"):
    r = client.post(
        f"/users/{user}/keys",
        json={"api_key": key, "provider": provider, "key_label": label},
    )
    assert r.status_code == 200, r.text
    return r.json()["key_id"]


DISCOVER = "/users/a/models/discover"
REFRESH = "/users/a/models/refresh"


def test_cache_isolation_expiration_and_invalidation(api, monkeypatch):
    client, calls = api
    assert client.get(DISCOVER).json()["providers"] == {}
    assert client.get("/users/b/models/discover").status_code == 403
    assert client.post("/users/b/models/refresh").status_code == 403
    connect(client)
    start = discovery.monotonic()
    first = client.get(DISCOVER)
    assert "sample" not in first.text
    assert first.json()["providers"]["nim"]["status"] == "fresh"
    assert client.get(DISCOVER).json() == first.json()
    assert len(calls) == 1
    monkeypatch.setattr(discovery, "monotonic", lambda: start + 1801)
    client.get(DISCOVER)
    assert len(calls) == 2
    key_id = connect(client, "replacement")
    client.get(DISCOVER)
    assert calls[-1] == ("nim", "replacement")
    client.delete(f"/users/a/keys/{key_id}")
    assert client.get(DISCOVER).json()["providers"] == {}
    assert not discovery._cache
    monkeypatch.delitem(app.dependency_overrides, require_jwt)
    assert client.get(DISCOVER).status_code == 401


def test_manual_refresh_retains_previous_catalog(api, monkeypatch):
    client, calls = api
    connect(client)
    rows = client.get(DISCOVER).json()["providers"]["nim"]["models"]
    client.post(REFRESH)
    assert len(calls) == 2

    async def unavailable(*args):
        raise discovery.DiscoveryError("Provider unavailable")

    monkeypatch.setattr(discovery, "discover_models", unavailable)
    stale = client.post(REFRESH).json()["providers"]["nim"]
    assert stale["status"] == "stale" and stale["models"] == rows
    assert stale["errors"]
    assert client.get(DISCOVER).json()["providers"]["nim"]["status"] == "stale"
    assert client.post(TIER, json={"models": [ONE]}).status_code == 503


def test_partial_failure_and_other_providers(api):
    client, _ = api
    connect(client, "broken")
    connect(client, "sample", label="secondary")
    connect(client, "broken", "openrouter")
    connect(client, "sample", "groq")
    providers = client.get(DISCOVER).json()["providers"]
    assert providers["nim"]["status"] == "partial"
    assert len(providers["nim"]["models"]) == 3
    assert providers["openrouter"]["status"] == "error"
    assert providers["groq"]["status"] == "fresh"


def test_cloudflare_requires_account_and_resets_catalog_on_change(api, monkeypatch):
    client, _ = api
    path = "/users/a/keys"
    body = {"provider": "cf", "api_key": "example"}
    assert client.post(path, json=body).status_code == 400
    assert client.post(path, json={**body, "account_id": "../other"}).status_code == 400
    accounts = []

    async def fake(client, provider, api_key, account_id):
        accounts.append(account_id)
        return []

    monkeypatch.setattr(discovery, "discover_models", fake)
    for account in ["a" * 32, "b" * 32]:
        assert (
            client.post(path, json={**body, "account_id": account}).status_code == 200
        )
        assert account not in client.get(path).text
        assert client.get(DISCOVER).json()["providers"]["cf"]["status"] == "fresh"
    assert accounts == ["a" * 32, "b" * 32]


MODELS = "/users/a/models"
TIER = MODELS + "/tier"
ONE = {"provider": "nim", "model": "vendor/one"}
TWO = {"provider": "nim", "model": "vendor/two"}


def test_bulk_move_reorder_disable_and_delete(api):
    client, calls = api
    connect(client)
    client.get(DISCOVER)
    response = client.post(TIER, json={"models": [ONE, TWO]})
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    one, two = response.json()["models"]
    assert one["tier"] == "medium" and two["priority"] == 2
    assert one["model_entry"] == "nim/vendor/one"
    url = MODELS + "/" + two["id"]
    assert client.put(url, json={"priority": 1, "enabled": False}).status_code == 200
    rows = client.get(MODELS).json()["models"]["medium"]
    assert [r["priority"] for r in rows] == [1, 2]
    assert rows[0]["id"] == two["id"] and not rows[0]["enabled"]
    third = client.post(
        MODELS, json={"provider": "nim", "model_id": "vendor/three", "tier": "high"}
    )
    assert third.status_code == 200
    assert client.put(url, json={"tier": "high"}).status_code == 200
    tiers = client.get(MODELS).json()["models"]
    assert tiers["high"][1]["id"] == two["id"]
    assert not tiers["high"][1]["enabled"]
    assert tiers["medium"][0]["priority"] == 1
    assert client.delete(url).status_code == 200
    assert client.delete(url).status_code == 404
    assert len(client.get(MODELS).json()["models"]["high"]) == 1


def test_batch_is_atomic_and_validated(api):
    client, _ = api
    assert client.post(TIER, json={"models": [ONE]}).status_code == 400
    connect(client)
    connect(client, provider="openrouter")
    for items, status in [
        ([], 422),
        ([ONE, ONE], 409),
        ([ONE, dict(TWO, model="missing")], 400),
        ([ONE, {"provider": "openrouter", "model": "openrouter/free"}], 400),
    ]:
        assert client.post(TIER, json={"models": items}).status_code == status
    assert client.get(MODELS).json()["models"]["medium"] == []
    assert client.post(TIER, json={"models": [ONE]}).status_code == 200
    assert (
        client.post(TIER, json={"models": [TWO, ONE], "tier": "high"}).status_code
        == 409
    )
    assert client.get(MODELS).json()["models"]["high"] == []


def test_user_isolation_and_multiple_providers(api, monkeypatch):
    client, calls = api
    connect(client)
    connect(client, provider="openrouter")
    result = client.post(TIER, json={"models": [ONE, dict(ONE, provider="openrouter")]})
    first, second = result.json()["models"]
    assert second["model_entry"] == "openrouter/vendor/one"
    monkeypatch.setitem(app.dependency_overrides, require_jwt, lambda: "b")
    assert client.post(TIER, json={"models": [ONE]}).status_code == 403
    other = "/users/b/models/" + first["id"]
    assert client.put(other, json={"enabled": False}).status_code == 404
    assert client.delete(other).status_code == 404
    connect(client, user="b")
    assert (
        client.post("/users/b/models/tier", json={"models": [ONE]}).status_code == 200
    )
    assert calls.count(("nim", "sample")) == 2


def test_refresh_tracks_availability_without_removing_selections(api, monkeypatch):
    client, _ = api
    key_id = connect(client)
    assert client.post(TIER, json={"models": [ONE]}).status_code == 200

    def selected():
        return client.get(MODELS).json()["models"]["medium"][0]

    original = discovery.discover_models

    async def empty(*args):
        return []

    async def failed(*args):
        raise discovery.DiscoveryError("unavailable")

    monkeypatch.setattr(discovery, "discover_models", failed)
    client.post(REFRESH)
    assert selected()["available"] is True
    monkeypatch.setattr(discovery, "discover_models", empty)
    client.post(REFRESH)
    assert selected()["available"] is False
    monkeypatch.setattr(discovery, "discover_models", original)
    client.post(REFRESH)
    assert selected()["available"] is True
    client.delete(f"/users/a/keys/{key_id}")
    assert selected()["available"] is None and not selected()["provider_connected"]


def test_personal_routing_after_move_disable_and_disconnect(api):
    from main import _routing_models

    client, _ = api
    key = connect(client)
    response = client.post(TIER, json={"models": [ONE]})
    url = MODELS + "/" + response.json()["models"][0]["id"]

    def candidates(effort, connected):
        for db in app.dependency_overrides[get_db]():
            return _routing_models(db, "a", effort, connected)

    assert candidates("medium", {"nim"}) == ["nim/vendor/one"]
    assert client.put(url, json={"tier": "high"}).status_code == 200
    assert candidates("medium", {"nim"}) == []
    assert candidates("high", {"nim"}) == ["nim/vendor/one"]
    assert client.put(url, json={"enabled": False}).status_code == 200
    assert candidates("high", {"nim"}) == []
    assert client.delete(f"/users/a/keys/{key}").status_code == 200
    assert candidates("high", set()) == []


def test_concurrent_reads_share_one_fetch(monkeypatch):
    from crypto import encrypt

    calls = []

    async def slow(*args):
        calls.append(True)
        await asyncio.sleep(0)
        return []

    monkeypatch.setattr(discovery, "discover_models", slow)
    monkeypatch.setattr(discovery, "_cache", discovery.OrderedDict())

    async def run():
        keys = {"nim": [("primary", encrypt("sample"))]}
        return await asyncio.gather(
            *(discovery.load_catalogs("a", keys) for _ in range(3))
        )

    results = asyncio.run(run())
    assert len(calls) == 1
    assert all(result["nim"].status == "fresh" for result in results)


def test_simultaneous_moves_append_to_distinct_positions(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'concurrent.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as db:
        db.add(User(id="owner", api_key="example"))
        db.add_all(
            [
                UserModel(
                    id=i,
                    user_id="owner",
                    model_entry=f"nim/test-{i}",
                    is_custom=True,
                    tier="low",
                    priority=i,
                )
                for i in (1, 2)
            ]
        )
    start = Barrier(2, timeout=10)

    def move(model_id):
        with sessions() as db:
            start.wait()
            return update_user_model(
                UpdateUserModelRequest(tier="high"), model_id, "owner", db
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert all(result["updated"] for result in pool.map(move, [1, 2]))
        with sessions() as db:
            moved = db.query(UserModel).filter_by(tier="high").all()
            assert sorted(row.priority for row in moved) == [1, 2]
    finally:
        engine.dispose()
