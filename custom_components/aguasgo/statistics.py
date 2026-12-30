"""Import of hourly water consumption into long-term statistics."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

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
    from collections.abc import AsyncGenerator, Iterable, Sequence

    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

_WINDOW_DAYS = 13  # the client adds one day per window (site limit: 15 days)
_EARLIEST = date(2010, 1, 1)
_IMPORT_CHECKS = 240
_TOLERANCE = 1e-6
_IMPORT_CHECK_INTERVAL = 0.5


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


async def async_wait_imported(
    hass: HomeAssistant, stat_id: str, last: tuple[datetime, float]
) -> bool:
    """Wait until the database ends with the hour and sum just imported.

    The recorder's own wait returns early if it is already writing the rows.
    """
    for _ in range(_IMPORT_CHECKS):
        current = await async_get_last_statistic(hass, stat_id)
        if current is not None and current[0] == last[0] and abs(current[1] - last[1]) < _TOLERANCE:
            return True
        await asyncio.sleep(_IMPORT_CHECK_INTERVAL)
    return False


async def async_get_hourly_values(
    hass: HomeAssistant, stat_id: str, start: datetime | None = None
) -> list[tuple[datetime, float]]:
    """Return the imported hours of a statistic as ``(start, state)``, oldest first."""
    result = await get_instance(hass).async_add_executor_job(
        partial(
            statistics_during_period,
            hass,
            start or datetime.combine(_EARLIEST, datetime.min.time(), dt_util.UTC),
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


async def async_get_stored_hours(
    hass: HomeAssistant, stat_id: str, start: datetime
) -> list[StoredHour]:
    """Return the imported hours since ``start`` with their sums, oldest first."""
    result = await get_instance(hass).async_add_executor_job(
        partial(
            statistics_during_period,
            hass,
            start,
            None,
            {stat_id},
            "hour",
            None,
            {"state", "sum"},
        )
    )
    return [
        StoredHour(
            start=dt_util.utc_from_timestamp(row["start"]),
            value=float(row.get("state") or 0.0),
            sum=float(row.get("sum") or 0.0),
        )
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


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredHour:
    """An hour already in the database."""

    start: datetime
    value: float
    sum: float
    """Accumulated value at the end of the hour."""


def merge_statistics(
    stored: Sequence[StoredHour],
    readings: Iterable[HourlyReading],
    last_sum: float,
    tolerance: float = 0.0,
) -> list[StatisticData]:
    """Return the rows to write so that the stored hours match the new readings.

    ``stored`` holds every imported hour from the first reading on (none if all the
    readings are newer). Readings win, except impossible ones, and stored hours
    without a reading stay. Only the rows from the first difference on are returned.

    Stored hours that differ up to ``tolerance`` stay too: the website changes some by
    1 L so that the total matches the meter, and the app does not.
    """
    values = {hour.start: hour.value for hour in stored}
    for reading in readings:
        liters, known = reading.consumption_liters, values.get(reading.start)
        if liters >= 0 and (known is None or known < 0 or abs(liters - known) > tolerance):
            values[reading.start] = liters
    sums = {hour.start: hour.sum for hour in stored}
    total = stored[0].sum - stored[0].value if stored else last_sum
    rows: list[StatisticData] = []
    for start in sorted(values):
        total += values[start]
        if rows or start not in sums or abs(sums[start] - total) > _TOLERANCE:
            rows.append(StatisticData(start=start, state=values[start], sum=total))
    return rows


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


@dataclass(frozen=True, slots=True, kw_only=True)
class Walk:
    """Where the search of the history, from today backwards, has got to."""

    before: date
    """Newest day not searched yet."""
    empty: int = 0
    """Windows without data in a row."""
    finished: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {"before": self.before.isoformat(), "empty": self.empty}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Walk:
        """Build an unfinished search from ``to_dict`` output."""
        return cls(before=date.fromisoformat(data["before"]), empty=int(data["empty"]))


async def async_walk_history(
    client: AguasGoAppClient | AguasGoClient, walk: Walk
) -> AsyncGenerator[tuple[tuple[HourlyReading, ...], Walk]]:
    """Yield the hourly history window by window, the newest first.

    History may contain long gaps, so the walk only finishes after
    ``BACKFILL_STOP_EMPTY_WINDOWS`` consecutive windows without data.
    """
    while not walk.finished:
        first = walk.before - timedelta(days=_WINDOW_DAYS - 1)
        try:
            readings = (await client.get_hourly_consumption(first, walk.before)).readings
        except AguasGoRequestError as err:
            _LOGGER.debug("The history ends at %s: %s", first, err)
            yield (), replace(walk, finished=True)
            return
        empty = 0 if readings else walk.empty + 1
        before = first - timedelta(days=1)
        walk = Walk(
            before=before,
            empty=empty,
            finished=empty >= BACKFILL_STOP_EMPTY_WINDOWS or before < _EARLIEST,
        )
        yield readings, walk


def missing_days(readings: Sequence[HourlyReading]) -> list[date]:
    """Return the local days with missing hours between the first and last reading."""
    if not readings:
        return []
    known = {reading.start for reading in readings}
    moment, last = min(known), max(known)
    days: set[date] = set()
    while (moment := moment + timedelta(hours=1)) < last:
        if moment not in known:
            days.add(moment.astimezone(LOCAL_TZ).date())
    return sorted(days)


async def async_fill_missing_hours(
    client: AguasGoAppClient | AguasGoClient, readings: Sequence[HourlyReading]
) -> list[HourlyReading]:
    """Add the missing hours that another source has; known hours never change.

    The app and the website lack different days of the same history. Neither adds
    the consumption of a gap to the next hour, so nothing is counted twice.
    """
    result = {reading.start: reading for reading in readings}
    if not (days := missing_days(readings)):
        return list(readings)
    first, last = min(result), max(result)
    ranges: list[tuple[date, date]] = []
    for day in days:
        if ranges and day - ranges[-1][1] == timedelta(days=1):
            ranges[-1] = (ranges[-1][0], day)
        else:
            ranges.append((day, day))
    for start, end in ranges:
        for reading in (await client.get_hourly_consumption(start, end)).readings:
            if first < reading.start < last and reading.consumption_liters >= 0:
                result.setdefault(reading.start, reading)
    return [result[start] for start in sorted(result)]


async def async_complete_hours(
    client: AguasGoAppClient, readings: Sequence[HourlyReading], since: date
) -> tuple[list[HourlyReading], dict[datetime, float]]:
    """Complete the hours that were imported before they ended.

    Versions up to 2026.12.11 never read the newest hour of a batch again. Only
    increases count: the website lowers some hours by 1 L to match the meter.
    Returns the readings and the litres added to each corrected hour.
    """
    result = {reading.start: reading for reading in readings}
    if not result:
        return [], {}
    added: dict[datetime, float] = {}
    last = max(result).astimezone(LOCAL_TZ).date()
    if since <= last:
        for reading in (await client.get_hourly_consumption(since, last)).readings:
            known = result.get(reading.start)
            if known is not None and reading.consumption_liters > known.consumption_liters:
                added[reading.start] = reading.consumption_liters - known.consumption_liters
                result[reading.start] = reading
    return [result[start] for start in sorted(result)], added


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


async def async_correct_website_days(
    client: AguasGoAppClient, readings: Sequence[HourlyReading]
) -> list[HourlyReading]:
    """Replace the website's impossible days with the app's data.

    The website drops the repeated hour of the 25-hour days, and once a day it
    adjusts the rounding of the hours to the meter index, which leaves some hours
    at -1 L. Positive adjustments are kept: they make the total match the meter.
    """
    by_day: dict[date, list[HourlyReading]] = {}
    for reading in readings:
        by_day.setdefault(reading.start.astimezone(LOCAL_TZ).date(), []).append(reading)
    negative = {day for day, rows in by_day.items() if any(r.consumption_liters < 0 for r in rows)}
    for day in sorted(negative | set(clock_back_days(readings))):
        full = (await client.get_hourly_consumption(day, day)).readings
        rows = by_day.get(day, [])
        if len(full) > len(rows) or (day in negative and len(full) == len(rows)):
            by_day[day] = list(full)
    return [reading for rows in by_day.values() for reading in rows]


def async_import(
    hass: HomeAssistant, metadata: StatisticMetaData, rows: list[StatisticData]
) -> None:
    """Queue statistic rows for import.

    Called even without rows so that metadata changes (such as the name after a
    language change or an update) reach the recorder.
    """
    async_add_external_statistics(hass, metadata, rows)
