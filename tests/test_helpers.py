"""Tests for the helpers module."""

from __future__ import annotations

from typing import TYPE_CHECKING

import aiohttp

from custom_components.aguasgo.helpers import (
    async_create_client,
    async_create_http_session,
    async_create_web_client,
)

from .conftest import REFERENCE, SITE, WEB_SESSION

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def test_http_session_is_per_client(hass: HomeAssistant) -> None:
    session = async_create_http_session(hass)
    assert session is not async_create_http_session(hass)
    assert isinstance(session.cookie_jar, aiohttp.DummyCookieJar)


async def test_create_client(hass: HomeAssistant) -> None:
    client = async_create_client(hass, "01", device_id="dev", contract=REFERENCE)
    assert client.site_code == "01"
    assert client.device_id == "dev"
    assert client.contract_reference == REFERENCE
    # Each client has its own session: Home Assistant closes a session when the
    # config entry that created it unloads, so sharing one breaks reloads.
    other = async_create_client(hass, "01")
    assert client._session is not other._session


async def test_create_web_client(hass: HomeAssistant) -> None:
    assert not async_create_web_client(hass, SITE).is_authenticated
    client = async_create_web_client(hass, SITE, WEB_SESSION)
    assert client.is_authenticated
    assert client.export_session() == WEB_SESSION
