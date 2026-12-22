"""Constants for the AguasGo integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "aguasgo"

CONF_SITE: Final = "site"
"""Company identifier (an ``aguasgo`` site id); part of the statistic IDs."""
CONF_APP_SITE: Final = "app_site"
"""Site code of the user's town in the app API (selects the company to log in)."""
CONF_TOWN: Final = "town"
CONF_CONTRACT: Final = "contract"
"""Contract reference typed by the user (optional, verified with the API)."""
CONF_CONTRACT_KEY: Final = "contract_key"
"""Stable identifier of the contract's device and statistics (never changes)."""
CONF_DEVICE_ID: Final = "device_id"
CONF_COST_MODE: Final = "cost_mode"
CONF_PRICE: Final = "price"
CONF_METER_READING: Final = "meter_reading"
CONF_METER_OFFSET: Final = "meter_offset"
"""Meter index (m³) minus the imported consumption (m³): calibrates the meter sensor."""

COST_MODE_NONE: Final = "none"
COST_MODE_FIXED: Final = "fixed"
COST_MODE_INVOICES: Final = "invoices"
COST_MODES: Final = (COST_MODE_NONE, COST_MODE_FIXED, COST_MODE_INVOICES)

APP_SITE_COMPANY: Final[dict[str, str]] = {
    "01": "emivasa",
    "05": "aigues_sagunt",
    "08": "aguas_altea",
    "10": "aigues_tortosa",
    "14": "aigues_altafulla",
    "17": "aigues_morella",
    "20": "aigues_malgrat",
    "21": "aguas_chiva",
}
"""Company of the app site codes that belong to a single known company.

Other site codes use the generic ``global_omnium`` company.
"""
COMPANY_APP_SITE: Final = {company: code for code, company in APP_SITE_COMPANY.items()}
DEFAULT_COMPANY: Final = "global_omnium"

DATA_REFRESH_INTERVAL: Final = timedelta(hours=2)
"""How often consumption is fetched (each refresh logs in: tokens last 20 minutes)."""

RECENT_DAYS: Final = 2
"""Days of hourly data fetched on every refresh (one request per day)."""

BACKFILL_STOP_EMPTY_WINDOWS: Final = 26
"""Consecutive empty 13-day windows (about one year) that end the history backfill."""

TARIFF_REFRESH_INTERVAL: Final = timedelta(hours=24)
"""How often invoices and billed readings are fetched in invoice cost mode."""

STATISTICS_STORE_VERSION: Final = 1
COST_STORE_VERSION: Final = 1
SESSION_STORE_VERSION: Final = 1
