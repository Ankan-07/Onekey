# tests/test_registry.py — unit tests for registry.py
#
# What this file does: verifies model parsing, tier lookups, cascade logic,
# effective table building, and provider catalog merging — all pure functions,
# no DB or HTTP involved.
# What it must never do: import models.py or make network calls.

import pytest

from registry import (
    PROVIDERS,
    parse_model,
    effective_cascade,
    provider_catalog,
)


# ---------------------------------------------------------------------------
# parse_model
# ---------------------------------------------------------------------------


class TestParseModel:
    def test_slash_entry_splits_on_first_slash(self):
        provider, model = parse_model("groq/llama-3.1-8b-instant")
        assert provider == "groq"
        assert model == "llama-3.1-8b-instant"

    def test_openrouter_multi_slash_preserves_vendor_path(self):
        # "openrouter/openai/gpt-oss-20b:free" -> provider="openrouter", model="openai/gpt-oss-20b:free"
        provider, model = parse_model("openrouter/openai/gpt-oss-20b:free")
        assert provider == "openrouter"
        assert model == "openai/gpt-oss-20b:free"

    def test_bare_gemini_resolves_to_gemini(self):
        provider, model = parse_model("gemini-2.0-flash")
        assert provider == "gemini"
        assert model == "gemini-2.0-flash"

    def test_bare_mistral_resolves_to_mistral(self):
        provider, model = parse_model("mistral-small-latest")
        assert provider == "mistral"
        assert model == "mistral-small-latest"

    def test_unknown_bare_model_raises_value_error(self):
        with pytest.raises(ValueError, match="Cannot resolve provider"):
            parse_model("unknown-model-xyz")


def selection(entry, tier="medium", priority=1, enabled=True, available=True):
    return dict(
        model_entry=entry,
        tier=tier,
        priority=priority,
        enabled=enabled,
        available=available,
    )


@pytest.fixture
def rows():
    return [
        selection("nim/low", "low"),
        selection("nim/second", priority=2),
        selection("openrouter/vendor/first", priority=1),
        selection("nim/high", "high"),
    ]


CONNECTED = {"nim", "openrouter"}


@pytest.mark.parametrize(
    "tier,expected",
    [
        ("high", ["nim/high", "openrouter/vendor/first", "nim/second", "nim/low"]),
        ("medium", ["openrouter/vendor/first", "nim/second", "nim/low"]),
        ("low", ["nim/low"]),
    ],
)
def test_cascade_orders_personal_tiers(rows, tier, expected):
    assert effective_cascade(rows, tier, CONNECTED) == expected + ["openrouter/free"]


def test_empty_list_never_invents_selections():
    assert effective_cascade([], "high", {"nim"}) == []


def test_exclusions_and_disconnected_providers(rows):
    assert effective_cascade(rows, "high", {"nim"}, excluded_models=["nim/second"]) == [
        "nim/high",
        "nim/low",
    ]
    assert effective_cascade(
        rows, "high", CONNECTED, excluded_providers=["openrouter"]
    ) == ["nim/high", "nim/second", "nim/low"]
    assert effective_cascade(rows, "high", set()) == []


def test_preferred_provider_still_preserves_tier_priority(rows):
    assert effective_cascade(rows, "high", CONNECTED, preferred_providers=["nim"]) == [
        "nim/high",
        "nim/second",
        "nim/low",
        "openrouter/vendor/first",
        "openrouter/free",
    ]


@pytest.mark.parametrize("tier", ["low", "medium", "high"])
def test_fallback_is_the_only_default_for_connected_openrouter(tier):
    assert effective_cascade([], tier, CONNECTED) == ["openrouter/free"]
    assert effective_cascade([], tier, CONNECTED, excluded_providers=["openrouter"]) == []
    assert parse_model("openrouter/free") == ("openrouter", "openrouter/free")


def test_legacy_fallback_aliases_cannot_duplicate_or_bypass_exclusion():
    aliases = ["openrouter/free", "openrouter/openrouter/free"]
    rows = [selection(name) for name in aliases] + [selection("nim/personal")]
    assert effective_cascade(rows, "medium", CONNECTED, preferred_providers=["openrouter"]) == [
        "nim/personal", "openrouter/free"
    ]
    for alias in aliases:
        assert effective_cascade(rows, "medium", CONNECTED, excluded_models=[alias]) == ["nim/personal"]


def test_duplicate_disabled_and_unavailable():
    rows = [
        selection("nim/first", "high", available=None),
        selection("nim/second", enabled=False),
        selection("nim/retired", available=False),
        selection("nim/first", "low"),
    ]
    assert effective_cascade(rows, "high", {"nim"}) == ["nim/first"]


def test_invalid_effort(rows):
    with pytest.raises(ValueError, match="Unknown effort"):
        effective_cascade(rows, "turbo", CONNECTED)


class TestProviderCatalog:
    def test_returns_all_providers(self):
        catalog = provider_catalog()
        assert set(catalog.keys()) == set(PROVIDERS.keys())

    def test_each_entry_has_base_url(self):
        catalog = provider_catalog()
        for provider, meta in catalog.items():
            assert "base_url" in meta

    def test_override_changes_base_url(self):
        overrides = {"groq": {"base_url": "https://custom.groq.example.com"}}
        catalog = provider_catalog(overrides=overrides)
        assert catalog["groq"]["base_url"] == "https://custom.groq.example.com"

    def test_override_does_not_affect_other_providers(self):
        original_gemini_url = PROVIDERS["gemini"]["base_url"]
        overrides = {"groq": {"base_url": "https://custom.groq.example.com"}}
        catalog = provider_catalog(overrides=overrides)
        assert catalog["gemini"]["base_url"] == original_gemini_url

    def test_no_override_is_deep_copy(self):
        # Mutating the returned catalog should not change PROVIDERS
        catalog = provider_catalog()
        catalog["groq"]["base_url"] = "https://mutated.example.com"
        assert PROVIDERS["groq"]["base_url"] != "https://mutated.example.com"
