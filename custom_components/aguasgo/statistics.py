"""Import of hourly water consumption into long-term statistics."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfVolume
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from aguasgo import AguasGoAppClient, AguasGoClient, AguasGoRequestError, HourlyReading
from aguasgo.const import LOCAL_TZ

from .const import BACKFILL_STOP_EMPTY_WINDOWS, DOMAIN

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

_WINDOW_DAYS = 13  # the client adds one day per window (site limit: 15 days)
_EARLIEST = date(2010, 1, 1)


def statistic_id(site_id: str, reference: str) -> str:
    """Return the external statistic ID of a contract's consumption."""
    slug = re.sub(r"[^a-z0-9]+", "_", f"{site_id}_{reference}".lower()).strip("_")
    return f"{DOMAIN}:{slug}_consumption"


_NAMES: dict[str, str] = {
    "ca": "Consum d'aigua {reference}",
    "en": "Water consumption {reference}",
    "es": "Consumo de agua {reference}",
}


def statistic_name(reference: str, language: str) -> str:
    """Return the statistic name in the Home Assistant language (English fallback)."""
    template = _NAMES.get(language.split("-", maxsplit=1)[0].lower(), _NAMES["en"])
    return template.format(reference=reference)


def statistic_metadata(site_id: str, reference: str, language: str) -> StatisticMetaData:
    """Return the metadata of a contract's consumption statistic."""
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=statistic_name(reference, language),
        source=DOMAIN,
        statistic_id=statistic_id(site_id, reference),
        unit_class=VolumeConverter.UNIT_CLASS,
        unit_of_measurement=UnitOfVolume.LITERS,
    )


async def async_get_last_statistic(
    hass: HomeAssistant, stat_id: str
) -> tuple[datetime, float] | None:
    """Return the start and sum of the newest imported hour, if any."""
    last = await get_instance(hass).async_add_executor_job(
        partial(get_last_statistics, hass, 1, stat_id, convert_units=True, types={"sum"})
    )
    if not (rows := last.get(stat_id)):
        return None
    row = rows[0]
    return dt_util.utc_from_timestamp(row["start"]), float(row.get("sum") or 0.0)


async def async_get_hourly_values(
    hass: HomeAssistant, stat_id: str
) -> list[tuple[datetime, float]]:
    """Return every imported hour of a statistic as ``(start, state)``, oldest first."""
    result = await get_instance(hass).async_add_executor_job(
        partial(
            statistics_during_period,
            hass,
            datetime.combine(_EARLIEST, datetime.min.time(), dt_util.UTC),
            None,
            {stat_id},
            "hour",
            None,
            {"state"},
        )
    )
    return [
        (dt_util.utc_from_timestamp(row["start"]), float(row.get("state") or 0.0))
        for row in result.get(stat_id, [])
    ]


async def async_get_sum_at(hass: HomeAssistant, stat_id: str, start: datetime) -> float | None:
    """Return the statistic sum of one hour, if it was imported."""
    result = await get_instance(hass).async_add_executor_job(
        partial(
            statistics_during_period,
            hass,
            start,
            start + timedelta(hours=1),
            {stat_id},
            "hour",
            None,
            {"sum"},
        )
    )
    for row in result.get(stat_id, []):
        if dt_util.utc_from_timestamp(row["start"]) == start:
            return float(row.get("sum") or 0.0)
    return None


def build_statistics(
    readings: Iterable[HourlyReading], after: datetime | None, start_sum: float
) -> list[StatisticData]:
    """Turn readings newer than ``after`` into cumulative statistic rows."""
    rows: list[StatisticData] = []
    total = start_sum
    for reading in sorted(readings, key=lambda r: r.start):
        if after is not None and reading.start <= after:
            continue
        total += reading.consumption_liters
        rows.append(StatisticData(start=reading.start, state=reading.consumption_liters, sum=total))
    return rows


async def async_backfill_readings(
    client: AguasGoAppClient | AguasGoClient, until: date
) -> list[HourlyReading]:
    """Collect all available hourly history up to ``until``, going backwards.

    History may contain long gaps, so the walk only stops after
    ``BACKFILL_STOP_EMPTY_WINDOWS`` consecutive windows without data.
    """
    readings: list[HourlyReading] = []
    empty = 0
    window_end = until
    while empty < BACKFILL_STOP_EMPTY_WINDOWS and window_end >= _EARLIEST:
        window_start = window_end - timedelta(days=_WINDOW_DAYS - 1)
        try:
            result = await client.get_hourly_consumption(window_start, window_end)
        except AguasGoRequestError as err:
            _LOGGER.debug("History backfill stopped at %s: %s", window_start, err)
            break
        if result.readings:
            readings.extend(result.readings)
            empty = 0
        else:
            empty += 1
        window_end = window_start - timedelta(days=1)
    _LOGGER.debug("History backfill collected %d hourly readings", len(readings))
    return readings


def clock_back_days(readings: Sequence[HourlyReading]) -> list[date]:
    """Return the local days with 25 hours (last Sunday of October) in a range."""
    if not readings:
        return []
    days = [reading.start.astimezone(LOCAL_TZ).date() for reading in readings]
    first, last = min(days), max(days)
    result = []
    for year in range(first.year, last.year + 1):
        day = date(year, 10, 31)
        day -= timedelta(days=(day.weekday() + 1) % 7)
        if first <= day <= last:
            result.append(day)
    return result


async def async_restore_repeated_hours(
    client: AguasGoAppClient, readings: list[HourlyReading]
) -> list[HourlyReading]:
    """Replace the 25-hour days with the app's data: the website drops an hour."""
    for day in clock_back_days(readings):
        full = (await client.get_hourly_consumption(day, day)).readings
        others = [r for r in readings if r.start.astimezone(LOCAL_TZ).date() != day]
        if len(full) > len(readings) - len(others):
            readings = [*others, *full]
    return readings


def async_import(
    hass: HomeAssistant, metadata: StatisticMetaData, rows: list[StatisticData]
) -> None:
    """Queue statistic rows for import.

    Called even without rows so that metadata changes (such as the name after a
    language change or an update) reach the recorder.
    """
    async_add_external_statistics(hass, metadata, rows)
