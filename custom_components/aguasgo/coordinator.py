"""Data update coordinator for the AguasGo integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from aguasgo import (
    AguasGoAppClient,
    AguasGoAuthError,
    AguasGoClient,
    AguasGoError,
    Contract,
    HourlyReading,
    get_site,
)
from aguasgo.const import LOCAL_TZ

from .const import (
    CONF_CONTRACT_KEY,
    CONF_COST_MODE,
    CONF_METER_ANCHOR,
    CONF_PRICE,
    CONF_SITE,
    COST_MODE_FIXED,
    COST_MODE_INVOICES,
    COST_MODE_NONE,
    DATA_REFRESH_INTERVAL,
    DOMAIN,
    FILL_INTERVAL,
    FILL_MAX_ATTEMPTS,
    LONG_GAP_DAYS,
    RECENT_DAYS,
    TARIFF_REFRESH_INTERVAL,
)
from .cost import (
    InvoiceMatch,
    Tariff,
    build_cost_statistics,
    cost_metadata,
    cost_statistic_id,
    hourly_costs,
    match_invoices,
)
from .helpers import async_create_web_client
from .statistics import (
    async_backfill_readings,
    async_correct_website_days,
    async_fill_missing_hours,
    async_get_hourly_values,
    async_get_last_statistic,
    async_get_sum_at,
    async_import,
    async_wait_imported,
    build_statistics,
    missing_days,
    statistic_id,
    statistic_metadata,
)
from .usage import Usage, alert_settings, analyze, needed_days
from .web import MeterAnchor

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from homeassistant.components.recorder.models import StatisticData
    from homeassistant.core import HomeAssistant

    from .helpers import CostStore
    from .web import WebStore

_LOGGER = logging.getLogger(__name__)

type AguasGoConfigEntry = ConfigEntry[AguasGoCoordinator]


@dataclass(frozen=True, slots=True, kw_only=True)
class ContractData:
    """Latest known data of one contract."""

    contract: Contract
    latest: HourlyReading | None
    alarms: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class AguasGoData:
    """Data shared with the entities."""

    contracts: dict[str, ContractData]
    refreshed_at: datetime | None


class AguasGoCoordinator(DataUpdateCoordinator[AguasGoData]):
    """Refresh data and import statistics (the client logs in when needed)."""

    config_entry: AguasGoConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: AguasGoConfigEntry,
        client: AguasGoAppClient,
        cost_store: CostStore,
        web_store: WebStore,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=DATA_REFRESH_INTERVAL,
            always_update=False,
        )
        self.client = client
        self.site_id: str = config_entry.data[CONF_SITE]
        self.site = get_site(self.site_id)
        self.contract_key: str = config_entry.data[CONF_CONTRACT_KEY]
        self._cost_store = cost_store
        self._web_store = web_store
        self._history_check_at: datetime | None = dt_util.utcnow()
        """When to search the imported history for impossible and missing hours again."""
        self._history_task: asyncio.Task[None] | None = None
        self.cost_mode: str = config_entry.options.get(CONF_COST_MODE, COST_MODE_NONE)
        price = config_entry.options.get(CONF_PRICE)
        self.price: float | None = float(price) if price is not None else None
        anchor = config_entry.data.get(CONF_METER_ANCHOR)
        self.meter_anchor: MeterAnchor | None = MeterAnchor.from_dict(anchor) if anchor else None
        self._anchor_sum: float | None = None
        """Statistic sum at the end of the anchor hour (litres), once imported."""
        self._tariffs: dict[str, tuple[Tariff, datetime]] = {}
        self._last_import: tuple[datetime, float] | None = None
        """Start and sum of the newest hour sent to the recorder."""
        self.total_liters: float | None = None
        """Imported consumption (statistic sum, litres), once known."""
        self.invoice_matches: dict[str, InvoiceMatch] = {}
        self.alerts = alert_settings(config_entry.options)
        self.usage: Usage | None = None
        """Possible leaks and unusual consumption, once there is history."""

    async def _async_update_data(self) -> AguasGoData:
        """Fetch the latest hours and import them."""
        try:
            contracts = await self.client.get_contracts()
            result: dict[str, ContractData] = {}
            if contracts:
                # The app API exposes the contract selected in the account.
                result[self.contract_key] = await self._async_refresh_contract(contracts[0])
        except AguasGoAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="login_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        except AguasGoError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        return AguasGoData(contracts=result, refreshed_at=dt_util.utcnow())

    async def _async_refresh_contract(self, contract: Contract) -> ContractData:
        today = dt_util.now(LOCAL_TZ).date()
        recent = await self.client.get_hourly_consumption(
            today - timedelta(days=RECENT_DAYS - 1), today
        )
        await self._async_sync_statistics(recent.readings)
        await self._async_analyze()
        return ContractData(
            contract=contract,
            latest=recent.readings[-1] if recent.readings else None,
            alarms=recent.alarms,
        )

    async def _async_analyze(self) -> None:
        """Look for leaks and unusual consumption in the imported hours."""
        stat_id = statistic_id(self.site_id, self.contract_key)
        last = await async_get_last_statistic(self.hass, stat_id)
        if last is None:
            return
        # Hours imported in this cycle may take a moment to reach the database.
        if self._last_import is not None and last[0] < self._last_import[0]:
            await async_wait_imported(self.hass, stat_id, self._last_import)
            last = await async_get_last_statistic(self.hass, stat_id) or last
        first = last[0] - timedelta(days=needed_days(self.alerts))
        self.usage = analyze(await async_get_hourly_values(self.hass, stat_id, first), self.alerts)

    @property
    def meter_index(self) -> float | None:
        """Meter index at the end of the latest imported hour (m³), if known."""
        if self.meter_anchor is None or self._anchor_sum is None or self.total_liters is None:
            return None
        return round(
            self.meter_anchor.reading_m3 + (self.total_liters - self._anchor_sum) / 1000, 3
        )

    async def _async_import_consumption(self, rows: list[StatisticData]) -> None:
        """Import consumption rows and locate the meter anchor among the imported hours."""
        key = self.contract_key
        async_import(
            self.hass, statistic_metadata(self.site_id, key, self.hass.config.language), rows
        )
        if rows:
            self._last_import = (rows[-1]["start"], float(rows[-1]["sum"] or 0.0))
            _LOGGER.debug("Imported %d hours of water consumption", len(rows))
        if self.meter_anchor is None:
            return
        for row in rows:
            if row["start"] == self.meter_anchor.start:
                self._anchor_sum = float(row["sum"] or 0.0)
                return
        if self._anchor_sum is None:
            self._anchor_sum = await async_get_sum_at(
                self.hass, statistic_id(self.site_id, key), self.meter_anchor.start
            )

    async def _async_sync_statistics(self, recent: tuple[HourlyReading, ...]) -> None:
        """Import new hours; long absences are recovered in the background."""
        if self.backfill_running:
            return
        last = await async_get_last_statistic(
            self.hass, statistic_id(self.site_id, self.contract_key)
        )
        if last is None:
            self._async_start_history(None)
            return
        last_start, last_sum = last
        # Set before starting a background import, which updates it when it ends.
        self.total_liters = last_sum
        readings: tuple[HourlyReading, ...] = recent
        if not recent or recent[0].start > last_start + timedelta(hours=1):
            first_day = last_start.astimezone(LOCAL_TZ).date()
            today = dt_util.now(LOCAL_TZ).date()
            if (today - first_day).days > LONG_GAP_DAYS:
                await self._async_import_consumption([])
                self._async_start_history(last)
                return
            readings = (await self.client.get_hourly_consumption(first_day, today)).readings
        rows = build_statistics(readings, last_start, last_sum)
        await self._async_import_consumption(rows)
        if rows:
            self.total_liters = float(rows[-1]["sum"] or 0.0)
        if (tariff := await self._async_tariff()) is not None:
            await self._async_sync_cost(tariff, readings, last_start)
        if self._history_check_at is not None and dt_util.utcnow() >= self._history_check_at:
            newest = rows[-1]["start"] if rows else last_start
            self._history_task = self.config_entry.async_create_background_task(
                self.hass,
                self._async_repair_history((newest, self.total_liters)),
                f"{DOMAIN} history check",
            )

    # Cost ---------------------------------------------------------------------------

    async def _async_tariff(self) -> Tariff | None:
        """Return the tariff of the contract."""
        if self.cost_mode == COST_MODE_FIXED and self.price is not None:
            return Tariff(mode=COST_MODE_FIXED, price=self.price)
        if self.cost_mode != COST_MODE_INVOICES:
            return None
        key = self.contract_key
        cached = self._tariffs.get(key)
        now = dt_util.utcnow()
        if cached is not None and now - cached[1] < TARIFF_REFRESH_INTERVAL:
            return cached[0]
        today = dt_util.now(LOCAL_TZ).date()
        try:
            billed = await self.client.get_billed_readings(today - timedelta(days=5 * 366), today)
            invoices = await self.client.get_invoices(today - timedelta(days=6 * 366), today)
            archive = await self._web_store.async_load_archive()
            billed = archive.merged_billed(billed)
            invoices = archive.merged_invoices(invoices)
        except AguasGoAuthError:
            raise
        except AguasGoError as err:
            _LOGGER.warning("Could not read the invoices, the cost will be updated later: %s", err)
            return cached[0] if cached is not None else None
        match = match_invoices(billed, invoices)
        self.invoice_matches[key] = match
        if match.unmatched:
            _LOGGER.warning(
                "%d of %d invoices could not be matched with a billing period; "
                "their hours are estimated",
                match.unmatched,
                len(invoices),
            )
        _LOGGER.debug(
            "Invoices: %d periods (about %s days each), %d matched by period, %d by date",
            len(match.periods),
            match.period_days,
            match.by_period,
            match.by_date,
        )
        tariff = Tariff(mode=COST_MODE_INVOICES, price=self.price, periods=match.periods)
        self._tariffs[key] = (tariff, now)
        return tariff

    async def _async_sync_cost(
        self, tariff: Tariff, readings: Sequence[HourlyReading], consumption_last: datetime
    ) -> None:
        """Import the cost of new hours, or recalculate it when needed."""
        key = self.contract_key
        last = await async_get_last_statistic(self.hass, cost_statistic_id(self.site_id, key))
        stored = await self._cost_store.async_get(key)
        if last is None or stored != tariff.signature or last[0] < consumption_last:
            await self._async_rebuild_cost(tariff, readings)
            return
        last_start, last_sum = last
        new = [(r.start, r.consumption_liters) for r in readings if r.start > last_start]
        if any(tariff.period_index(start) is not None for start, _ in new):
            await self._async_rebuild_cost(tariff, readings)
            return
        async_import(
            self.hass,
            cost_metadata(self.site_id, key, self.hass.config.language),
            build_cost_statistics(hourly_costs(new, tariff), last_sum),
        )

    async def _async_rebuild_cost(self, tariff: Tariff, readings: Sequence[HourlyReading]) -> None:
        """Recalculate the cost of the imported history.

        In invoice mode, hours before the oldest invoiced period the API still
        returns keep the cost already imported (the app only lists about three
        years of invoices; older ones may have been priced from real invoices).
        """
        key = self.contract_key
        hours = await async_get_hourly_values(self.hass, statistic_id(self.site_id, key))
        # Hours imported in this cycle may not be in the database yet.
        known = hours[-1][0] if hours else None
        hours.extend(
            (r.start, r.consumption_liters)
            for r in sorted(readings, key=lambda r: r.start)
            if known is None or r.start > known
        )
        start_sum = 0.0
        if tariff.mode == COST_MODE_INVOICES and tariff.periods:
            cutoff = tariff.periods[0].start
            previous = await async_get_hourly_values(
                self.hass, cost_statistic_id(self.site_id, key)
            )
            kept = [value for start, value in previous if start < cutoff]
            if kept:
                start_sum = sum(kept)
                hours = [hour for hour in hours if hour[0] >= cutoff]
        async_import(
            self.hass,
            cost_metadata(self.site_id, key, self.hass.config.language),
            build_cost_statistics(hourly_costs(hours, tariff), start_sum),
        )
        await self._cost_store.async_set(key, tariff.signature)
        _LOGGER.debug("Recalculated the water cost of %d hours", len(hours))

    # History ------------------------------------------------------------------------

    def _async_start_history(self, last: tuple[datetime, float] | None) -> None:
        """Import in the background everything after ``last`` (all of it without one)."""
        self._history_task = self.config_entry.async_create_background_task(
            self.hass, self._async_import_history(last), f"{DOMAIN} history import"
        )

    async def _async_open_web(self) -> AguasGoClient | None:
        """Resume the website session left by the config flow, if there is one."""
        if (state := await self._web_store.async_load_session()) is None:
            return None
        return async_create_web_client(self.hass, self.site_id, state)

    async def _async_close_web(self, web: AguasGoClient | None) -> None:
        """Close and forget the website session: the app API takes over."""
        if web is None:
            return
        try:
            await web.logout()
        except AguasGoError as err:
            _LOGGER.debug("Could not close the website session: %s", err)
        await self._web_store.async_remove_session()

    async def _async_fetch_history(
        self, client: AguasGoAppClient | AguasGoClient, last: tuple[datetime, float] | None
    ) -> list[HourlyReading]:
        today = dt_util.now(LOCAL_TZ).date()
        if last is None:
            return await async_backfill_readings(client, today)
        first_day = last[0].astimezone(LOCAL_TZ).date()
        return list((await client.get_hourly_consumption(first_day, today)).readings)

    async def _async_fetch_history_from_web(
        self, web: AguasGoClient, last: tuple[datetime, float] | None
    ) -> list[HourlyReading] | None:
        """Read the history from the website (about 13 times fewer requests).

        Any problem, such as the session having ended, is not for the user to
        solve: the app API provides the same hours.
        """
        try:
            readings = await self._async_fetch_history(web, last)
        except AguasGoError as err:
            _LOGGER.info("The website stopped answering, continuing with the app: %s", err)
            return None
        return await async_correct_website_days(self.client, readings) if readings else None

    async def _async_import_history(self, last: tuple[datetime, float] | None) -> None:
        """Import the missing history, preferably from the website."""
        _LOGGER.info("Importing water consumption history; this can take several minutes")
        web = await self._async_open_web()
        try:
            readings = await self._async_fetch_history_from_web(web, last) if web else None
            from_web = readings is not None
            filled = True
            if readings is None:
                readings = await self._async_fetch_history(self.client, last)
            else:
                try:
                    readings = await async_fill_missing_hours(self.client, readings)
                except AguasGoError as err:
                    # The history check does it later.
                    _LOGGER.info("Could not complete the missing hours yet: %s", err)
                    filled = False
            tariff = await self._async_tariff()
        except AguasGoError as err:
            _LOGGER.warning("History import interrupted, it will be retried: %s", err)
            return
        # Not reached if Home Assistant stops meanwhile: the session is reused then.
        await self._async_close_web(web)
        if last is None and filled:
            await self._web_store.async_save_fill(self.contract_key, 0, dt_util.utcnow())
        rows = build_statistics(readings, last[0] if last else None, last[1] if last else 0.0)
        await self._async_import_consumption(rows)
        _LOGGER.info("Imported %d hours of water consumption history", len(rows))
        if rows:
            # The recorder may not have written the rows yet: publish the total now.
            self.total_liters = float(rows[-1]["sum"] or 0.0)
            self.async_update_listeners()
        if tariff is not None:
            if last is not None:
                await self._async_sync_cost(tariff, readings, last[0])
            else:
                hours = sorted((r.start, r.consumption_liters) for r in readings)
                async_import(
                    self.hass,
                    cost_metadata(self.site_id, self.contract_key, self.hass.config.language),
                    build_cost_statistics(hourly_costs(hours, tariff), 0.0),
                )
                await self._cost_store.async_set(self.contract_key, tariff.signature)
        await self._async_analyze()
        self.async_update_listeners()
        if (
            from_web
            and rows
            and self.total_liters is not None
            and await async_wait_imported(
                self.hass,
                statistic_id(self.site_id, self.contract_key),
                (rows[-1]["start"], self.total_liters),
            )
        ):
            # The app publishes the latest hours sooner than the website. The refresh
            # reads the imported hours back, so they must be in the database.
            self._history_task = None
            await self.async_request_refresh()

    async def _async_repair_history(self, last: tuple[datetime, float]) -> None:
        """Complete the imported history and correct its negative hours.

        The app and the website lack different hours. The website is only available
        after a synchronization; the app is asked again a few times, because it may
        answer that it has no data for days that it returns later.
        """
        stat_id = statistic_id(self.site_id, self.contract_key)
        if not await async_wait_imported(self.hass, stat_id, last):
            return
        hours = await async_get_hourly_values(self.hass, stat_id)
        readings = [HourlyReading(start=start, consumption_liters=value) for start, value in hours]
        negative = sum(value < 0 for _, value in hours)
        attempts, asked_at = await self._web_store.async_load_fill(self.contract_key)
        now = dt_util.utcnow()
        ask_app = attempts < FILL_MAX_ATTEMPTS and (
            asked_at is None or now - asked_at >= FILL_INTERVAL
        )
        web = await self._async_open_web()
        if web is not None:
            try:
                readings = await async_fill_missing_hours(web, readings)
            except AguasGoError as err:
                _LOGGER.info("The website stopped answering, continuing with the app: %s", err)
        try:
            if negative:
                readings = await async_correct_website_days(self.client, readings)
            if ask_app:
                known = len(readings)
                readings = await async_fill_missing_hours(self.client, readings)
                attempts = 0 if len(readings) > known else attempts + 1
                asked_at = now
            tariff = await self._async_tariff()
        except AguasGoError as err:
            _LOGGER.info("Could not check the imported history, it will be retried: %s", err)
            return
        await self._async_close_web(web)
        added = len(readings) - len(hours)
        if negative or added:
            rows = build_statistics(readings, None, 0.0)
            await self._async_import_consumption(rows)
            self.total_liters = float(rows[-1]["sum"] or 0.0)
            # The cost and the next refresh use the hours in the database.
            await async_wait_imported(self.hass, stat_id, (rows[-1]["start"], self.total_liters))
            if tariff is not None:
                await self._async_rebuild_cost(tariff, [])
            await self._async_analyze()
            self.async_update_listeners()
            _LOGGER.info(
                "Completed the water consumption history: %d missing hours added, "
                "%d negative hours corrected",
                added,
                negative,
            )
        if ask_app:
            await self._web_store.async_save_fill(self.contract_key, attempts, now)
        done = attempts >= FILL_MAX_ATTEMPTS or not missing_days(readings)
        self._history_check_at = None if done else (asked_at or now) + FILL_INTERVAL

    @property
    def backfill_running(self) -> bool:
        """Whether a history import is in progress."""
        return self._history_task is not None and not self._history_task.done()
