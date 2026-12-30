"""Actions of the AguasGo integration."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

import probatio
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from aguasgo.const import LOCAL_TZ

from .const import ATTR_START_DATE, DOMAIN, REIMPORT_MAX_DAYS, SERVICE_REIMPORT
from .coordinator import HistoryBusyError

if TYPE_CHECKING:
    from .coordinator import AguasGoConfigEntry

REIMPORT_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        probatio.Required(ATTR_START_DATE): cv.date,
    }
)


async def _async_reimport(call: ServiceCall) -> None:
    """Read the hours since a day again, in the background."""
    entry: AguasGoConfigEntry | None = call.hass.config_entries.async_get_entry(
        call.data[ATTR_CONFIG_ENTRY_ID]
    )
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
    since: date = call.data[ATTR_START_DATE]
    today = dt_util.now(LOCAL_TZ).date()
    if not today - timedelta(days=REIMPORT_MAX_DAYS) <= since <= today:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_start_date",
            translation_placeholders={"days": str(REIMPORT_MAX_DAYS)},
        )
    try:
        await entry.runtime_data.async_reimport(since)
    except HistoryBusyError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="history_busy"
        ) from err


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    hass.services.async_register(DOMAIN, SERVICE_REIMPORT, _async_reimport, REIMPORT_SCHEMA)
