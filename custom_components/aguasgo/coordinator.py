"""Data update coordinator for the AguasGo integration."""

from __future__ import annotations

import asyncio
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
    CONF_COST_MODE,
    CONF_PRICE,
    CONF_SITE,
    COST_MODE_FIXED,
    COST_MODE_INVOICES,
    COST_MODE_NONE,
    DATA_REFRESH_INTERVAL,
    DOMAIN,
    KEEPALIVE_INTERVAL,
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
    from collections.abc import Sequence

    from homeassistant.core import HomeAssistant

    from .helpers import CostStore, SessionStore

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
    """Keep the session alive, refresh data and import statistics."""

    config_entry: AguasGoConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: AguasGoConfigEntry,
        client: AguasGoAppClient,
        session_store: SessionStore,
        cost_store: CostStore,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=KEEPALIVE_INTERVAL,
            always_update=False,
        )
        self.client = client
        self.site_id: str = config_entry.data[CONF_SITE]
        self.site = get_site(self.site_id)
        self._session_store = session_store
        self._cost_store = cost_store
        self._contract_lock = asyncio.Lock()
        self._backfills: dict[str, asyncio.Task[None]] = {}
        self.cost_mode: str = config_entry.options.get(CONF_COST_MODE, COST_MODE_NONE)
        price = config_entry.options.get(CONF_PRICE)
        self.price: float | None = float(price) if price is not None else None
        self._tariffs: dict[str, tuple[Tariff, datetime]] = {}
        self.invoice_matches: dict[str, InvoiceMatch] = {}
        session_export = client.export_session()
        auth_at = session_export.get("authenticated_at") if isinstance(session_export, dict) else None
        self.session_started: datetime | None = (
            datetime.fromisoformat(auth_at) if auth_at and isinstance(auth_at, str) else (dt_util.utcnow() if client.is_authenticated else None)
        )
        self.last_session_hours: float | None = None

    async def _async_update_data(self) -> AguasGoData:
        """Keep the session alive and, when due, refresh consumption data."""
        try:
            contracts = await self.client.get_contracts()
            if self._refresh_due():
                data = AguasGoData(
                    contracts=await self._async_refresh_contracts(contracts),
                    refreshed_at=dt_util.utcnow(),
                )
            else:
                data = AguasGoData(
                    contracts={c.reference: self._previous(c) for c in contracts},
                    refreshed_at=self.data.refreshed_at,
                )
        except AguasGoAuthError as err:
            if self.session_started is not None:
                self.last_session_hours = round(
                    (dt_util.utcnow() - self.session_started).total_seconds() / 3600, 2
                )
                _LOGGER.warning(
                    "The website ended the session after %.2f h (logged in at %s): %s",
                    self.last_session_hours,
                    dt_util.as_local(self.session_started).isoformat(timespec="minutes"),
                    err,
                )
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="session_expired"
            ) from err
        except AguasGoError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            if self.client.is_authenticated:
                state = self.client.export_session()
                await self._session_store.async_save(state)
        return data

    def _refresh_due(self) -> bool:
        # ``data`` is None until the first successful refresh.
        data: AguasGoData | None = self.data
        if data is None or data.refreshed_at is None:
            return True
        return dt_util.utcnow() - data.refreshed_at >= DATA_REFRESH_INTERVAL

    def _previous(self, contract: Contract) -> ContractData:
        previous = self.data.contracts.get(contract.reference)
        if previous is None:
            return ContractData(contract=contract, latest=None, alarms=())
        return ContractData(contract=contract, latest=previous.latest, alarms=previous.alarms)

    async def _async_refresh_contracts(self, contracts: list[Contract]) -> dict[str, ContractData]:
        today = dt_util.now(LOCAL_TZ).date()
        multiple = len(contracts) > 1
        result: dict[str, ContractData] = {}
        for contract in contracts:
            async with self._contract_lock:
                if multiple:
                    await self.client.select_contract(contract)
                recent = await self.client.get_hourly_consumption(
                    today - timedelta(days=RECENT_DAYS - 1), today
                )
                await self._async_sync_statistics(contract, recent.readings, multiple=multiple)
            result[contract.reference] = ContractData(
                contract=contract,
                latest=recent.readings[-1] if recent.readings else None,
                alarms=recent.alarms,
            )
        return result

    async def _async_sync_statistics(
        self, contract: Contract, recent: tuple[HourlyReading, ...], *, multiple: bool
    ) -> None:
        """Import new hours; start the history backfill the first time."""
        stat_id = statistic_id(self.site_id, contract.reference)
        last = await async_get_last_statistic(self.hass, stat_id)
        if last is None:
            self._async_start_backfill(contract, multiple=multiple)
            return
        last_start, last_sum = last
        readings: tuple[HourlyReading, ...] = recent
        if not recent or recent[0].start > last_start + timedelta(hours=1):
            first_day = last_start.astimezone(LOCAL_TZ).date()
            readings = (
                await self.client.get_hourly_consumption(first_day, dt_util.now(LOCAL_TZ).date())
            ).readings
        rows = build_statistics(readings, last_start, last_sum)
        async_import(
            self.hass,
            statistic_metadata(self.site_id, contract.reference, self.hass.config.language),
            rows,
        )
        if rows:
            _LOGGER.debug("Imported %d new hours for contract %s", len(rows), stat_id)
        if (tariff := await self._async_tariff(contract)) is not None:
            await self._async_sync_cost(contract, tariff, readings, last_start)

    # Cost ---------------------------------------------------------------------------

    async def _async_tariff(self, contract: Contract) -> Tariff | None:
        """Return the tariff of a contract (call with the contract selected)."""
        if self.cost_mode == COST_MODE_FIXED and self.price is not None:
            return Tariff(mode=COST_MODE_FIXED, price=self.price)
        if self.cost_mode != COST_MODE_INVOICES:
            return None
        cached = self._tariffs.get(contract.reference)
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
        self.invoice_matches[contract.reference] = match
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
        self._tariffs[contract.reference] = (tariff, now)
        return tariff

    async def _async_sync_cost(
        self,
        contract: Contract,
        tariff: Tariff,
        readings: Sequence[HourlyReading],
        consumption_last: datetime,
    ) -> None:
        """Import the cost of new hours, or recalculate all of it when needed."""
        last = await async_get_last_statistic(
            self.hass, cost_statistic_id(self.site_id, contract.reference)
        )
        stored = await self._cost_store.async_get(contract.reference)
        if last is None or stored != tariff.signature or last[0] < consumption_last:
            await self._async_rebuild_cost(contract, tariff, readings)
            return
        last_start, last_sum = last
        new = [(r.start, r.consumption_liters) for r in readings if r.start > last_start]
        if any(tariff.period_index(start) is not None for start, _ in new):
            await self._async_rebuild_cost(contract, tariff, readings)
            return
        async_import(
            self.hass,
            cost_metadata(self.site_id, contract.reference, self.hass.config.language),
            build_cost_statistics(hourly_costs(new, tariff), last_sum),
        )

    async def _async_rebuild_cost(
        self, contract: Contract, tariff: Tariff, readings: Sequence[HourlyReading]
    ) -> None:
        """Recalculate the cost of the whole imported history."""
        hours = await async_get_hourly_values(
            self.hass, statistic_id(self.site_id, contract.reference)
        )
        # Hours imported in this cycle may not be in the database yet.
        known = hours[-1][0] if hours else None
        hours.extend(
            (r.start, r.consumption_liters)
            for r in sorted(readings, key=lambda r: r.start)
            if known is None or r.start > known
        )
        self._async_import_cost(contract, tariff, hours)
        await self._cost_store.async_set(contract.reference, tariff.signature)
        _LOGGER.debug("Recalculated the water cost of %d hours", len(hours))

    def _async_import_cost(
        self, contract: Contract, tariff: Tariff, hours: Sequence[tuple[datetime, float]]
    ) -> None:
        async_import(
            self.hass,
            cost_metadata(self.site_id, contract.reference, self.hass.config.language),
            build_cost_statistics(hourly_costs(hours, tariff), 0.0),
        )

    # History ------------------------------------------------------------------------

    def _async_start_backfill(self, contract: Contract, *, multiple: bool) -> None:
        task = self._backfills.get(contract.reference)
        if task is not None and not task.done():
            return
        self._backfills[contract.reference] = self.config_entry.async_create_background_task(
            self.hass,
            self._async_backfill(contract, multiple=multiple),
            f"{DOMAIN} history backfill",
        )

    async def _async_backfill(self, contract: Contract, *, multiple: bool) -> None:
        """Import the whole available history of a contract (first run only)."""
        _LOGGER.info("Importing water consumption history; this can take a few minutes")
        try:
            async with self._contract_lock:
                if multiple:
                    await self.client.select_contract(contract)
                readings = await async_backfill_readings(self.client, dt_util.now(LOCAL_TZ).date())
                tariff = await self._async_tariff(contract)
        except AguasGoError as err:
            _LOGGER.warning("History import interrupted, it will be retried: %s", err)
            return
        rows = build_statistics(readings, None, 0.0)
        async_import(
            self.hass,
            statistic_metadata(self.site_id, contract.reference, self.hass.config.language),
            rows,
        )
        _LOGGER.info("Imported %d hours of water consumption history", len(rows))
        if tariff is not None:
            hours = sorted((r.start, r.consumption_liters) for r in readings)
            self._async_import_cost(contract, tariff, hours)
            await self._cost_store.async_set(contract.reference, tariff.signature)

    @property
    def backfill_running(self) -> bool:
        """Whether a history import is in progress."""
        return any(not task.done() for task in self._backfills.values())
