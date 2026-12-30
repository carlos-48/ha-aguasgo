"""Data update coordinator for the AguasGo integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from aguasgo import (
    AguasGoAppClient,
    AguasGoAuthError,
    AguasGoClient,
    AguasGoError,
    Contract,
    CurrentPeriod,
    HourlyReading,
    Invoice,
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
    DOCS_URL,
    DOMAIN,
    ERROR_RETRY_INTERVAL,
    FILL_INTERVAL,
    FILL_MAX_ATTEMPTS,
    ISSUE_NO_NEW_DATA,
    ISSUE_NO_READINGS,
    LONG_GAP_DAYS,
    MAX_IMPORT_DELAY,
    NO_NEW_DATA_AFTER,
    NO_READINGS_INTERVAL,
    RECENT_DAYS,
    REPAIR_MAX_DAYS,
    SEARCH_DELAYS,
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
from .schedule import LEARNING_INTERVAL, PublicationSchedule
from .statistics import (
    async_backfill_readings,
    async_complete_hours,
    async_correct_website_days,
    async_fill_missing_hours,
    async_get_hourly_values,
    async_get_last_statistic,
    async_get_stored_hours,
    async_get_sum_at,
    async_import,
    async_wait_imported,
    build_statistics,
    merge_statistics,
    missing_days,
    statistic_id,
    statistic_metadata,
)
from .usage import Usage, alert_settings, analyze, needed_days
from .web import MeterAnchor

if TYPE_CHECKING:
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


def no_readings_issue_id(entry: ConfigEntry) -> str:
    """Return the ID of the repair issue about missing hourly readings."""
    return f"{ISSUE_NO_READINGS}_{entry.entry_id}"


def no_new_data_issue_id(entry: ConfigEntry) -> str:
    """Return the ID of the repair issue about data that stopped arriving."""
    return f"{ISSUE_NO_NEW_DATA}_{entry.entry_id}"


@dataclass(frozen=True, slots=True, kw_only=True)
class Billing:
    """What the company says about the money."""

    period: CurrentPeriod | None
    """The consumption that has no invoice yet."""
    invoices: tuple[Invoice, ...]
    """Invoices listed by the app, oldest first."""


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
            update_interval=LEARNING_INTERVAL,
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
        self._import_failures = 0
        self._import_retry_at: datetime | None = None
        """When to try again a history import that was interrupted."""
        self._schedule: PublicationSchedule | None = None
        self._newest: datetime | None = None
        """Start of the newest hour seen, to know when the company publishes more."""
        self.cost_mode: str = config_entry.options.get(CONF_COST_MODE, COST_MODE_NONE)
        price = config_entry.options.get(CONF_PRICE)
        self.price: float | None = float(price) if price is not None else None
        anchor = config_entry.data.get(CONF_METER_ANCHOR)
        self.meter_anchor: MeterAnchor | None = MeterAnchor.from_dict(anchor) if anchor else None
        self._anchor_sum: float | None = None
        """Statistic sum at the end of the anchor hour (litres), once imported."""
        self._tariffs: dict[str, tuple[Tariff, datetime]] = {}
        self._unwritten: dict[datetime, float] = {}
        """Litres of the hours sent to the recorder that may not be in the database yet.

        The recorder writes nothing until Home Assistant has started, so nothing in
        the first refresh may wait for it: that would delay the whole startup.
        """
        self.total_liters: float | None = None
        """Imported consumption (statistic sum, litres), once known."""
        self.invoice_matches: dict[str, InvoiceMatch] = {}
        self._invoices: tuple[list[Invoice], datetime] | None = None
        self.billing: Billing | None = None
        self._billing_read: tuple[datetime | None, datetime] | None = None
        """Newest published hour when the billing data was read, and when that was."""
        self.alerts = alert_settings(config_entry.options)
        self.usage: Usage | None = None
        """Possible leaks and unusual consumption, once there is history."""

    async def _async_update_data(self) -> AguasGoData:
        """Fetch the latest hours and import them."""
        self.update_interval = ERROR_RETRY_INTERVAL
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
        now = dt_util.utcnow()
        latest = result[self.contract_key].latest if result else None
        self.update_interval = await self._async_next_interval(now, latest)
        if result:
            await self._async_refresh_billing(now)
            self._async_check_age(now)
        return AguasGoData(contracts=result, refreshed_at=now)

    async def _async_refresh_billing(self, now: datetime) -> None:
        """Read the period without an invoice and the invoices.

        They change with the hours of each day. They are an extra: no problem with
        them, not even a rejected session, may stop the consumption.
        """
        if self._billing_read is not None:
            newest, read_at = self._billing_read
            if newest == self._newest and now - read_at < TARIFF_REFRESH_INTERVAL:
                return
        self._billing_read = (self._newest, now)
        try:
            period = await self.client.get_current_period()
            invoices = await self._async_get_invoices(now)
        except AguasGoError as err:
            _LOGGER.info("Could not read the billing data, it will be retried: %s", err)
            return
        self.billing = Billing(period=period, invoices=tuple(invoices))

    async def _async_get_invoices(self, now: datetime) -> list[Invoice]:
        """Return the invoices listed by the app, read about once a day."""
        if self._invoices is None or now - self._invoices[1] >= TARIFF_REFRESH_INTERVAL:
            today = now.astimezone(LOCAL_TZ).date()
            invoices = await self.client.get_invoices(today - timedelta(days=6 * 366), today)
            self._invoices = (invoices, now)
        return self._invoices[0]

    def _async_check_age(self, now: datetime) -> None:
        """Tell the user when the company stops publishing hours."""
        issue_id = no_new_data_issue_id(self.config_entry)
        if self._newest is None or now - self._newest < NO_NEW_DATA_AFTER:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            learn_more_url=DOCS_URL,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_NO_NEW_DATA,
            translation_placeholders={
                "account": self.config_entry.title,
                "date": self._newest.astimezone(LOCAL_TZ).strftime("%d/%m/%Y"),
            },
        )

    async def _async_next_interval(self, now: datetime, latest: HourlyReading | None) -> timedelta:
        """Return the time until the next check, around the usual publication time."""
        if self._schedule is None:
            state = await self._web_store.async_load_state(self.contract_key)
            self._schedule = PublicationSchedule.from_dict(state.get("schedule", {}))
        if latest is None and await self._async_is_without_readings():
            return NO_READINGS_INTERVAL
        newest = latest.start if latest else None
        found_new = newest is not None and (self._newest is None or newest > self._newest)
        if found_new:
            self._newest = newest
        self._schedule.record(now, found_new=found_new)
        await self._web_store.async_update_state(
            self.contract_key, schedule=self._schedule.to_dict()
        )
        assert self._schedule.due is not None  # noqa: S101 - set by record()
        due = self._schedule.due
        if not self.backfill_running:
            pending = self._import_retry_at or self._history_check_at
            if pending is not None:
                due = min(due, max(pending, now + ERROR_RETRY_INTERVAL))
        return due - now

    async def _async_refresh_contract(self, contract: Contract) -> ContractData:
        last = await async_get_last_statistic(
            self.hass, statistic_id(self.site_id, self.contract_key)
        )
        if self._newest is None and last is not None:
            self._newest = last[0]
        today = dt_util.now(LOCAL_TZ).date()
        first_day = today - timedelta(days=RECENT_DAYS - 1)
        if last is not None:
            last_day = last[0].astimezone(LOCAL_TZ).date()
            if (today - last_day).days <= LONG_GAP_DAYS:
                first_day = min(first_day, last_day)
        recent = await self.client.get_hourly_consumption(first_day, today)
        await self._async_sync_statistics(recent.readings, last)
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
        known = [*self._unwritten, *([last[0]] if last else [])]
        if not known:
            return
        first = max(known) - timedelta(days=needed_days(self.alerts))
        self.usage = analyze(await self._async_get_hours(first), self.alerts)

    async def _async_get_hours(self, start: datetime | None = None) -> list[tuple[datetime, float]]:
        """Return the imported hours, including the ones still to be written."""
        stat_id = statistic_id(self.site_id, self.contract_key)
        hours = dict(await async_get_hourly_values(self.hass, stat_id, start))
        hours.update(
            (hour, liters)
            for hour, liters in self._unwritten.items()
            if start is None or hour >= start
        )
        return sorted(hours.items())

    async def _async_wait_written(self, last: tuple[datetime, float]) -> bool:
        """Wait until the database ends with these hours (only from background tasks)."""
        started = asyncio.Event()

        @callback
        def set_started(_hass: HomeAssistant) -> None:
            started.set()

        cancel = async_at_started(self.hass, set_started)
        try:
            await started.wait()
        finally:
            cancel()
        stat_id = statistic_id(self.site_id, self.contract_key)
        if not await async_wait_imported(self.hass, stat_id, last):
            _LOGGER.warning("The database did not write the water consumption in time")
            return False
        self._unwritten = {}
        return True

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
            self._unwritten = {row["start"]: float(row["state"] or 0.0) for row in rows}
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

    async def _async_sync_statistics(
        self, recent: tuple[HourlyReading, ...], last: tuple[datetime, float] | None
    ) -> None:
        """Import new hours; long absences are recovered in the background."""
        if self.backfill_running:
            return
        waiting = self._import_retry_at is not None and dt_util.utcnow() < self._import_retry_at
        if last is None:
            if waiting:
                return
            if recent or await self._async_may_search():
                self._async_start_history(None)
            return
        last_start, last_sum = last
        # Set before starting a background import, which updates it when it ends.
        self.total_liters = last_sum
        today = dt_util.now(LOCAL_TZ).date()
        if (today - last_start.astimezone(LOCAL_TZ).date()).days > LONG_GAP_DAYS and (
            not recent or recent[0].start > last_start + timedelta(hours=1)
        ):
            await self._async_import_consumption([])
            if not waiting:
                self._async_start_history(last)
            return
        rows = await self._async_merge(recent, last)
        if (tariff := await self._async_tariff()) is not None:
            await self._async_sync_cost(tariff, rows, last_start)
        if self._history_check_at is not None and dt_util.utcnow() >= self._history_check_at:
            newest = rows[-1]["start"] if rows else last_start
            self._history_task = self.config_entry.async_create_background_task(
                self.hass,
                self._async_repair_history((newest, self.total_liters)),
                f"{DOMAIN} history check",
            )

    async def _async_merge(
        self, readings: Sequence[HourlyReading], last: tuple[datetime, float]
    ) -> list[StatisticData]:
        """Import new hours and correct the ones published before they ended."""
        stored = (
            await async_get_stored_hours(
                self.hass, statistic_id(self.site_id, self.contract_key), readings[0].start
            )
            if readings
            else []
        )
        rows = merge_statistics(stored, readings, last[1])
        state = await self._web_store.async_load_state(self.contract_key)
        if not state.get("hours_completed"):
            # Older versions read the meter index at the end of the newest hour.
            values = {row["start"]: float(row["state"] or 0.0) for row in rows}
            self._correct_anchor(
                {
                    hour.start: values[hour.start] - hour.value
                    for hour in stored
                    if values.get(hour.start, hour.value) > hour.value
                }
            )
        await self._async_import_consumption(rows)
        if rows:
            self.total_liters = float(rows[-1]["sum"] or 0.0)
            hours = [
                HourlyReading(start=start, consumption_liters=0.0)
                for start in {last[0], *(hour.start for hour in stored)}
                | {row["start"] for row in rows}
            ]
            if rows[-1]["start"] > last[0] and missing_days(hours):
                # The server may return those hours later.
                now = dt_util.utcnow()
                await self._web_store.async_save_fill(self.contract_key, 0, now)
                self._history_check_at = now + FILL_INTERVAL
        return rows

    # Contracts without hourly readings ----------------------------------------------

    async def _async_is_without_readings(self) -> bool:
        """Whether a complete search found no hourly readings at all."""
        state = await self._web_store.async_load_state(self.contract_key)
        return self._newest is None and bool(state.get("searches"))

    async def _async_may_search(self) -> bool:
        """Whether to search the whole history although there are no recent hours."""
        state = await self._web_store.async_load_state(self.contract_key)
        if not (searches := int(state.get("searches", 0))):
            return True
        self._async_report_no_readings()
        searched_at = dt_util.parse_datetime(state["searched_at"])
        return (
            searches <= len(SEARCH_DELAYS)
            and searched_at is not None
            and dt_util.utcnow() - searched_at >= SEARCH_DELAYS[searches - 1]
        )

    def _async_report_no_readings(self) -> None:
        """Tell the user why there is no consumption."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            no_readings_issue_id(self.config_entry),
            is_fixable=False,
            learn_more_url=DOCS_URL,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_NO_READINGS,
            translation_placeholders={"account": self.config_entry.title},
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
            invoices = await self._async_get_invoices(now)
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
        self, tariff: Tariff, changed: Sequence[StatisticData], known: datetime
    ) -> None:
        """Import the cost of new and corrected hours, or recalculate it when needed.

        ``changed`` are the consumption rows just imported, and ``known`` the newest
        hour before them.
        """
        key = self.contract_key
        cost_id = cost_statistic_id(self.site_id, key)
        last = await async_get_last_statistic(self.hass, cost_id)
        stored = await self._cost_store.async_get(key)
        hours = [(row["start"], float(row["state"] or 0.0)) for row in changed]
        if (
            last is None
            or stored != tariff.signature
            or last[0] < known
            or any(tariff.period_index(start) is not None for start, _ in hours)
        ):
            await self._async_rebuild_cost(tariff)
            return
        start_sum = last[1]
        if hours and (replaced := await async_get_stored_hours(self.hass, cost_id, hours[0][0])):
            start_sum = replaced[0].sum - replaced[0].value
        async_import(
            self.hass,
            cost_metadata(self.site_id, key, self.hass.config.language),
            build_cost_statistics(hourly_costs(hours, tariff), start_sum),
        )

    async def _async_rebuild_cost(self, tariff: Tariff) -> None:
        """Recalculate the cost of the imported history.

        In invoice mode, hours before the oldest invoiced period the API still
        returns keep the cost already imported (the app only lists about three
        years of invoices; older ones may have been priced from real invoices).
        """
        key = self.contract_key
        hours = await self._async_get_hours()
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
            self._import_failures += 1
            delay = min(LEARNING_INTERVAL * 2 ** (self._import_failures - 1), MAX_IMPORT_DELAY)
            self._import_retry_at = dt_util.utcnow() + delay
            _LOGGER.warning("History import interrupted, it will be retried: %s", err)
            return
        self._import_failures, self._import_retry_at = 0, None
        # Not reached if Home Assistant stops meanwhile: the session is reused then.
        await self._async_close_web(web)
        if last is None and not readings:
            await self._async_no_history_found()
            return
        if last is None:
            await self._web_store.async_update_state(self.contract_key, hours_completed=True)
            ir.async_delete_issue(self.hass, DOMAIN, no_readings_issue_id(self.config_entry))
            if filled:
                await self._web_store.async_save_fill(self.contract_key, 0, dt_util.utcnow())
            rows = build_statistics(readings, None, 0.0)
            await self._async_import_consumption(rows)
            # The recorder may not have written the rows yet: publish the total now.
            self.total_liters = float(rows[-1]["sum"] or 0.0)
        else:
            rows = await self._async_merge(sorted(readings, key=lambda r: r.start), last)
        _LOGGER.info("Imported %d hours of water consumption history", len(rows))
        self.async_update_listeners()
        if tariff is not None:
            if last is not None:
                await self._async_sync_cost(tariff, rows, last[0])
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
            and await self._async_wait_written((rows[-1]["start"], self.total_liters))
        ):
            # The app publishes the latest hours sooner than the website. The refresh
            # reads the imported hours back, so they must be in the database.
            self._history_task = None
            await self.async_request_refresh()

    async def _async_no_history_found(self) -> None:
        """Remember that the meter has no hourly readings, and tell the user."""
        state = await self._web_store.async_load_state(self.contract_key)
        await self._web_store.async_update_state(
            self.contract_key,
            searches=int(state.get("searches", 0)) + 1,
            searched_at=dt_util.utcnow().isoformat(),
        )
        self._async_report_no_readings()
        _LOGGER.warning("The company has no hourly readings of this contract")

    async def _async_complete_old_hours(
        self, readings: list[HourlyReading]
    ) -> tuple[list[HourlyReading], dict[datetime, float]]:
        """Complete, once, the daily hours that older versions left half done."""
        state = await self._web_store.async_load_state(self.contract_key)
        if state.get("hours_completed"):
            return readings, {}
        today = dt_util.now(LOCAL_TZ).date()
        since = self.config_entry.created_at.astimezone(LOCAL_TZ).date() - timedelta(days=1)
        return await async_complete_hours(
            self.client, readings, max(since, today - timedelta(days=REPAIR_MAX_DAYS))
        )

    def _correct_anchor(self, completed: dict[datetime, float]) -> None:
        """Raise the meter index read at the end of an hour that was not complete."""
        if (anchor := self.meter_anchor) is None or anchor.start not in completed:
            return
        self.meter_anchor = MeterAnchor(
            start=anchor.start,
            reading_m3=round(anchor.reading_m3 + completed[anchor.start] / 1000, 4),
        )
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**self.config_entry.data, CONF_METER_ANCHOR: self.meter_anchor.to_dict()},
        )

    async def _async_repair_history(self, last: tuple[datetime, float]) -> None:
        """Complete the imported history and correct its wrong hours.

        The app and the website lack different hours. The website is only available
        after a synchronization; the app is asked again a few times, because it may
        answer that it has no data for days that it returns later.
        """
        stat_id = statistic_id(self.site_id, self.contract_key)
        if not await self._async_wait_written(last):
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
            readings, completed = await self._async_complete_old_hours(list(readings))
            tariff = await self._async_tariff()
        except AguasGoError as err:
            _LOGGER.info("Could not check the imported history, it will be retried: %s", err)
            return
        await self._async_close_web(web)
        self._correct_anchor(completed)
        added = len(readings) - len(hours)
        if negative or added or completed:
            rows = build_statistics(readings, None, 0.0)
            await self._async_import_consumption(rows)
            self.total_liters = float(rows[-1]["sum"] or 0.0)
            # The cost and the next refresh use the hours in the database.
            await self._async_wait_written((rows[-1]["start"], self.total_liters))
            if tariff is not None:
                await self._async_rebuild_cost(tariff)
            await self._async_analyze()
            self.async_update_listeners()
            _LOGGER.info(
                "Completed the water consumption history: %d missing hours added, "
                "%d negative and %d incomplete hours corrected",
                added,
                negative,
                len(completed),
            )
        await self._web_store.async_update_state(self.contract_key, hours_completed=True)
        if ask_app:
            await self._web_store.async_save_fill(self.contract_key, attempts, now)
        done = attempts >= FILL_MAX_ATTEMPTS or not missing_days(readings)
        self._history_check_at = None if done else (asked_at or now) + FILL_INTERVAL

    @property
    def backfill_running(self) -> bool:
        """Whether a history import is in progress."""
        return self._history_task is not None and not self._history_task.done()
