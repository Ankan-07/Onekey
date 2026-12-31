# tests/test_inference.py — unit and integration tests for Module 7c inference endpoints.
# Responsible for verifying authentication, provider key enforcement, rate limiting, and request payload routing across /v1/ endpoints.
# Must NEVER issue actual network requests to live LLM providers (uses mock router calls).

import json
import os
import httpx
from unittest.mock import AsyncMock, patch
import pytest

os.environ.setdefault("MASTER_SECRET", "test-master-secret-key-1234567890")
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from fastapi.testclient import TestClient
from main import app
from models import Base, OneKey, ProviderKey, User, UserModel, UserPreference, SessionLocal, engine
from router import RouteResult, Attempt
from crypto import encrypt, hash_token


@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


client = TestClient(app)


def _create_user_and_key():
    from models import SessionLocal
    db = SessionLocal()
    user = User(id="user_test_1", api_key="hash_legacy_1")
    db.add(user)

    raw_token = "ok-test-token-12345"
    key_hash = hash_token(raw_token)
    ok_key = OneKey(
        user_id="user_test_1",
        label="primary",
        key_hash=key_hash,
        masked="ok-tes...2345",
        is_primary=True,
    )
    db.add(ok_key)
    db.commit()
    db.close()
    return raw_token, "user_test_1"


def _add_provider_key(user_id: str, provider: str = "groq"):
    from models import SessionLocal
    db = SessionLocal()
    enc = encrypt("groq-secret-key-123")
    pk = ProviderKey(user_id=user_id, provider=provider, key_label="default", encrypted_key=enc)
    db.add(pk)
    db.commit()
    db.close()


def _select_models(user_id):
    with SessionLocal.begin() as db:
        for name, flags in (
            ("chosen", {}),
            ("old", {"available": False}),
            ("off", {"enabled": False}),
            ("excluded", {}),
            ("legacy-override", {"is_custom": False}),
        ):
            db.add(UserModel(
                user_id=user_id, model_entry=f"groq/{name}", tier="low",
                is_custom=flags.get("is_custom", True), enabled=flags.get("enabled", True),
                available=flags.get("available"),
            ))
        db.add(UserPreference(user_id=user_id, excluded_models=["groq/excluded"]))


def test_authenticated_catalog_and_routing_share_selection_rules():
    token, uid = _create_user_and_key()
    _add_provider_key(uid)
    _select_models(uid)
    response = client.get("/v1/models", headers={"Authorization": f"Bearer {token}"})
    assert [m["id"] for m in response.json()["data"] if m["owned_by"] == "groq"] == ["groq/chosen"]
    assert all(not entries for entries in client.get("/models").json()["tiers"].values())


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("scenario", ["empty", "success", "retired", "failed", "excluded"])
def test_free_fallback_through_chat_endpoint(stream, scenario):
    token, uid = _create_user_and_key()
    _add_provider_key(uid, "openrouter")
    if scenario in ("success", "retired", "failed"):
        _add_provider_key(uid, "nim")
        with SessionLocal.begin() as db:
            db.add(ProviderKey(user_id=uid, provider="nim", key_label="backup",
                               encrypted_key=encrypt("second-test-key")))
            db.add(UserModel(user_id=uid, model_entry="nim/vendor/personal",
                             tier="low", is_custom=True))
            db.add(UserPreference(user_id=uid, preferred_providers=["openrouter"]))
    elif scenario == "excluded":
        with SessionLocal.begin() as db:
            db.add(UserPreference(user_id=uid, excluded_providers=["openrouter"]))

    sent = []

    def upstream(request):
        model = json.loads(request.content)["model"]
        sent.append(model)
        if model == "vendor/personal":
            assert request.url.host == "integrate.api.nvidia.com"
            if scenario != "success":
                return httpx.Response(410, text="model retired")
        else:
            assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
            assert model == "openrouter/free"
            if scenario == "failed":
                return httpx.Response(429, text="rate limited")
        if stream:
            return httpx.Response(200, text="data: [DONE]\n\n")
        return httpx.Response(200, json={"model": model, "choices": []})

    transport = httpx.MockTransport(upstream)
    with patch("router.httpx.AsyncClient", return_value=httpx.AsyncClient(transport=transport)), patch(
        "main._cooling_down_providers", return_value={"nim"}
    ):
        response = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={"model": "onekey-high", "stream": stream,
                  "messages": [{"role": "user", "content": "hello"}]},
        )
    if scenario == "excluded":
        assert response.status_code == 409 and not sent
        return
    expected = [] if scenario == "empty" else ["vendor/personal"]
    if scenario != "success":
        expected.append("openrouter/free")
    assert sent == expected
    if scenario == "failed":
        assert response.status_code == 502
        failures = response.json()["error"]["failed_attempts"]
        assert [attempt["status"] for attempt in failures] == [410, 429]
        assert failures[-1]["model"] == "openrouter/free"
    else:
        assert response.status_code == 200
        if stream:
            assert "data: [DONE]" in response.text
            assert response.headers["X-Onekey-Model"].endswith(expected[-1])
        else:
            assert response.json()["model"] == expected[-1]


