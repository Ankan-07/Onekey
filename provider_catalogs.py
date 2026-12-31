"""Read provider-specific model list formats and pagination.
Never accept an upstream URL from a user or send an inference request.
"""

import httpx

from registry import provider_base_url


class DiscoveryError(Exception):
    """An incomplete response must never replace a user's previous list."""


async def _get(
    client: httpx.AsyncClient, provider: str, url: str, headers: dict, params: dict
):
    try:
        response = await client.get(
            url, headers=headers, params=params, timeout=15.0, follow_redirects=False
        )
    except httpx.RequestError as exc:
        raise DiscoveryError(
            f"{provider} discovery failed ({type(exc).__name__})"
        ) from None
    if not response.is_success:
        raise DiscoveryError(
            f"{provider} discovery returned HTTP {response.status_code}"
        )
    try:
        return response.json()
    except ValueError:
        raise DiscoveryError(f"{provider} returned invalid JSON") from None


async def fetch_catalog(
    client: httpx.AsyncClient, provider: str, api_key: str, account_id: str | None
):
    try:
        base = provider_base_url(provider, account_id)
    except ValueError as exc:
        raise DiscoveryError(str(exc)) from None
    url = base + "/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    params = {}
    if provider == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        headers = {"x-goog-api-key": api_key}
        params = {"pageSize": 100}
    elif provider == "cohere":
        url = "https://api.cohere.com/v1/models"
        params = {"endpoint": "chat", "page_size": 100}
    elif provider == "cf":
        url = base.removesuffix("/v1") + "/models/search"
        params = {"task": "Text Generation", "page": 1, "per_page": 100}

    rows = []
    seen = set()
    for page in range(1, 51):
        data = await _get(client, provider, url, headers, params)
        if provider == "together" and isinstance(data, list):
            return {"data": data}
        if not isinstance(data, dict):
            raise DiscoveryError(f"Invalid {provider} model catalog")
        if provider not in ("gemini", "cohere", "cf"):
            return data

        if provider == "cf":
            if data.get("success") is False:
                raise DiscoveryError("Cloudflare returned an unsuccessful catalog")
            items = data.get("result", data.get("data"))
        else:
            items = data.get("models")
        if not isinstance(items, list) or not all(isinstance(m, dict) for m in items):
            raise DiscoveryError(f"Invalid {provider} model list")
        for item in items:
            name = item.get("name")
            if not isinstance(name, str) or not name:
                raise DiscoveryError(f"Missing {provider} model name")
            if provider == "gemini":
                methods = item.get("supportedGenerationMethods")
                if not isinstance(methods, list):
                    raise DiscoveryError("Missing Gemini model capabilities")
                if "generateContent" not in methods:
                    continue
                name = name.removeprefix("models/")
            elif provider == "cohere":
                endpoints = item.get("endpoints", ["chat"])
                if not isinstance(endpoints, list):
                    raise DiscoveryError("Invalid Cohere endpoint metadata")
                if "chat" not in endpoints:
                    continue
            rows.append({"id": name, "name": item.get("displayName", name)})

        if provider == "cf":
            info = data.get("result_info") or {}
            total = info.get("total_pages") if isinstance(info, dict) else None
            if (isinstance(total, int) and page >= total) or (
                total is None and len(items) < 100
            ):
                break
            params["page"] = page + 1
        else:
            token = data.get(
                "nextPageToken" if provider == "gemini" else "next_page_token"
            )
            if not token:
                break
            if not isinstance(token, str) or token in seen:
                raise DiscoveryError(f"Invalid {provider} page token")
            seen.add(token)
            params["pageToken" if provider == "gemini" else "page_token"] = token
    else:
        raise DiscoveryError(f"Incomplete {provider} catalog after 50 pages")
    return {"data": rows}


def chat_candidate(provider: str, row: dict) -> tuple[bool, bool]:
    """Return eligibility and whether the provider confirms chat capability."""
    if row.get("active") is False or row.get("deprecated") is True:
        return False, False
    if provider == "together":
        if not isinstance(row.get("type"), str):
            raise DiscoveryError("Missing Together model type")
        return row.get("type") == "chat", True
    if provider == "mistral":
        caps = row.get("capabilities")
        if not isinstance(caps, dict) or not isinstance(
            caps.get("completion_chat"), bool
        ):
            raise DiscoveryError("Missing Mistral chat capability")
        return caps["completion_chat"], True
    if provider == "hf":
        providers = row.get("providers")
        if isinstance(providers, list) and not any(
            isinstance(p, dict) and p.get("status") == "live" for p in providers
        ):
            return False, False
        return True, True
    if provider == "cohere":
        return True, True
    # Some catalogs include embeddings, speech, and other specialist tasks
    # without a capability field. Label the remaining candidates unverified.
    markers = (
        "embed",
        "rerank",
        "guard",
        "detector",
        "clip",
        "pii",
        "calibration",
        "decision",
        "decider",
        "transcri",
        "reward",
        "whisper",
        "tts",
        "image-generation",
        "text-to-image",
        "imagen-",
        "native-audio",
        "-image-",
    )
    return not any(marker in row["id"].lower() for marker in markers), False
