"""Read and cache provider catalogs and normalize chat candidates.
Never persist credentials, change user selections, or send inference requests.
"""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Literal
from weakref import WeakValueDictionary

import httpx
from cryptography.exceptions import InvalidTag

from crypto import decrypt, hash_token
from registry import PROVIDER_BASE_URLS

OPENROUTER_FALLBACK = "openrouter/free"


class DiscoveryError(Exception):
    """A failed refresh must not be mistaken for an empty provider catalog."""


@dataclass(frozen=True)
class DiscoveredModel:
    provider: str
    model: str
    name: str
    pricing: Literal["free", "paid", "unknown"]
    chat_verified: bool


def _pricing(prices: object) -> Literal["free", "paid", "unknown"]:
    if not isinstance(prices, dict):
        return "unknown"
    # Negative prices can represent variable routing costs. Never advertise
    # missing, variable, or malformed pricing as free.
    if not {"prompt", "completion"} <= prices.keys():
        return "unknown"
    try:
        amounts = [Decimal(str(value)) for value in prices.values()]
    except InvalidOperation:
        return "unknown"
    if any(not amount.is_finite() or amount < 0 for amount in amounts):
        return "unknown"
    return "paid" if any(amounts) else "free"


def _normalize(provider: str, payload: object) -> list[DiscoveredModel]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise DiscoveryError(f"{provider} returned an invalid model catalog")

    models: dict[str, DiscoveredModel] = {}
    for row in payload["data"]:
        model = row.get("id") if isinstance(row, dict) else None
        if (
            not isinstance(model, str)
            or not model
            or not model.isprintable()
            or any(char.isspace() for char in model)
        ):
            raise DiscoveryError(f"{provider} returned an invalid model ID")
        if model in models:
            continue

        if provider == "openrouter":
            # The automatic fallback must never be selectable as a regular model.
            if model == OPENROUTER_FALLBACK:
                continue
            endpoints = row.get("endpoints")
            if not isinstance(endpoints, list):
                raise DiscoveryError("OpenRouter omitted model endpoint metadata")
            if "/api/v1/chat/completions" not in endpoints:
                continue
            architecture = row.get("architecture")
            if not isinstance(architecture, dict):
                raise DiscoveryError("OpenRouter omitted model architecture")
            inputs = architecture.get("input_modalities")
            outputs = architecture.get("output_modalities")
            if not isinstance(inputs, list) or not isinstance(outputs, list):
                raise DiscoveryError("OpenRouter omitted model modalities")
            if "text" not in inputs or "text" not in outputs:
                continue
            pricing = _pricing(row.get("pricing"))
        else:
            # NIM's list has no capability metadata. Exclude recognizable
            # specialized tasks and leave the remaining candidates unverified.
            task_markers = (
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
            )
            if any(marker in model.lower() for marker in task_markers):
                continue
            pricing = "unknown"

        name = row.get("name")
        models[model] = DiscoveredModel(
            provider=provider,
            model=model,
            name=name.strip() if isinstance(name, str) and name.strip() else model,
            pricing=pricing,
            chat_verified=provider == "openrouter",
        )
    return sorted(models.values(), key=lambda item: item.name.casefold())


async def discover_models(
    client: httpx.AsyncClient, provider: str, api_key: str
) -> list[DiscoveredModel]:
    if provider not in ("nim", "openrouter"):
        raise DiscoveryError("Discovery is unsupported for this provider")
    if (
        not api_key
        or not api_key.isascii()
        or not api_key.isprintable()
        or " " in api_key
    ):
        raise DiscoveryError("Invalid provider key format")
    try:
        response = await client.get(
            f"{PROVIDER_BASE_URLS[provider]}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15.0,
            follow_redirects=False,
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
        payload = response.json()
    except ValueError:
        raise DiscoveryError(f"{provider} returned invalid JSON") from None
    return _normalize(provider, payload)


CATALOG_TTL = 30 * 60
CacheKey = tuple[str, str, str]
_cache: OrderedDict[CacheKey, tuple[float, list[DiscoveredModel]]] = OrderedDict()
# Concurrent requests for one credential share a fetch. Unused locks can be collected.
_locks: WeakValueDictionary[CacheKey, asyncio.Lock] = WeakValueDictionary()


def invalidate_catalog(user_id: str, provider: str) -> None:
    for key in list(_cache):
        if key[:2] == (user_id, provider):
            _cache.pop(key, None)


async def _credential_catalog(client, user_id, provider, encrypted_key, refresh):
    key = (user_id, provider, hash_token(encrypted_key))
    requested = monotonic()
    async with _locks.setdefault(key, asyncio.Lock()):
        cached = _cache.get(key)
        if cached:
            fetched, models = cached
            if fetched >= requested or (
                not refresh and monotonic() - fetched < CATALOG_TTL
            ):
                return models, None
        try:
            api_key = decrypt(encrypted_key)
        except (InvalidTag, ValueError):
            return None, "Cannot decrypt a stored provider key"
        try:
            models = await discover_models(client, provider, api_key)
        except DiscoveryError as exc:
            if cached:
                # A failed manual refresh must not look fresh to the next reader.
                _cache[key] = (float("-inf"), cached[1])
                return cached[1], str(exc)
            return None, str(exc)
        _cache[key] = (monotonic(), models)
        if len(_cache) > 256:
            _cache.popitem(last=False)
        return models, None


@dataclass
class Catalog:
    models: list[DiscoveredModel]
    status: Literal["fresh", "stale", "partial", "error", "unsupported"]
    errors: list[str]


async def load_catalogs(
    user_id: str, keys: dict[str, list[tuple[str, str]]], *, refresh: bool = False
) -> dict[str, Catalog]:
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=8)) as client:

        async def load_provider(provider: str) -> Catalog:
            if provider not in ("nim", "openrouter"):
                return Catalog([], "unsupported", ["Discovery is not available yet"])
            results = await asyncio.gather(
                *(
                    _credential_catalog(client, user_id, provider, encrypted, refresh)
                    for _, encrypted in keys[provider]
                )
            )
            models = {}
            errors = []
            successful = 0
            has_cache = False
            for rows, error in results:
                if error:
                    errors.append(error)
                    has_cache |= rows is not None
                else:
                    successful += 1
                for row in rows or []:
                    models.setdefault(row.model, row)
            if not errors:
                status = "fresh"
            elif successful:
                status = "partial"
            else:
                status = "stale" if has_cache else "error"
            return Catalog(
                sorted(models.values(), key=lambda m: m.name.casefold()), status, errors
            )

        catalogs = await asyncio.gather(*(load_provider(provider) for provider in keys))
        return dict(zip(keys, catalogs))
