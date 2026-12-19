"""Tests for the helpers module."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import aiohttp

from custom_components.aguasgo.helpers import (
    SessionStore,
    async_create_client,
    async_create_http_session,
    session_store_key,
)

from .conftest import SESSION, UNIQUE_ID

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def test_http_session_is_per_client_and_cookieless(hass: HomeAssistant) -> None:
    session = async_create_http_session(hass)
    assert session is not async_create_http_session(hass)
    assert isinstance(session.cookie_jar, aiohttp.DummyCookieJar)


async def test_create_client(hass: HomeAssistant) -> None:
    client = async_create_client(hass, "emivasa", SESSION)
    assert client.base_url == "https://www.emivasa.es"
    assert client.is_authenticated
    # Each client has its own session: Home Assistant closes a session when the
    # config entry that created it unloads, so sharing one breaks reloads.
    other = async_create_client(hass, "emivasa", SESSION)
    assert client._session is not other._session


async def test_session_store(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    store = SessionStore(hass, UNIQUE_ID)
    assert await store.async_load() is None
    await store.async_save(SESSION)
    await store.async_save(SESSION)  # unchanged: no second write needed
    assert await SessionStore(hass, UNIQUE_ID).async_load() == SESSION
    assert "user@example.com" not in session_store_key(UNIQUE_ID)

    hass_storage[session_store_key(UNIQUE_ID)]["data"] = {"base_url": 1}
    assert await SessionStore(hass, UNIQUE_ID).async_load() is None
