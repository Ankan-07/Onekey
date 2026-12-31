"""Model tier registry and provider base URLs.

Each model is identified by a canonical id of the form "<provider>/<model>"
(or just "<model>" for providers with a single obvious id space). The helper
``parse_model`` splits an entry into (provider, upstream_model_name) where
``upstream_model_name`` is what we actually send to the provider's API.
"""

import re
from typing import Any, Dict, Sequence, Tuple

# Label, encrypted token, and (for Cloudflare) an account-specific URL segment.
Credential = tuple[str, str] | tuple[str, str, str | None]

# Provider catalog — the single source of truth for provider metadata. Kept as
# a per-provider dict (not just a URL) so it can be partially overridden per-user
# later (e.g. a user-supplied base_url) without changing this structure.
PROVIDERS: Dict[str, Dict[str, Any]] = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "openai_compatible": True,
    },
    "groq": {"base_url": "https://api.groq.com/openai/v1", "openai_compatible": True},
    "cerebras": {"base_url": "https://api.cerebras.ai/v1", "openai_compatible": True},
    "mistral": {"base_url": "https://api.mistral.ai/v1", "openai_compatible": True},
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "openai_compatible": True},
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "openai_compatible": True,
    },
    "together": {"base_url": "https://api.together.xyz/v1", "openai_compatible": True},
    "cohere": {
        "base_url": "https://api.cohere.ai/compatibility/v1",
        "openai_compatible": True,
    },
    "nim": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "openai_compatible": True,
    },
    "sambanova": {"base_url": "https://api.sambanova.ai/v1", "openai_compatible": True},
    "hf": {"base_url": "https://router.huggingface.co/v1", "openai_compatible": True},
    "cf": {
        "base_url": "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
        "openai_compatible": True,
    },
}

# Convenience map provider -> base_url, derived from the catalog. Kept for the
# router and existing callers.
PROVIDER_BASE_URLS: Dict[str, str] = {p: m["base_url"] for p, m in PROVIDERS.items()}


def provider_base_url(provider: str, account_id: str | None = None) -> str:
    url = PROVIDER_BASE_URLS[provider]
    if provider == "cf":
        if not account_id or not re.fullmatch(r"[a-fA-F0-9]{32}", account_id):
            raise ValueError(
                "Save the Cloudflare key again with its 32-character account ID."
            )
        return url.format(account_id=account_id)
    return url


# The set of providers a user may register keys for.
SUPPORTED_PROVIDERS = sorted(PROVIDERS.keys())


def provider_catalog(overrides=None):
    if overrides is None:
        overrides = {}

    out = {}

    for provider in PROVIDERS:
        meta = PROVIDERS[provider]

        # Make a copy of the provider's metadata
        merged = meta.copy()

        # Apply overrides if they exist
        if provider in overrides:
            merged.update(overrides[provider])

        out[provider] = merged

    return out


TIER_ORDER = ("high", "medium", "low")
OPENROUTER_FALLBACK = "openrouter/free"

# Map a model entry's leading token to its provider when there's no "/" prefix.
# These are the "bare" model name prefixes that imply a provider.
_BARE_PREFIX_TO_PROVIDER = {
    "gemini": "gemini",
    "mistral": "mistral",
}


def parse_model(entry: str) -> Tuple[str, str]:
    """Return (provider, upstream_model_name) for a registry entry.

    Entries with an explicit "<provider>/<model>" form are split on the first
    slash. The provider prefix is stripped; everything after it is forwarded
    upstream verbatim. For OpenRouter this means the full vendor path and the
    ``:free`` suffix are preserved (e.g. "openrouter/openai/gpt-oss-20b:free"
    -> provider "openrouter", model "openai/gpt-oss-20b:free"), which is exactly
    what OpenRouter's API expects.

    Bare entries are mapped to a provider by their leading token.
    """
    # For this virtual model, the provider prefix is part of the upstream ID.
    if entry == OPENROUTER_FALLBACK:
        return "openrouter", OPENROUTER_FALLBACK
    if "/" in entry:
        provider, model = entry.split("/", 1)
        if provider in PROVIDER_BASE_URLS:
            return provider, model

    leading = entry.split("-", 1)[0]
    provider = _BARE_PREFIX_TO_PROVIDER.get(leading)
    if provider is None:
        raise ValueError(f"Cannot resolve provider for model entry: {entry!r}")
    return provider, entry


def effective_cascade(
    selections: Sequence[dict],
    effort: str,
    connected: set[str],
    *,
    excluded_models: Sequence[str] = (),
    excluded_providers: Sequence[str] = (),
    preferred_providers: Sequence[str] = (),
) -> list[str]:
    """Cascade down through personal selections, then use the eligible free router."""
    if effort not in TIER_ORDER:
        raise ValueError(f"Unknown effort {effort!r}")

    tiers = TIER_ORDER[TIER_ORDER.index(effort) :]
    allowed = connected.difference(excluded_providers)
    by_tier = {tier: [] for tier in tiers}
    for selection in selections:
        tier = selection["tier"]
        if tier not in by_tier or not selection["enabled"]:
            continue
        # Unknown availability is common after key rotation or before discovery.
        if selection["available"] is False:
            continue
        entry = selection["model_entry"]
        provider, model = parse_model(entry)
        if provider == "openrouter" and model == OPENROUTER_FALLBACK:
            continue
        if provider not in allowed or entry in excluded_models:
            continue
        by_tier[tier].append((selection["priority"], entry))

    ordered = []
    seen = set()
    for tier in tiers:
        for _, entry in sorted(by_tier[tier], key=lambda item: item[0]):
            if entry not in seen:
                ordered.append(entry)
                seen.add(entry)

    # Preserve the existing global provider preference, stable within each rank.
    if preferred_providers:
        rank = {p: i for i, p in enumerate(preferred_providers)}
        ordered.sort(key=lambda entry: rank.get(parse_model(entry)[0], len(rank)))
    if (
        "openrouter" in allowed
        and OPENROUTER_FALLBACK not in excluded_models
        and f"openrouter/{OPENROUTER_FALLBACK}" not in excluded_models
    ):
        ordered.append(OPENROUTER_FALLBACK)
    return ordered
