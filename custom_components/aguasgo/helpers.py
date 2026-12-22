"""Shared helpers: HTTP session, client factory and persisted state."""

from __future__ import annotations

import hashlib
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store

from aguasgo import AguasGoAppClient

from .const import COST_STORE_VERSION, DOMAIN, SESSION_STORE_VERSION


@callback
def async_create_http_session(hass: HomeAssistant) -> aiohttp.ClientSession:
    """Create an HTTP session for one client.

    A new session is created for every config entry setup and every config flow
    because Home Assistant closes a session when the config entry that created
    it is unloaded (sharing one would break the other entries and reloads).
    """
    return async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())


@callback
def async_create_client(
    hass: HomeAssistant,
    app_site: str,
    *,
    device_id: str | None = None,
    contract: str | None = None,
) -> AguasGoAppClient:
    """Create a mobile app API client."""
    return AguasGoAppClient(
        app_site,
        session=async_create_http_session(hass),
        device_id=device_id,
        contract_reference=contract,
    )


def build_unique_id(site_id: str, email: str) -> str:
    """Return the config entry unique ID for an account."""
    return f"{site_id}:{email.strip().casefold()}"


def session_store_key(unique_id: str) -> str:
    """Return the storage key of the website session kept by versions before 2026.12.6."""
    digest = hashlib.sha256(unique_id.encode()).hexdigest()[:16]
    return f"{DOMAIN}.session_{digest}"


async def async_remove_legacy_session(hass: HomeAssistant, unique_id: str) -> None:
    """Delete the website session stored by older versions (it held cookies)."""
    store: Store[dict[str, Any]] = Store(
        hass, SESSION_STORE_VERSION, session_store_key(unique_id), private=True
    )
    await store.async_remove()


def cost_store_key(unique_id: str) -> str:
    """Return the storage key of an account's cost state (no personal data in it)."""
    digest = hashlib.sha256(unique_id.encode()).hexdigest()[:16]
    return f"{DOMAIN}.cost_{digest}"


class CostStore:
    """Fingerprint of the tariff used for each contract's imported cost."""

    def __init__(self, hass: HomeAssistant, unique_id: str) -> None:
        """Initialize the store."""
        self._store: Store[dict[str, str]] = Store(
            hass, COST_STORE_VERSION, cost_store_key(unique_id)
        )
        self._data: dict[str, str] | None = None

    async def async_get(self, reference: str) -> str | None:
        """Return the tariff signature stored for a contract."""
        if self._data is None:
            loaded = await self._store.async_load()
            self._data = dict(loaded) if isinstance(loaded, dict) else {}
        return self._data.get(reference)

    async def async_set(self, reference: str, signature: str) -> None:
        """Remember the tariff signature of a contract's imported cost."""
        if await self.async_get(reference) == signature:
            return
        assert self._data is not None  # noqa: S101 - loaded by async_get
        self._data[reference] = signature
        await self._store.async_save(dict(self._data))

    async def async_remove(self) -> None:
        """Delete the stored state."""
        self._data = None
        await self._store.async_remove()
