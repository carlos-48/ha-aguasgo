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
"""Contract reference, read from the website (absent if it was never synchronized)."""
CONF_CONTRACT_KEY: Final = "contract_key"
"""Stable identifier of the contract's device and statistics (never changes)."""
CONF_DEVICE_ID: Final = "device_id"
CONF_COST_MODE: Final = "cost_mode"
CONF_PRICE: Final = "price"
CONF_METER_ANCHOR: Final = "meter_anchor"
"""Meter index read from the website at a known hour (see ``web.MeterAnchor``)."""
CONF_CODE: Final = "code"
CONF_SKIP_WEB: Final = "skip_web"
CONF_WEB_ACTION: Final = "web_action"
WEB_ACTION_RETRY: Final = "retry"
WEB_ACTION_SKIP: Final = "skip"

COST_MODE_NONE: Final = "none"
COST_MODE_FIXED: Final = "fixed"
COST_MODE_INVOICES: Final = "invoices"
COST_MODES: Final = (COST_MODE_NONE, COST_MODE_FIXED, COST_MODE_INVOICES)

APP_SITE_COMPANY: Final[dict[str, str]] = {
    "00": "aguas_valencia",
    "01": "emivasa",
    "02": "egevasa",
    "03": "aigues_catalunya",
    "05": "aigues_sagunt",
    "08": "aguas_altea",
    "10": "aigues_tortosa",
    "14": "aigues_altafulla",
    "15": "sastesa",
    "17": "aigues_morella",
    "20": "aigues_malgrat",
    "21": "aguas_chiva",
    "98": "global_omnium_inversiones",
    "99": "global_omnium",
}
"""Company website of each app site code (every website states its own code).

Towns with other codes have no known website: they are set up with the app only.
"""
COMPANY_APP_SITE: Final = {company: code for code, company in APP_SITE_COMPANY.items()}
DEFAULT_COMPANY: Final = "global_omnium"

DATA_REFRESH_INTERVAL: Final = timedelta(hours=2)
"""How often consumption is fetched (each refresh logs in: tokens last 20 minutes)."""

RECENT_DAYS: Final = 2
"""Days of hourly data fetched on every refresh (one request per day)."""

LONG_GAP_DAYS: Final = 7
"""Missing days from which the history is recovered in the background."""

BACKFILL_STOP_EMPTY_WINDOWS: Final = 26
"""Consecutive empty 13-day windows (about one year) that end the history backfill."""

TARIFF_REFRESH_INTERVAL: Final = timedelta(hours=24)
"""How often invoices and billed readings are fetched in invoice cost mode."""

STATISTICS_STORE_VERSION: Final = 1
COST_STORE_VERSION: Final = 1
SESSION_STORE_VERSION: Final = 1
ARCHIVE_STORE_VERSION: Final = 1
