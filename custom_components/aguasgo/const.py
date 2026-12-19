"""Constants for the AguasGo integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "aguasgo"

CONF_SITE: Final = "site"
CONF_CODE: Final = "code"
CONF_COST_MODE: Final = "cost_mode"
CONF_PRICE: Final = "price"

COST_MODE_NONE: Final = "none"
COST_MODE_FIXED: Final = "fixed"
COST_MODE_INVOICES: Final = "invoices"
COST_MODES: Final = (COST_MODE_NONE, COST_MODE_FIXED, COST_MODE_INVOICES)

KEEPALIVE_INTERVAL: Final = timedelta(minutes=5)
"""The site drops sessions idle for 10-20 minutes; a cheap call keeps them alive."""

DATA_REFRESH_INTERVAL: Final = timedelta(hours=1)
"""How often consumption data is fetched (the site publishes it about once a day)."""

RECENT_DAYS: Final = 7
"""Days of hourly data fetched on every data refresh (sensors and alarms)."""

BACKFILL_STOP_EMPTY_WINDOWS: Final = 26
"""Consecutive empty 14-day windows (about one year) that end the history backfill."""

TARIFF_REFRESH_INTERVAL: Final = timedelta(hours=24)
"""How often invoices and billed readings are fetched in invoice cost mode."""

STATISTICS_STORE_VERSION: Final = 1
COST_STORE_VERSION: Final = 1
SESSION_STORE_VERSION: Final = 1
