"""Shared helpers: HTTP session, client factory and persisted login sessions."""

from __future__ import annotations

import hashlib
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from aguasgo import AguasGoClient, SessionState, get_site

from .const import COST_STORE_VERSION, DOMAIN, SESSION_STORE_VERSION

_HTTP_SESSION: HassKey[aiohttp.ClientSession] = HassKey(f"{DOMAIN}_http_session")


@callback
def async_get_http_session(hass: HomeAssistant) -> aiohttp.ClientSession:
    """Return the integration HTTP session.

    It has no cookie jar: every client manages the cookies of its own account,
    so several accounts on the same site never share a session.
    """
    if (session := hass.data.get(_HTTP_SESSION)) is None:
        session = async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())
        hass.data[_HTTP_SESSION] = session
    return session


@callback
def async_create_client(
    hass: HomeAssistant, site_id: str, session_state: SessionState | None = None
) -> AguasGoClient:
    """Create a client for a known site."""
    return AguasGoClient(
        get_site(site_id),
        session=async_get_http_session(hass),
        session_state=session_state,
    )


def build_unique_id(site_id: str, email: str) -> str:
    """Return the config entry unique ID for an account."""
    return f"{site_id}:{email.strip().casefold()}"


def session_store_key(unique_id: str) -> str:
    """Return the storage key of an account's session (no personal data in it)."""
    digest = hashlib.sha256(unique_id.encode()).hexdigest()[:16]
    return f"{DOMAIN}.session_{digest}"


class SessionStore:
    """Private storage for the authenticated session of one account.

    Sessions are kept outside the config entry because they change while the
    integration runs and would otherwise rewrite ``core.config_entries``.
    """

    def __init__(self, hass: HomeAssistant, unique_id: str) -> None:
        """Initialize the store."""
        self._store: Store[dict[str, Any]] = Store(
            hass, SESSION_STORE_VERSION, session_store_key(unique_id), private=True
        )
        self._last: dict[str, Any] | None = None

    async def async_load(self) -> SessionState | None:
        """Return the stored session, if any and valid."""
        data = await self._store.async_load()
        if not data:
            return None
        try:
            state = SessionState.from_dict(data)
        except TypeError, ValueError:
            return None
        self._last = data
        return state

    async def async_save(self, state: SessionState) -> None:
        """Persist the session if it changed."""
        data = state.to_dict()
        if data != self._last:
            self._last = data
            await self._store.async_save(data)

    async def async_remove(self) -> None:
        """Delete the stored session."""
        self._last = None
        await self._store.async_remove()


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
