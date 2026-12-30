"""Diagnostics for the AguasGo integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

from .const import CONF_CONTRACT, CONF_CONTRACT_KEY, CONF_DEVICE_ID, CONF_METER_ANCHOR

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AguasGoConfigEntry

TO_REDACT = {
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_DEVICE_ID,
    CONF_METER_ANCHOR,
    "unique_id",
    "title",
}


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
        "history": coordinator.history_status,
        "history_since": (
            coordinator.history_since.isoformat() if coordinator.history_since else None
        ),
        "history_import_running": coordinator.backfill_running,
        "website_synchronized": coordinator.meter_anchor is not None,
        "meter_known": coordinator.meter_index is not None,
        "refreshed_at": data.refreshed_at.isoformat() if data.refreshed_at else None,
        "refresh_failures": coordinator.refresh_failures,
        "cost_mode": coordinator.cost_mode,
        "alerts": coordinator.alerts,
        "usage": asdict(coordinator.usage) if coordinator.usage else None,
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
        "billing": (
            {
                "period": coordinator.billing.period is not None,
                "invoices": len(coordinator.billing.invoices),
                "statuses": sorted({i.status for i in coordinator.billing.invoices}),
            }
            if coordinator.billing
            else None
        ),
        "contracts": [
            {
                "status": item.contract.status,
                "latest_hour": item.latest.start.isoformat() if item.latest else None,
                "alarms": len(item.alarms),
            }
            for item in data.contracts.values()
        ],
    }
