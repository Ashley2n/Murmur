import httpx
import pytest

import murmur.providers.router as router
from murmur.config import Settings
from murmur.providers.base import ProviderError
from murmur.providers.openrouter import OpenRouterProvider
from murmur.providers.router import build_provider

FAKE_KEY = "sk-or-v1-test-key-123"


def make_settings(default="openrouter", **openrouter_overrides) -> Settings:
    openrouter = {"model": "anthropic/claude-haiku-5.5", "context_tokens": 200_000} | openrouter_overrides
    return Settings.model_validate(
        {
            "paths": {"vault": "/tmp/vault", "data_root": "/tmp/murmur-data"},
            "providers": {
                "default": default,
                "openrouter": openrouter,
                "local": {"model": "qwen2.5:7b-instruct", "context_tokens": 16384},
            },
            "retry": {"max_attempts": 4, "base_delay_s": 1.5},
        }
    )


class PasswordSpy:
    def __init__(self, key=FAKE_KEY):
        self.key = key
        self.calls = []

    def __call__(self, service, account):
        self.calls.append((service, account))
        return self.key


class TransportSpy(httpx.MockTransport):
    def __init__(self):
        self.requests = []
        super().__init__(lambda request: self.requests.append(request) or httpx.Response(500))


# --- AC-9: confidential refusal (ADR-009, R3; GA-level guarantee, so every side effect is checked) ---


def test_ac9_confidential_is_refused_before_keychain_provider_or_connection(monkeypatch):
    password_spy = PasswordSpy()
    transport_spy = TransportSpy()
    constructed = []
    monkeypatch.setitem(router.PROVIDER_CLASSES, "openrouter", lambda **kwargs: constructed.append(kwargs))

    with pytest.raises(ProviderError) as raised:
        build_provider(
            make_settings(),
            confidential=True,
            get_password=password_spy,
            http_client=httpx.Client(transport=transport_spy),
        )

    assert raised.value.reason == "confidential_refused"
    assert password_spy.calls == []
    assert constructed == []
    assert transport_spy.requests == []


def test_ac9_confidential_never_touches_the_real_keychain_lookup():
    # No get_password: if the router resolved keyring.get_password first, the
    # conftest RefuseKeychain backend would raise RuntimeError instead.
    with pytest.raises(ProviderError, match="confidential_refused"):
        build_provider(make_settings(), confidential=True)


def test_ac9_non_confidential_returns_the_default_provider_from_config():
    password_spy = PasswordSpy()

    provider = build_provider(make_settings(timeout_s=90, max_output_tokens=4000), confidential=False, get_password=password_spy)

    assert isinstance(provider, OpenRouterProvider)
    assert password_spy.calls == [("murmur", "openrouter")]
    assert (provider.name, provider.is_local, provider.model) == ("openrouter", False, "anthropic/claude-haiku-5.5")
    assert (provider.context_tokens, provider.max_output_tokens, provider.timeout_s) == (200_000, 4000, 90)
    assert (provider.max_attempts, provider.base_delay_s) == (4, 1.5)


def test_ac9_passes_the_injected_client_and_sleep_through():
    transport_spy = TransportSpy()
    waits = []

    provider = build_provider(
        make_settings(),
        confidential=False,
        get_password=PasswordSpy(),
        http_client=httpx.Client(transport=transport_spy),
        sleep=waits.append,
    )

    assert provider._client is not None
    assert provider._sleep == waits.append


@pytest.mark.parametrize("default", ["nope", "local"])
def test_ac9_default_without_a_section_or_a_class_is_unknown_provider(default):
    with pytest.raises(ProviderError) as raised:
        build_provider(make_settings(default=default), confidential=False, get_password=PasswordSpy())

    assert raised.value.reason == "unknown_provider"


@pytest.mark.parametrize("overrides", [{"enabled": False}, {"model": None}])
def test_ac9_disabled_or_modelless_section_is_provider_disabled(overrides):
    password_spy = PasswordSpy()

    with pytest.raises(ProviderError) as raised:
        build_provider(make_settings(**overrides), confidential=False, get_password=password_spy)

    assert raised.value.reason == "provider_disabled"
    assert password_spy.calls == []


# --- AC-10: missing key -------------------------------------------------------------------------


@pytest.mark.parametrize("stored", [None, ""])
def test_ac10_missing_key_fails_before_any_request(stored):
    transport_spy = TransportSpy()

    with pytest.raises(ProviderError) as raised:
        build_provider(
            make_settings(),
            confidential=False,
            get_password=PasswordSpy(key=stored),
            http_client=httpx.Client(transport=transport_spy),
        )

    assert raised.value.reason == "api_key_missing"
    assert "murmur set-key openrouter" in raised.value.detail
    assert transport_spy.requests == []
