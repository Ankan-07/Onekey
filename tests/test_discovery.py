"""Test discovery against simulated provider responses.
Never use real credentials or contact provider APIs here.
"""

import asyncio

import httpx
import pytest

from discovery import DiscoveryError, discover_models


def fetch(provider, response, key="test-key"):
    def handler(request):
        assert request.method == "GET"
        assert request.headers["authorization"] == "Bearer test-key"
        urls = {
            "nim": "https://integrate.api.nvidia.com/v1/models",
            "openrouter": "https://openrouter.ai/api/v1/models",
        }
        assert str(request.url) == urls[provider]
        if isinstance(response, Exception):
            raise response
        return response

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await discover_models(client, provider, key)

    return asyncio.run(run())


def catalog(*rows):
    return httpx.Response(200, json={"data": list(rows)})


def chat(model, **fields):
    return {
        "id": model,
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "endpoints": ["/api/v1/chat/completions"],
        **fields,
    }


def test_openrouter_preserves_ids_and_reserves_fallback():
    model = "vendor/new-it:free"
    rows = fetch(
        "openrouter",
        catalog(
            chat(model, name="New", pricing={"prompt": "0", "completion": "0.0"}),
            chat(model),
            chat("openrouter/free"),
            chat("vendor/other", endpoints=["/api/v1/responses"]),
            chat(
                "vendor/image",
                architecture={
                    "input_modalities": ["text"],
                    "output_modalities": ["image"],
                },
            ),
        ),
    )
    assert len(rows) == 1
    assert rows[0].model == model and rows[0].name == "New"
    assert rows[0].chat_verified and rows[0].pricing == "free"


@pytest.mark.parametrize(
    "price,expected",
    [
        ({"prompt": "0", "completion": "0.0001"}, "paid"),
        ({"prompt": "0", "completion": "0", "request": "1"}, "paid"),
        ({"prompt": "-1", "completion": "-1"}, "unknown"),
        ({"prompt": "NaN", "completion": "0"}, "unknown"),
        ({"prompt": "invalid", "completion": "0"}, "unknown"),
        ({"prompt": "0"}, "unknown"),
        (None, "unknown"),
    ],
)
def test_pricing_never_assumes_free_from_suffix(price, expected):
    rows = fetch("openrouter", catalog(chat("example:free", pricing=price)))
    assert rows[0].pricing == expected


def test_nim_is_unverified_and_filters_specialized_tasks():
    rows = fetch(
        "nim",
        catalog(
            {"id": "vendor/new"},
            {"id": "vendor/embedding"},
            {"id": "vendor/reranker"},
            {"id": "vendor/safety-guard"},
        ),
    )
    assert [row.model for row in rows] == ["vendor/new"]
    assert rows[0].pricing == "unknown" and not rows[0].chat_verified


def test_valid_empty_catalog():
    assert fetch("nim", catalog()) == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, text="test-key"),
        httpx.Response(429),
        httpx.Response(302, headers={"location": "https://example.org"}),
        httpx.ReadTimeout("test-key"),
        httpx.Response(200, text="invalid json"),
        httpx.Response(200, json={"data": None}),
        catalog({"id": "valid"}, {"id": ""}),
        catalog(None),
    ],
)
def test_failure_is_explicit_and_redacted(response):
    with pytest.raises(DiscoveryError) as error:
        fetch("nim", response)
    assert "test-key" not in str(error.value)


def test_missing_capabilities_are_not_an_empty_catalog():
    with pytest.raises(DiscoveryError, match="endpoint metadata"):
        fetch("openrouter", catalog({"id": "example"}))
    with pytest.raises(DiscoveryError, match="modalities"):
        fetch("openrouter", catalog(chat("example", architecture={})))


def test_invalid_inputs_rejected_before_request():
    with pytest.raises(DiscoveryError, match="unsupported"):
        fetch("unknown", catalog())
    with pytest.raises(DiscoveryError, match="key format"):
        fetch("nim", catalog(), "invalid\nkey")
