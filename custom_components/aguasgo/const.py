"""Constants for the AguasGo integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Final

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
    "09": "aguas_teruel",
    "10": "aigues_tortosa",
    "14": "aigues_altafulla",
    "15": "sastesa",
    "17": "aigues_morella",
    "20": "aigues_malgrat",
    "21": "aguas_chiva",
    "91": "campillo_altobuey",
    "98": "global_omnium_inversiones",
    "99": "global_omnium",
}
"""Company website of each app site code (every website states its own code)."""
COMPANY_APP_SITE: Final = {company: code for code, company in APP_SITE_COMPANY.items()}

CONF_ALERTS: Final = "alerts"
CONF_ENABLED: Final = "enabled"
CONF_HOURS: Final = "hours"
CONF_MIN_FLOW: Final = "min_flow"
CONF_MAX_PERCENT: Final = "max_percent"
CONF_MIN_EXTRA: Final = "min_extra"
CONF_MAX_LITERS: Final = "max_liters"
CONF_PERIODS: Final = "periods"

ALERT_LEAK: Final = "leak"
ALERT_HIGH_FLOW: Final = "high_flow"
RUN_ALERTS: Final = (ALERT_LEAK, ALERT_HIGH_FLOW)
PERIOD_DAYS: Final = {"day": 1, "week": 7, "month": 30}
"""Days compared by each alert of unusual consumption."""

ALERTS: Final[dict[str, dict[str, Any]]] = {
    ALERT_LEAK: {CONF_ENABLED: True, CONF_HOURS: 24, CONF_MIN_FLOW: 1},
    ALERT_HIGH_FLOW: {CONF_ENABLED: True, CONF_HOURS: 3, CONF_MIN_FLOW: 100},
    "day": {
        CONF_ENABLED: True,
        CONF_MAX_PERCENT: 100,
        CONF_MIN_EXTRA: 500,
        CONF_MAX_LITERS: None,
        CONF_PERIODS: 28,
    },
    "week": {
        CONF_ENABLED: True,
        CONF_MAX_PERCENT: 50,
        CONF_MIN_EXTRA: 300,
        CONF_MAX_LITERS: None,
        CONF_PERIODS: 8,
    },
    "month": {
        CONF_ENABLED: True,
        CONF_MAX_PERCENT: 40,
        CONF_MIN_EXTRA: 1000,
        CONF_MAX_LITERS: None,
        CONF_PERIODS: 12,
    },
}
"""Default settings, chosen by replaying four years of hours of a real home."""

REFRESH_SOON: Final = timedelta(seconds=5)
"""Not zero: Home Assistant takes an empty interval as no updates at all."""
PENDING_CHECK_INTERVAL: Final = timedelta(hours=1)
"""Shortest time until a pending check of the history (see ``schedule`` for the rest)."""
ERROR_DELAYS: Final = (
    timedelta(minutes=30),
    timedelta(hours=1),
    timedelta(hours=2),
    timedelta(hours=4),
)
"""Time until the next check after each error in a row."""
ERRORS_TO_REPORT: Final = 3
"""Errors in a row from which the user is told."""
KEEP_DATA_FOR: Final = timedelta(days=2)
"""How long the last data is shown while the company does not answer.

It is published once a day, so it is as good as it can be for a while.
"""

NO_READINGS_INTERVAL: Final = timedelta(hours=24)
"""Time between checks of a contract whose meter does not send hourly readings."""
SEARCH_DELAYS: Final = (timedelta(days=1), timedelta(days=7))
"""Time until the whole history is searched again after finding none.

The search takes hundreds of requests, and most of these meters will never have
hours. If they start, the daily check finds them.
"""
MAX_IMPORT_DELAY: Final = timedelta(hours=24)
"""Longest time between attempts of a history import that keeps failing."""

SERVICE_REIMPORT: Final = "reimport"
ATTR_START_DATE: Final = "start_date"

HISTORY_DONE: Final = "up_to_date"
HISTORY_IMPORTING: Final = "importing"
HISTORY_RETRYING: Final = "retrying"
HISTORY_NONE: Final = "no_readings"
HISTORY_STATES: Final = (HISTORY_DONE, HISTORY_IMPORTING, HISTORY_RETRYING, HISTORY_NONE)

ISSUE_NO_READINGS: Final = "no_hourly_readings"
ISSUE_NO_NEW_DATA: Final = "no_new_data"
ISSUE_CONNECTION: Final = "connection_failed"
ISSUE_IMPORT: Final = "import_failed"
ISSUES: Final = (ISSUE_NO_READINGS, ISSUE_NO_NEW_DATA, ISSUE_CONNECTION, ISSUE_IMPORT)
NO_NEW_DATA_AFTER: Final = timedelta(days=4)
"""Age of the newest hour from which the user is told that no data arrives."""
DOCS_URL: Final = "https://github.com/carlos-48/ha-aguasgo"

RECENT_DAYS: Final = 2
"""Days of hourly data fetched on every refresh (one request per day).

The previous day is always read again: the newest hour is published before it
ends, and it is only completed with the batch of the next day.
"""
REREAD_INTERVAL: Final = timedelta(days=7)
REREAD_DAYS: Final = 14
"""Days read again once a week, in case the company corrected them."""
REREAD_TOLERANCE: Final = 1.0
"""Litres of difference that are only rounding (see ``merge_statistics``)."""
REIMPORT_MAX_DAYS: Final = 366
"""Oldest day that the user can read again (one request per day)."""
IMPORT_GROWTH: Final = 4
"""The history found so far is stored when it is this many times longer.

Every row holds the sum of the ones before, so all are written again each time.
"""
REPAIR_MAX_DAYS: Final = 60
"""Days read again, once, to complete the hours that older versions left half done."""

FILL_INTERVAL: Final = timedelta(hours=6)
FILL_MAX_ATTEMPTS: Final = 4
"""Checks without new hours before giving up on the missing ones.

The server sometimes answers "no data" for old days that it does have, and
returns them hours later: one empty answer does not mean there is nothing.
"""
LONG_GAP_DAYS: Final = 7
"""Missing days from which the history is recovered in the background."""

BACKFILL_STOP_EMPTY_WINDOWS: Final = 26
"""Consecutive empty 13-day windows (about one year) that end the history backfill."""

TARIFF_REFRESH_INTERVAL: Final = timedelta(hours=20)
"""How often invoices and billed readings are fetched in invoice cost mode."""

STATISTICS_STORE_VERSION: Final = 1
COST_STORE_VERSION: Final = 1
SESSION_STORE_VERSION: Final = 1
ARCHIVE_STORE_VERSION: Final = 1
HISTORY_STORE_VERSION: Final = 1
CACHE_STORE_VERSION: Final = 1
