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
    AguasGoAuthError,
    AguasGoClient,
    AguasGoError,
    Contract,
    HourlyReading,
    get_site,
)
from aguasgo.const import LOCAL_TZ

from .const import CONF_SITE, DATA_REFRESH_INTERVAL, DOMAIN, KEEPALIVE_INTERVAL, RECENT_DAYS
from .statistics import (
    async_backfill_readings,
    async_get_last_statistic,
    async_import,
    build_statistics,
    statistic_id,
    statistic_metadata,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .helpers import SessionStore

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
        client: AguasGoClient,
        session_store: SessionStore,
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
        self._contract_lock = asyncio.Lock()
        self._backfills: dict[str, asyncio.Task[None]] = {}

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
                await self._session_store.async_save(self.client.export_session())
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

    @property
    def backfill_running(self) -> bool:
        """Whether a history import is in progress."""
        return any(not task.done() for task in self._backfills.values())