def test_inference_no_auth_returns_401():
    r1 = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r1.status_code == 401
    assert r1.json()["error"]["type"] == "authentication_error"

    r2 = client.post("/v1/responses", json={"input": "hi"})
    assert r2.status_code == 401
    assert r2.json()["error"]["type"] == "authentication_error"

    r3 = client.post("/v1/messages", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r3.status_code == 401


def test_inference_no_provider_keys_returns_400():
    token, _ = _create_user_and_key()
    headers = {"Authorization": f"Bearer {token}"}

    r = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hi"}]},
        headers=headers,
    )
    assert r.status_code == 400
    assert "No provider keys configured" in r.json()["error"]["message"]


def test_chat_completions_non_streaming_success():
    token, user_id = _create_user_and_key()
    _add_provider_key(user_id, "groq")
    _select_models(user_id)

    fake_result = RouteResult(
        data={
            "id": "chatcmpl-123",
            "object": "chat.completion",
            "choices": [{"message": {"role": "assistant", "content": "Hello!"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        },
        model_entry="groq/llama-3.1-8b-instant",
        provider="groq",
        upstream_model="llama-3.1-8b-instant",
        attempts=[Attempt("groq/llama-3.1-8b-instant", "groq", 200, None, "default")],
    )

    with patch("main.route_chat_completion", new_callable=AsyncMock) as mock_route:
        mock_route.return_value = fake_result
        r = client.post(
            "/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200
        assert r.json()["choices"][0]["message"]["content"] == "Hello!"
        assert mock_route.await_args.kwargs["models"] == ["groq/chosen"]


def test_responses_endpoint_success():
    token, user_id = _create_user_and_key()
    _add_provider_key(user_id, "groq")
    _select_models(user_id)

    fake_result = RouteResult(
        data={
            "id": "chatcmpl-456",
            "object": "chat.completion",
            "choices": [{"message": {"role": "assistant", "content": "Responses output"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
        },
        model_entry="groq/llama-3.1-8b-instant",
        provider="groq",
        upstream_model="llama-3.1-8b-instant",
        attempts=[Attempt("groq/llama-3.1-8b-instant", "groq", 200, None, "default")],
    )

    with patch("main.route_chat_completion", new_callable=AsyncMock) as mock_route:
        mock_route.return_value = fake_result
        r = client.post(
            "/v1/responses",
            json={"model": "gpt-4o", "input": "Hello Codex"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200
        body = r.json()
        assert "output" in body
        assert mock_route.await_args.kwargs["models"] == ["groq/chosen"]


def test_messages_endpoint_success():
    token, user_id = _create_user_and_key()
    _add_provider_key(user_id, "groq")
    _select_models(user_id)

    fake_result = RouteResult(
        data={
            "id": "chatcmpl-789",
            "object": "chat.completion",
            "choices": [{"message": {"role": "assistant", "content": "Anthropic response"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 6, "total_tokens": 14},
        },
        model_entry="groq/llama-3.1-8b-instant",
        provider="groq",
        upstream_model="llama-3.1-8b-instant",
        attempts=[Attempt("groq/llama-3.1-8b-instant", "groq", 200, None, "default")],
    )

    with patch("main.route_chat_completion", new_callable=AsyncMock) as mock_route:
        mock_route.return_value = fake_result
        r = client.post(
            "/v1/messages",
            json={"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "Hi Claude"}]},
            headers={"x-api-key": token},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["type"] == "message"
        assert body["id"].startswith("msg_")
        assert mock_route.await_args.kwargs["models"] == ["groq/chosen"]


def test_count_tokens_endpoint():
    token, _ = _create_user_and_key()
    r = client.post(
        "/v1/messages/count_tokens",
        json={"messages": [{"role": "user", "content": "Hello world token count test"}]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200
    assert "input_tokens" in r.json()
    assert r.json()["input_tokens"] >= 1
