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
    AguasGoError,
    Contract,
    HourlyReading,
    get_site,
)
from aguasgo.const import LOCAL_TZ

from .const import (
    CONF_CONTRACT_KEY,
    CONF_COST_MODE,
    CONF_METER_OFFSET,
    CONF_PRICE,
    CONF_SITE,
    COST_MODE_FIXED,
    COST_MODE_INVOICES,
    COST_MODE_NONE,
    DATA_REFRESH_INTERVAL,
    DOMAIN,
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
from .statistics import (
    async_backfill_readings,
    async_get_hourly_values,
    async_get_last_statistic,
    async_import,
    build_statistics,
    statistic_id,
    statistic_metadata,
)

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from homeassistant.core import HomeAssistant

    from .helpers import CostStore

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
        self._backfills: dict[str, asyncio.Task[None]] = {}
        self.cost_mode: str = config_entry.options.get(CONF_COST_MODE, COST_MODE_NONE)
        price = config_entry.options.get(CONF_PRICE)
        self.price: float | None = float(price) if price is not None else None
        offset = config_entry.options.get(CONF_METER_OFFSET)
        self.meter_offset: float | None = float(offset) if offset is not None else None
        self._tariffs: dict[str, tuple[Tariff, datetime]] = {}
        self.total_liters: float | None = None
        """Imported consumption (statistic sum, litres), once known."""
        self.invoice_matches: dict[str, InvoiceMatch] = {}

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
        total = await self._async_sync_statistics(recent.readings)
        if total is not None:
            self.total_liters = total
        return ContractData(
            contract=contract,
            latest=recent.readings[-1] if recent.readings else None,
            alarms=recent.alarms,
        )

    @property
    def meter_index(self) -> float | None:
        """Meter index at the end of the latest imported hour (m³), if calibrated."""
        if self.meter_offset is None or self.total_liters is None:
            return None
        return round(self.meter_offset + self.total_liters / 1000, 3)

    async def _async_sync_statistics(self, recent: tuple[HourlyReading, ...]) -> float | None:
        """Import new hours (start the history backfill the first time).

        Returns the statistic sum (litres) after the import, if known.
        """
        key = self.contract_key
        stat_id = statistic_id(self.site_id, key)
        last = await async_get_last_statistic(self.hass, stat_id)
        if last is None:
            self._async_start_backfill()
            return None
        last_start, last_sum = last
        readings: tuple[HourlyReading, ...] = recent
        if not recent or recent[0].start > last_start + timedelta(hours=1):
            first_day = last_start.astimezone(LOCAL_TZ).date()
            readings = (
                await self.client.get_hourly_consumption(first_day, dt_util.now(LOCAL_TZ).date())
            ).readings
        rows = build_statistics(readings, last_start, last_sum)
        async_import(
            self.hass, statistic_metadata(self.site_id, key, self.hass.config.language), rows
        )
        if rows:
            _LOGGER.debug("Imported %d new hours for %s", len(rows), stat_id)
        if (tariff := await self._async_tariff()) is not None:
            await self._async_sync_cost(tariff, readings, last_start)
        return float(rows[-1]["sum"] or 0.0) if rows else last_sum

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

    def _async_start_backfill(self) -> None:
        task = self._backfills.get(self.contract_key)
        if task is not None and not task.done():
            return
        self._backfills[self.contract_key] = self.config_entry.async_create_background_task(
            self.hass, self._async_backfill(), f"{DOMAIN} history backfill"
        )

    async def _async_backfill(self) -> None:
        """Import the whole available history (first run only)."""
        key = self.contract_key
        _LOGGER.info("Importing water consumption history; this can take several minutes")
        try:
            readings = await async_backfill_readings(self.client, dt_util.now(LOCAL_TZ).date())
            tariff = await self._async_tariff()
        except AguasGoError as err:
            _LOGGER.warning("History import interrupted, it will be retried: %s", err)
            return
        rows = build_statistics(readings, None, 0.0)
        async_import(
            self.hass, statistic_metadata(self.site_id, key, self.hass.config.language), rows
        )
        _LOGGER.info("Imported %d hours of water consumption history", len(rows))
        if rows:
            # The recorder may not have written the rows yet: publish the total now.
            self.total_liters = float(rows[-1]["sum"] or 0.0)
            self.async_update_listeners()
        if tariff is not None:
            hours = sorted((r.start, r.consumption_liters) for r in readings)
            async_import(
                self.hass,
                cost_metadata(self.site_id, key, self.hass.config.language),
                build_cost_statistics(hourly_costs(hours, tariff), 0.0),
            )
            await self._cost_store.async_set(key, tariff.signature)

    @property
    def backfill_running(self) -> bool:
        """Whether a history import is in progress."""
        return any(not task.done() for task in self._backfills.values())
