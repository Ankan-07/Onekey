"""Check provider catalog formats, pagination and account-specific requests.
Never contact external services or load real credentials.
"""

import json

import httpx
import pytest

from crypto import encrypt
from discovery import DiscoveryError, discover_models
from router import open_stream, route_chat_completion


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider, payload",
    [
        (
            "groq",
            {
                "data": [
                    {"id": "demo"},
                    {"id": "whisper-v3"},
                    {"id": "old", "active": False},
                ]
            },
        ),
        (
            "sambanova",
            {"data": [{"id": "demo", "pricing": {"prompt": "1", "completion": "2"}}]},
        ),
        ("deepseek", {"data": [{"id": "demo"}]}),
        ("cerebras", {"data": [{"id": "demo"}]}),
        (
            "hf",
            {
                "data": [
                    {"id": "demo", "providers": [{"status": "live"}]},
                    {"id": "down", "providers": []},
                ]
            },
        ),
        (
            "mistral",
            {
                "data": [
                    {"id": "demo", "capabilities": {"completion_chat": True}},
                    {"id": "other", "capabilities": {"completion_chat": False}},
                ]
            },
        ),
        (
            "together",
            [
                {"id": "demo", "type": "chat", "pricing": {"input": 1, "output": 1}},
                {"id": "other", "type": "image"},
            ],
        ),
    ],
)
async def test_catalog_formats(provider, payload):
    def handler(request):
        assert request.url.path.endswith("/models")
        assert request.headers["authorization"] == "Bearer sample"
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rows = await discover_models(client, provider, "sample")
    assert [row.model for row in rows] == ["demo"]
    if provider in ("sambanova", "together"):
        assert rows[0].pricing == "paid"


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["gemini", "cf", "cohere"])
async def test_paginated_catalog(provider):
    calls = []
    account = "f" * 32

    def handler(request):
        calls.append(request)
        page = len(calls)
        assert page <= 2
        name = f"demo-{page}"
        if provider == "cf":
            assert request.url.path == f"/client/v4/accounts/{account}/ai/models/search"
            assert request.url.params["task"] == "Text Generation"
            assert request.url.params["page"] == str(page)
            data = {
                "success": True,
                "result": [{"name": name}],
                "result_info": {"total_pages": 2},
            }
        elif provider == "gemini":
            assert request.headers["x-goog-api-key"] == "sample"
            assert "sample" not in str(request.url)
            data = {
                "models": [
                    {
                        "name": "models/" + name,
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/other",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ]
            }
            if page == 1:
                data["nextPageToken"] = "abc"
            else:
                assert request.url.params["pageToken"] == "abc"
        else:
            assert request.url.params["endpoint"] == "chat"
            data = {"models": [{"name": name, "endpoints": ["chat"]}]}
            if page == 1:
                data["next_page_token"] = "abc"
            else:
                assert request.url.params["page_token"] == "abc"
        return httpx.Response(200, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rows = await discover_models(
            client, provider, "sample", account if provider == "cf" else None
        )
    assert [row.model for row in rows] == ["demo-1", "demo-2"]


@pytest.mark.asyncio
async def test_incomplete_catalog_fails_closed():
    def handler(request):
        return httpx.Response(200, json={"models": [], "next_page_token": "repeat"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DiscoveryError, match="page token"):
            await discover_models(client, "cohere", "sample")
        with pytest.raises(DiscoveryError, match="account ID"):
            await discover_models(client, "cf", "sample")


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
async def test_cloudflare_routes_to_correct_account(monkeypatch, stream):
    account = "c" * 32

    def handler(request):
        assert (
            request.url.path == f"/client/v4/accounts/{account}/ai/v1/chat/completions"
        )
        assert json.loads(request.content)["model"] == "@cf/demo"
        return httpx.Response(200, json={"choices": []})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)
    route = open_stream if stream else route_chat_completion
    result = await route(
        models=["cf/@cf/demo"],
        body={"messages": []},
        provider_keys={"cf": [("demo", encrypt("sample"), account)]},
        deprioritized_providers=None,
    )
    assert result.provider == "cf"
    if stream:
        await result.response.aclose()
        await result.client.aclose()
