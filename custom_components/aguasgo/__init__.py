"""The AguasGo (Global Omnium water) integration."""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir

from aguasgo import AguasGoAuthError, AguasGoError

from .const import (
    COMPANY_APP_SITE,
    CONF_APP_SITE,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_DEVICE_ID,
    CONF_SITE,
    DOMAIN,
)
from .coordinator import (
    AguasGoConfigEntry,
    AguasGoCoordinator,
    no_new_data_issue_id,
    no_readings_issue_id,
)
from .helpers import CostStore, async_create_client
from .web import WebStore

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: AguasGoConfigEntry) -> bool:
    """Set up AguasGo from a config entry."""
    if entry.unique_id is None:  # pragma: no cover - always set by the config flow
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="no_contracts")
    data = entry.data
    client = async_create_client(
        hass,
        data[CONF_APP_SITE],
        device_id=data[CONF_DEVICE_ID],
        contract=data.get(CONF_CONTRACT),
    )
    try:
        await client.login(data[CONF_EMAIL], data[CONF_PASSWORD])
        if CONF_CONTRACT_KEY not in data:
            contracts = await client.get_contracts()
            if not contracts:
                raise ConfigEntryError(translation_domain=DOMAIN, translation_key="no_contracts")
            hass.config_entries.async_update_entry(
                entry, data={**data, CONF_CONTRACT_KEY: contracts[0].reference}
            )
    except AguasGoAuthError as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN,
            translation_key="login_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    except AguasGoError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="update_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    coordinator = AguasGoCoordinator(
        hass, entry, client, CostStore(hass, entry.unique_id), WebStore(hass, entry.unique_id)
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AguasGoConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the stored state when the entry is deleted."""
    ir.async_delete_issue(hass, DOMAIN, no_readings_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, no_new_data_issue_id(entry))
    if entry.unique_id is not None:
        await WebStore(hass, entry.unique_id).async_remove()
        await CostStore(hass, entry.unique_id).async_remove()


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Move entries of the website version (1) to the mobile app API (2).

    The contract reference is taken from the existing device, so statistics,
    entities and devices keep their IDs.
    """
    if entry.version > 2:  # noqa: PLR2004 - downgrade
        return False
    if entry.version == 1:
        data = dict(entry.data)
        app_site = COMPANY_APP_SITE.get(data[CONF_SITE])
        if app_site is None:
            _LOGGER.error(
                "This entry cannot be moved to the mobile app API automatically: "
                "remove the integration and add it again"
            )
            return False
        prefix = f"{data[CONF_SITE]}_"
        references = {
            identifier[len(prefix) :]
            for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
            for domain, identifier in device.identifiers
            if domain == DOMAIN and identifier.startswith(prefix)
        }
        if len(references) == 1:
            reference = references.pop()
            data[CONF_CONTRACT] = reference
            data[CONF_CONTRACT_KEY] = reference
        data[CONF_APP_SITE] = app_site
        data[CONF_DEVICE_ID] = secrets.token_hex(8)
        hass.config_entries.async_update_entry(entry, data=data, version=2, minor_version=1)
        if entry.unique_id is not None:
            await WebStore(hass, entry.unique_id).async_remove_session()
        _LOGGER.info("Moved the AguasGo entry to the mobile app API")
    return True
