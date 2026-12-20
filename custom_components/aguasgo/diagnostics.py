"""Diagnostics for the AguasGo integration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AguasGoConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, "unique_id", "title"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,  # noqa: ARG001
    entry: AguasGoConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry (without personal data)."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "authenticated": coordinator.client.is_authenticated,
        "history_import_running": coordinator.backfill_running,
        "session_age_hours": (
            round((dt_util.utcnow() - coordinator.session_started).total_seconds() / 3600, 2)
            if coordinator.session_started and coordinator.client.is_authenticated
            else None
        ),
        "last_session_hours": coordinator.last_session_hours,
        "refreshed_at": data.refreshed_at.isoformat() if data.refreshed_at else None,
        "cost_mode": coordinator.cost_mode,
        "invoices": [
            {
                "periods": len(match.periods),
                "period_days": match.period_days,
                "matched_by_period": match.by_period,
                "matched_by_date": match.by_date,
                "unmatched": match.unmatched,
            }
            for match in coordinator.invoice_matches.values()
        ],
        "contracts": [
            {
                "status": item.contract.status,
                "latest_hour": item.latest.start.isoformat() if item.latest else None,
                "alarms": len(item.alarms),
            }
            for item in data.contracts.values()
        ],
    }
