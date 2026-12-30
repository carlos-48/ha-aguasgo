"""Data update coordinator for the AguasGo integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.recorder.models import StatisticData
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.loader import async_get_loaded_integration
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

from .cache import CachedData, DataCache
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
    ERROR_DELAYS,
    ERRORS_TO_REPORT,
    FILL_INTERVAL,
    FILL_MAX_ATTEMPTS,
    HISTORY_DONE,
    HISTORY_IMPORTING,
    HISTORY_NONE,
    HISTORY_RETRYING,
    IMPORT_GROWTH,
    ISSUE_CONNECTION,
    ISSUE_IMPORT,
    ISSUE_NO_NEW_DATA,
    ISSUE_NO_READINGS,
    KEEP_DATA_FOR,
    LONG_GAP_DAYS,
    MAX_IMPORT_DELAY,
    NO_NEW_DATA_AFTER,
    NO_READINGS_INTERVAL,
    PENDING_CHECK_INTERVAL,
    RECENT_DAYS,
    REFRESH_SOON,
    REPAIR_MAX_DAYS,
    REREAD_DAYS,
    REREAD_INTERVAL,
    REREAD_TOLERANCE,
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
    Walk,
    async_complete_hours,
    async_correct_website_days,
    async_fill_missing_hours,
    async_get_hourly_values,
    async_get_last_statistic,
    async_get_stored_hours,
    async_get_sum_at,
    async_import,
    async_wait_imported,
    async_walk_history,
    build_statistics,
    merge_statistics,
    missing_days,
    statistic_id,
    statistic_metadata,
)
from .usage import Usage, alert_settings, analyze, needed_days
from .web import MeterAnchor

if TYPE_CHECKING:
    from collections.abc import Coroutine, Sequence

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


def issue_id(issue: str, entry: ConfigEntry) -> str:
    """Return the ID of a repair issue of one account."""
    return f"{issue}_{entry.entry_id}"


@dataclass(frozen=True, slots=True, kw_only=True)
class Billing:
    """What the company says about the money."""

    period: CurrentPeriod | None
    """The consumption that has no invoice yet."""
    invoices: tuple[Invoice, ...]
    """Invoices listed by the app, oldest first."""


class HistoryBusyError(Exception):
    """There is already work on the history."""


class AguasGoCoordinator(DataUpdateCoordinator[AguasGoData]):
    """Refresh data and import statistics (the client logs in when needed)."""

    config_entry: AguasGoConfigEntry

    logged_in = False
    """Whether the client has the credentials: a start with cached data has no login."""
    refresh_failures = 0
    _rejected = False
    """Whether the company rejected the login: the user has to act."""
    _refreshed_at: datetime | None = None
    import_error: str | None = None
    importing = False
    without_readings = False
    """Whether the meter seems not to send hourly readings."""
    history_since: datetime | None = None
    """Oldest imported hour."""
    _walk: Walk | None = None
    _skipped = False
    """Whether a refresh left its hours out because of work on the history."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: AguasGoConfigEntry,
        client: AguasGoAppClient,
        cost_store: CostStore,
        web_store: WebStore,
        cache: DataCache,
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
        self._cache = cache
        self._update_lock = asyncio.Lock()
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

    # Start with the last data --------------------------------------------------------

    def _settings(self) -> str:
        """Return a fingerprint of what the stored statistics depend on."""
        version = async_get_loaded_integration(self.hass, DOMAIN).version
        return f"{version}|{self.cost_mode}|{self.price}"

    async def async_restore(self) -> bool:
        """Show the data of the last refresh, without asking the company.

        Returns ``False`` if there is none: a normal first refresh is needed then.
        """
        cached = await self._cache.async_load()
        if cached is None or cached.contract_key != self.contract_key:
            return False
        last = await async_get_last_statistic(
            self.hass, statistic_id(self.site_id, self.contract_key)
        )
        if last is None:
            return False
        self._newest, self.total_liters = last
        await self._async_import_consumption([])  # locates the meter anchor
        await self._async_analyze()
        if cached.invoices is not None and cached.billing_read_at is not None:
            self.billing = Billing(period=cached.period, invoices=cached.invoices)
            self._billing_read = (self._newest, cached.billing_read_at)
        now = dt_util.utcnow()
        self._async_check_age(now)
        state = await self._web_store.async_load_state(self.contract_key)
        self._schedule = PublicationSchedule.from_dict(state.get("schedule", {}))
        self.history_since = dt_util.parse_datetime(state.get("since") or "")
        due = self._schedule.due
        same_hours = (
            cached.latest is not None
            and cached.latest.start == self._newest
            and abs(cached.total_liters - self.total_liters) < 1e-6  # noqa: PLR2004
        )
        self.update_interval = (
            due - now
            if due is not None
            and due > now
            and same_hours
            and cached.settings == self._settings()
            and state.get("hours_completed")
            and not state.get("walk")
            and await self._web_store.async_load_session() is None
            else REFRESH_SOON
        )
        self._refreshed_at = cached.refreshed_at
        self.async_set_updated_data(
            AguasGoData(
                contracts={
                    self.contract_key: ContractData(
                        contract=Contract(
                            reference=cached.reference,
                            address="",
                            town="",
                            status=cached.status,
                            selection_code="",
                        ),
                        latest=cached.latest,
                        alarms=cached.alarms,
                    )
                },
                refreshed_at=cached.refreshed_at,
            )
        )
        return True

    async def _async_save_cache(self, data: AguasGoData) -> None:
        contract = data.contracts.get(self.contract_key)
        if contract is None or self.total_liters is None or data.refreshed_at is None:
            return
        await self._cache.async_save(
            CachedData(
                contract_key=self.contract_key,
                settings=self._settings(),
                refreshed_at=data.refreshed_at,
                reference=contract.contract.reference,
                status=contract.contract.status,
                latest=contract.latest,
                total_liters=self.total_liters,
                alarms=contract.alarms,
                period=self.billing.period if self.billing else None,
                invoices=self.billing.invoices if self.billing else None,
                billing_read_at=self._billing_read[1] if self._billing_read else None,
            )
        )

    @property
    def has_recent_data(self) -> bool:
        """Whether the last data is still worth showing after a failure."""
        return (
            not self._rejected
            and self._refreshed_at is not None
            and dt_util.utcnow() - self._refreshed_at < KEEP_DATA_FOR
        )

    # Refresh ------------------------------------------------------------------------

    async def _async_update_data(self) -> AguasGoData:
        """Fetch the latest hours and import them (one refresh at a time)."""
        async with self._update_lock:
            try:
                data = await self._async_fetch()
            except AguasGoAuthError as err:
                self._async_report(ISSUE_CONNECTION, active=False)
                self._rejected = True
                self.async_update_listeners()
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN,
                    translation_key="login_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            except AguasGoError as err:
                self._async_count_failure(err)
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="update_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            self.refresh_failures, self._rejected = 0, False
            self._refreshed_at = data.refreshed_at
            self._async_report(ISSUE_CONNECTION, active=False)
            await self._async_save_cache(data)
            return data

    async def _async_fetch(self) -> AguasGoData:
        if not self.logged_in:
            data = self.config_entry.data
            await self.client.login(data[CONF_EMAIL], data[CONF_PASSWORD])
            self.logged_in = True
        contracts = await self.client.get_contracts()
        result: dict[str, ContractData] = {}
        if contracts:
            # The app API exposes the contract selected in the account.
            result[self.contract_key] = await self._async_refresh_contract(contracts[0])
        now = dt_util.utcnow()
        latest = result[self.contract_key].latest if result else None
        self.update_interval = await self._async_next_interval(now, latest)
        if result:
            await self._async_refresh_billing(now)
            self._async_check_age(now)
        return AguasGoData(contracts=result, refreshed_at=now)

    @callback
    def _async_count_failure(self, error: AguasGoError) -> None:
        """Try again later each time, and tell the user if it goes on."""
        self.refresh_failures += 1
        self.update_interval = ERROR_DELAYS[min(self.refresh_failures, len(ERROR_DELAYS)) - 1]
        if self._refreshed_at is None:
            return
        if self.refresh_failures >= ERRORS_TO_REPORT:
            self._async_report(
                ISSUE_CONNECTION,
                date=self._refreshed_at.astimezone(LOCAL_TZ).strftime("%d/%m/%Y %H:%M"),
                error=str(error),
            )
        if not self.has_recent_data:
            # Only the first failure updates the entities.
            self.async_update_listeners()

    @callback
    def _async_report(self, issue: str, *, active: bool = True, **placeholders: str) -> None:
        """Show or remove a notice in Repairs."""
        if not active:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id(issue, self.config_entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id(issue, self.config_entry),
            is_fixable=False,
            learn_more_url=DOCS_URL,
            severity=ir.IssueSeverity.WARNING,
            translation_key=issue,
            translation_placeholders={"account": self.config_entry.title, **placeholders},
        )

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
        if self._newest is None or now - self._newest < NO_NEW_DATA_AFTER:
            self._async_report(ISSUE_NO_NEW_DATA, active=False)
        else:
            self._async_report(
                ISSUE_NO_NEW_DATA,
                date=self._newest.astimezone(LOCAL_TZ).strftime("%d/%m/%Y"),
            )

    async def _async_next_interval(self, now: datetime, latest: HourlyReading | None) -> timedelta:
        """Return the time until the next check, around the usual publication time."""
        if self._schedule is None:
            state = await self._web_store.async_load_state(self.contract_key)
            self._schedule = PublicationSchedule.from_dict(state.get("schedule", {}))
        self.without_readings = latest is None and await self._async_is_without_readings()
        if self.without_readings:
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
                due = min(due, max(pending, now + PENDING_CHECK_INTERVAL))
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
            self._unwritten.update((row["start"], float(row["state"] or 0.0)) for row in rows)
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
            self._skipped = True
            return
        waiting = self._import_retry_at is not None and dt_util.utcnow() < self._import_retry_at
        if last is None:
            if waiting:
                return
            if recent or await self._async_may_search():
                self._unwritten = {}
                self._async_start_history(self._async_import_all(None))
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
                self._async_start_history(self._async_import_absence(last))
            return
        rows = await self._async_merge(recent, last)
        if (tariff := await self._async_tariff()) is not None:
            await self._async_sync_cost(tariff, rows, last_start)
        if not waiting:
            await self._async_start_pending(rows[-1]["start"] if rows else last_start)

    async def _async_start_pending(self, newest: datetime) -> None:
        """Start the most urgent work on the history, if there is any."""
        now = dt_util.utcnow()
        state = await self._web_store.async_load_state(self.contract_key)
        self.history_since = dt_util.parse_datetime(state.get("since") or "")
        if walk := state.get("walk"):
            self._async_start_history(self._async_import_all(Walk.from_dict(walk)))
            return
        assert self.total_liters is not None  # noqa: S101 - set by the caller
        if self._history_check_at is not None and now >= self._history_check_at:
            self._async_start_history(
                self._async_repair_history((newest, self.total_liters)), importing=False
            )
            return
        reread_at = dt_util.parse_datetime(state.get("reread_at") or "")
        if reread_at is None or now - reread_at >= REREAD_INTERVAL:
            await self._web_store.async_update_state(self.contract_key, reread_at=now.isoformat())
            if reread_at is not None:
                since = now.astimezone(LOCAL_TZ).date() - timedelta(days=REREAD_DAYS)
                self._async_start_history(self._async_reread(since), importing=False)

    async def _async_merge(
        self,
        readings: Sequence[HourlyReading],
        last: tuple[datetime, float],
        tolerance: float = 0.0,
    ) -> list[StatisticData]:
        """Import new hours and correct the ones published before they ended."""
        stored = (
            await async_get_stored_hours(
                self.hass, statistic_id(self.site_id, self.contract_key), readings[0].start
            )
            if readings
            else []
        )
        rows = merge_statistics(stored, readings, last[1], tolerance)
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
        self._async_report(ISSUE_NO_READINGS)
        searched_at = dt_util.parse_datetime(state["searched_at"])
        return (
            searches <= len(SEARCH_DELAYS)
            and searched_at is not None
            and dt_util.utcnow() - searched_at >= SEARCH_DELAYS[searches - 1]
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

    def _async_start_history(
        self, work: Coroutine[Any, Any, None], *, importing: bool = True
    ) -> None:
        """Work on the history in the background; refreshes leave it alone meanwhile."""
        self._history_task = self.config_entry.async_create_background_task(
            self.hass, self._async_run(work, importing=importing), f"{DOMAIN} history"
        )

    async def _async_run(self, work: Coroutine[Any, Any, None], *, importing: bool) -> None:
        self.importing = importing
        try:
            await work
        finally:
            self.importing = False
            self.async_update_listeners()
        if not self._skipped:
            return
        # A refresh found new hours meanwhile. The next one reads the imported hours
        # back, so they must be in the database.
        self._skipped = False
        if self._unwritten and self.total_liters is not None:
            await self._async_wait_written((max(self._unwritten), self.total_liters))
        self._history_task = None
        await self.async_request_refresh()

    async def async_reimport(self, since: date) -> None:
        """Read again, in the background, every day from ``since``.

        Raises:
            HistoryBusyError: if there is work on the history already.

        """
        async with self._update_lock:
            if self.backfill_running or self.total_liters is None:
                raise HistoryBusyError
            self._async_start_history(self._async_reread(since))
        self.async_update_listeners()

    async def _async_reread(self, since: date) -> None:
        """Add the hours missing since a day and correct the ones that changed."""
        today = dt_util.now(LOCAL_TZ).date()
        try:
            readings = (await self.client.get_hourly_consumption(since, today)).readings
            tariff = await self._async_tariff()
        except AguasGoError as err:
            _LOGGER.warning("Could not read the hours since %s again: %s", since, err)
            return
        if self._unwritten and self.total_liters is not None:
            newest = (max(self._unwritten), self.total_liters)
            if not await self._async_wait_written(newest):
                return
        last = await async_get_last_statistic(
            self.hass, statistic_id(self.site_id, self.contract_key)
        )
        if last is None or not readings:
            return
        rows = await self._async_merge(readings, last, REREAD_TOLERANCE)
        _LOGGER.info("Read the hours since %s again", since)
        if not rows:
            return
        if self.history_since is not None and rows[0]["start"] < self.history_since:
            self.history_since = rows[0]["start"]
            await self._web_store.async_update_state(
                self.contract_key, since=self.history_since.isoformat()
            )
        if tariff is not None:
            await self._async_sync_cost(tariff, rows, last[0])
        await self._async_analyze()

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

    async def _async_import_all(self, walk: Walk | None) -> None:
        """Import the whole history, the newest hours first, or go on with it.

        It takes many minutes, so what is found is stored on the way: the user sees
        it soon, and an interruption does not lose it.
        """
        _LOGGER.info("Importing water consumption history; this can take several minutes")
        known: dict[datetime, float] = {}
        if walk is not None:
            known = dict(await self._async_get_hours())
            oldest = min(known)
            if self.history_since != oldest:
                # The database lost the last part, or somebody deleted it.
                walk = Walk(before=oldest.astimezone(LOCAL_TZ).date())
        web = await self._async_open_web()
        resumed = len(known)
        try:
            if web is not None:
                try:
                    walk = await self._async_walk(web, walk, known)
                except AguasGoError as err:
                    # Such as the session having ended: not for the user to solve.
                    _LOGGER.info("The website stopped answering, continuing with the app: %s", err)
                    walk = self._walk
                if not known:
                    walk = None
            from_web = len(known) > resumed
            if walk is None or not walk.finished:
                walk = await self._async_walk(self.client, walk, known)
        except AguasGoError as err:
            self._async_import_failed(err)
            return
        self._async_import_done()
        if not known:
            await self._async_close_web(web)
            await self._async_no_history_found()
            return
        if from_web:
            await self._async_complete_from_app(known)
        else:
            await self._web_store.async_save_fill(self.contract_key, 0, dt_util.utcnow())
        # Not reached if Home Assistant stops meanwhile: the session is reused then.
        await self._async_close_web(web)
        await self._web_store.async_update_state(self.contract_key, walk=None)
        _LOGGER.info("Imported %d hours of water consumption history", len(known))
        # The app publishes the latest hours sooner than the website.
        self._skipped = self._skipped or from_web

    async def _async_complete_from_app(self, known: dict[datetime, float]) -> None:
        """Add the hours that the website lacks."""
        readings = [HourlyReading(start=s, consumption_liters=v) for s, v in sorted(known.items())]
        try:
            readings = await async_fill_missing_hours(self.client, readings)
        except AguasGoError as err:
            _LOGGER.info("Could not complete the missing hours yet: %s", err)
            return  # the history check does it later
        await self._web_store.async_save_fill(self.contract_key, 0, dt_util.utcnow())
        if len(readings) > len(known):
            known.update((r.start, r.consumption_liters) for r in readings)
            await self._async_store_history(known, None)

    async def _async_walk(
        self,
        client: AguasGoAppClient | AguasGoClient,
        walk: Walk | None,
        known: dict[datetime, float],
    ) -> Walk:
        """Add the older hours to ``known``, storing them from time to time."""
        self._walk = walk = walk or Walk(before=dt_util.now(LOCAL_TZ).date())
        stored = len(known)
        try:
            async for window, reached in async_walk_history(client, walk):
                readings: Sequence[HourlyReading] = window
                if readings and client is not self.client:
                    readings = await async_correct_website_days(self.client, readings)
                # What was stored may be more complete than what comes now.
                known.update(
                    (r.start, r.consumption_liters) for r in readings if r.start not in known
                )
                self._walk = walk = reached
                if len(known) > stored * IMPORT_GROWTH:
                    await self._async_store_history(known, walk)
                    stored = len(known)
        except AguasGoError:
            if len(known) > stored:
                await self._async_store_history(known, walk)
            raise
        if len(known) > stored:
            await self._async_store_history(known, walk)
        return walk

    async def _async_store_history(self, known: dict[datetime, float], walk: Walk | None) -> None:
        """Write the history found so far with its cost, and where the search is."""
        hours = sorted(known.items())
        total = 0.0
        rows: list[StatisticData] = []
        for start, liters in hours:
            total += liters
            rows.append(StatisticData(start=start, state=liters, sum=total))
        await self._async_import_consumption(rows)
        self.total_liters = total
        self.history_since = hours[0][0]
        changes: dict[str, Any] = {"since": hours[0][0].isoformat(), "hours_completed": True}
        if walk is not None:
            changes["walk"] = walk.to_dict()
        await self._web_store.async_update_state(self.contract_key, **changes)
        self._async_report(ISSUE_NO_READINGS, active=False)
        try:
            tariff = await self._async_tariff()
        except AguasGoError as err:
            _LOGGER.info("Could not read the prices yet: %s", err)
            tariff = None
        if tariff is not None:
            async_import(
                self.hass,
                cost_metadata(self.site_id, self.contract_key, self.hass.config.language),
                build_cost_statistics(hourly_costs(hours, tariff), 0.0),
            )
            await self._cost_store.async_set(self.contract_key, tariff.signature)
        await self._async_analyze()
        self.async_update_listeners()

    async def _async_import_absence(self, last: tuple[datetime, float]) -> None:
        """Import the hours of a long time without connection."""
        first_day = last[0].astimezone(LOCAL_TZ).date()
        today = dt_util.now(LOCAL_TZ).date()
        web = await self._async_open_web()
        readings: Sequence[HourlyReading] = ()
        try:
            if web is not None:
                try:
                    readings = (await web.get_hourly_consumption(first_day, today)).readings
                    readings = await async_correct_website_days(self.client, readings)
                    readings = await async_fill_missing_hours(self.client, readings)
                except AguasGoError as err:
                    _LOGGER.info("The website stopped answering, continuing with the app: %s", err)
                    readings = ()
            if not readings:
                readings = (await self.client.get_hourly_consumption(first_day, today)).readings
            tariff = await self._async_tariff()
        except AguasGoError as err:
            self._async_import_failed(err)
            return
        self._async_import_done()
        await self._async_close_web(web)
        rows = await self._async_merge(sorted(readings, key=lambda r: r.start), last)
        _LOGGER.info("Imported %d hours of water consumption history", len(rows))
        if tariff is not None:
            await self._async_sync_cost(tariff, rows, last[0])
        await self._async_analyze()
        self._skipped = self._skipped or web is not None

    @callback
    def _async_import_done(self) -> None:
        self._import_failures, self._import_retry_at, self.import_error = 0, None, None
        self._async_report(ISSUE_IMPORT, active=False)

    @callback
    def _async_import_failed(self, error: AguasGoError) -> None:
        """Try the import again later each time, and tell the user if it goes on."""
        self._import_failures += 1
        delay = min(LEARNING_INTERVAL * 2 ** (self._import_failures - 1), MAX_IMPORT_DELAY)
        self._import_retry_at = dt_util.utcnow() + delay
        self.import_error = str(error)
        _LOGGER.warning("History import interrupted, it will be retried: %s", error)
        if self._import_failures >= ERRORS_TO_REPORT:
            self._async_report(ISSUE_IMPORT, error=str(error))

    async def _async_no_history_found(self) -> None:
        """Remember that the meter has no hourly readings, and tell the user."""
        state = await self._web_store.async_load_state(self.contract_key)
        await self._web_store.async_update_state(
            self.contract_key,
            searches=int(state.get("searches", 0)) + 1,
            searched_at=dt_util.utcnow().isoformat(),
        )
        self.without_readings = True
        self._async_report(ISSUE_NO_READINGS)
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
        self.history_since = hours[0][0]
        await self._web_store.async_update_state(self.contract_key, since=hours[0][0].isoformat())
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
    def history_status(self) -> str:
        """Return how the import of the history is going."""
        if self.importing:
            return HISTORY_IMPORTING
        if self._import_retry_at is not None:
            return HISTORY_RETRYING
        return HISTORY_NONE if self.without_readings else HISTORY_DONE

    @property
    def next_import(self) -> datetime | None:
        """Return when an interrupted import will be tried again."""
        return self._import_retry_at

    @property
    def backfill_running(self) -> bool:
        """Whether a history import is in progress."""
        return self._history_task is not None and not self._history_task.done()
