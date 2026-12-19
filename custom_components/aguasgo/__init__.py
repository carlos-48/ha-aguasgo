"""The AguasGo (Global Omnium water) integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryAuthFailed

from .const import CONF_SITE, DOMAIN
from .coordinator import AguasGoConfigEntry, AguasGoCoordinator
from .helpers import CostStore, SessionStore, async_create_client

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: AguasGoConfigEntry) -> bool:
    """Set up AguasGo from a config entry."""
    if entry.unique_id is None:  # pragma: no cover - always set by the config flow
        raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="session_expired")
    store = SessionStore(hass, entry.unique_id)
    if (session_state := await store.async_load()) is None:
        raise ConfigEntryAuthFailed(translation_domain=DOMAIN, translation_key="session_expired")
    client = async_create_client(hass, entry.data[CONF_SITE], session_state)
    coordinator = AguasGoCoordinator(hass, entry, client, store, CostStore(hass, entry.unique_id))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AguasGoConfigEntry) -> bool:
    """Unload a config entry (the site session is kept so it can be resumed)."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the stored session when the entry is deleted."""
    if entry.unique_id is not None:
        await SessionStore(hass, entry.unique_id).async_remove()
        await CostStore(hass, entry.unique_id).async_remove()
