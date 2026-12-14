"""Pick the provider for one meeting. The only module that knows the concrete providers (R2)."""

import time
from collections.abc import Callable

import httpx
import keyring

from murmur.config import KEYCHAIN_SERVICE, Settings
from murmur.providers.base import Provider, ProviderError
from murmur.providers.openrouter import OpenRouterProvider

# Providers with a class so far; `local` (feature 14) and `claude_cli` (M4) join later.
PROVIDER_CLASSES: dict[str, type[OpenRouterProvider]] = {"openrouter": OpenRouterProvider}

PasswordLookup = Callable[[str, str], str | None]


def build_provider(
    settings: Settings,
    *,
    confidential: bool,
    get_password: PasswordLookup | None = None,
    http_client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Provider:
    """Return the default provider. `fallback_order` is ignored until feature 15 (spec 0002 AC-9)."""
    # ADR-009, R3: checked first, so a confidential meeting never reads the key or opens a connection.
    # Until the local provider exists (feature 14), confidential meetings have nowhere to go.
    if confidential:
        raise ProviderError("confidential_refused", "confidential meetings never go to a cloud provider (ADR-009)")

    name = settings.providers.default
    try:
        provider_settings = settings.providers.get(name)
    except KeyError as error:
        raise ProviderError("unknown_provider", f"no [providers.{name}] section in config.toml") from error
    provider_class = PROVIDER_CLASSES.get(name)
    if provider_class is None:
        raise ProviderError("unknown_provider", f"provider {name!r} has no implementation yet")
    if not provider_settings.enabled or provider_settings.model is None:
        raise ProviderError("provider_disabled", f"[providers.{name}] is disabled or has no model")

    # Resolved here, after the confidential check, so the default lookup is never even chosen for one.
    lookup = get_password or keyring.get_password
    api_key = lookup(KEYCHAIN_SERVICE, name)
    if not api_key:
        raise ProviderError("api_key_missing", f"no {name} key in the Keychain; run `murmur set-key {name}`")

    return provider_class(
        api_key=api_key,
        model=provider_settings.model,
        context_tokens=provider_settings.context_tokens,
        max_output_tokens=provider_settings.max_output_tokens,
        timeout_s=provider_settings.timeout_s,
        max_attempts=settings.retry.max_attempts,
        base_delay_s=settings.retry.base_delay_s,
        client=http_client,
        sleep=sleep,
    )
