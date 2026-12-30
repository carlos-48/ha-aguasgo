"""Detection of possible leaks and unusual consumption (no Home Assistant imports)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
from statistics import median
from typing import TYPE_CHECKING, Any, Final

from aguasgo.const import LOCAL_TZ

from .const import (
    ALERTS,
    CONF_ALERTS,
    CONF_HOURS,
    CONF_MAX_LITERS,
    CONF_MAX_PERCENT,
    CONF_MIN_EXTRA,
    CONF_MIN_FLOW,
    CONF_PERIODS,
    PERIOD_DAYS,
    RUN_ALERTS,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_HOUR = timedelta(hours=1)

SPREAD_HOURS: Final = 20
"""Identical consecutive hours that reveal an estimate.

When readings are lost, the company spreads the consumption evenly over the
missing hours. A real leak never gives exactly the same litres for so long.
"""

MIN_COVERAGE: Final = 0.9
"""Share of the hours of a period that must be known to use it."""


RECENT: Final = timedelta(hours=24)
"""How long a finished run is still reported.

Hours are published in batches: a run may be over when it becomes known.
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class Run:
    """Consecutive hours in which the water did not stop running."""

    since: datetime
    until: datetime
    hours: int
    min_flow: float
    """Litres in the quietest hour: a leak is not larger than this."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Day:
    """Consumption of one local day."""

    start: datetime
    consumption: float
    minimum: float
    """Litres in the quietest hour: never zero if something leaks all the time."""
    quietest: datetime
    """Start of the (first) quietest hour."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Comparison:
    """Consumption of the latest period compared with the previous ones."""

    end: datetime
    consumption: float
    usual: float | None
    """Median of the previous periods, if enough of them are known."""

    @property
    def percent(self) -> float | None:
        """Return the difference from the usual consumption (%)."""
        if not self.usual:
            return None
        return (self.consumption / self.usual - 1) * 100


def _estimated_hours(hours: Sequence[tuple[datetime, float]]) -> set[datetime]:
    """Return the hours that the company estimated instead of measuring."""
    result: set[datetime] = set()
    for liters, group in groupby(hours, key=lambda hour: hour[1]):
        starts = [start for start, _ in group]
        if liters > 0 and len(starts) >= SPREAD_HOURS:
            result.update(starts)
    return result


def find_run(hours: Sequence[tuple[datetime, float]], required: int, min_flow: float) -> Run | None:
    """Return the latest run of ``required`` hours in a row with ``min_flow`` litres.

    ``hours`` are sorted. Estimated hours neither confirm nor rule out a run;
    a missing hour ends it.
    """
    estimated = _estimated_hours(hours)
    current: list[tuple[datetime, float]] = []
    found: list[tuple[datetime, float]] = []
    previous: datetime | None = None
    for start, liters in hours:
        if liters < min_flow or (previous is not None and start - previous != _HOUR):
            current = []
        previous = start
        if liters >= min_flow and start not in estimated:
            current.append((start, liters))
            if len(current) >= required:
                found = current
    if not found or found[-1][0] <= hours[-1][0] - RECENT:
        return None
    return Run(
        since=found[0][0],
        until=found[-1][0] + _HOUR,
        hours=len(found),
        min_flow=min(liters for _, liters in found),
    )


def last_midnight(moment: datetime) -> datetime:
    """Return the start of the local day of ``moment``."""
    local = moment.astimezone(LOCAL_TZ)
    return local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0).astimezone(UTC)


def compare(
    hours: Mapping[datetime, float], end: datetime, days: int, periods: int
) -> Comparison | None:
    """Compare the ``days`` before ``end`` with the ``periods`` of equal length before."""

    def total(index: int) -> float | None:
        first = end - timedelta(days=days * (index + 1))
        known = [
            liters
            for hour in range(days * 24)
            if (liters := hours.get(first + hour * _HOUR)) is not None
        ]
        if len(known) < days * 24 * MIN_COVERAGE:
            return None
        return sum(known)

    if (consumption := total(0)) is None:
        return None
    previous = [value for index in range(1, periods + 1) if (value := total(index)) is not None]
    return Comparison(
        end=end,
        consumption=consumption,
        usual=median(previous) if len(previous) * 2 >= periods else None,
    )


def last_full_day(hours: Mapping[datetime, float], end: datetime) -> Day | None:
    """Return the latest local day with all its hours known (23 or 25 some days)."""
    midnight = last_midnight(end)
    first = last_midnight(midnight - _HOUR)
    count = int((midnight - first) / _HOUR)
    known = [
        (liters, first + index * _HOUR)
        for index in range(count)
        if (liters := hours.get(first + index * _HOUR)) is not None
    ]
    if len(known) < count:
        return None
    minimum, quietest = min(known)
    return Day(
        start=first,
        consumption=sum(liters for liters, _ in known),
        minimum=minimum,
        quietest=quietest,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Months:
    """Consumption of the calendar month of the newest hour and of the one before."""

    start: date
    consumption: float
    previous_start: date
    previous: float | None
    """``None`` if the history does not cover that month."""


def by_month(hours: Sequence[tuple[datetime, float]]) -> Months:
    """Add up the hours (sorted, at least one) of the last two months."""

    def month(day: date) -> list[float]:
        return [
            liters
            for start, liters in hours
            if (local := start.astimezone(LOCAL_TZ)).year == day.year and local.month == day.month
        ]

    start = hours[-1][0].astimezone(LOCAL_TZ).date().replace(day=1)
    previous_start = (start - timedelta(days=1)).replace(day=1)
    previous = month(previous_start)
    expected = (start - previous_start).days * 24
    return Months(
        start=start,
        consumption=sum(month(start)),
        previous_start=previous_start,
        previous=sum(previous) if len(previous) >= expected * MIN_COVERAGE else None,
    )


def is_high(comparison: Comparison, settings: Mapping[str, Any]) -> bool:
    """Return whether the consumption exceeds any of the limits.

    The percentage needs a minimum of extra litres: twice almost nothing is
    still almost nothing.
    """
    limit = settings[CONF_MAX_LITERS]
    if limit is not None and comparison.consumption >= limit:
        return True
    percent, usual = comparison.percent, comparison.usual
    return (
        settings[CONF_MAX_PERCENT] is not None
        and percent is not None
        and usual is not None
        and percent >= settings[CONF_MAX_PERCENT]
        and comparison.consumption - usual >= (settings[CONF_MIN_EXTRA] or 0)
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Usage:
    """Result of the analysis of the published hours."""

    runs: dict[str, Run | None]
    comparisons: dict[str, Comparison | None]
    last_day: Day | None
    months: Months


def alert_settings(options: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the settings of every alert: the user's or the default ones."""
    chosen = options.get(CONF_ALERTS, {})
    return {alert: {**default, **chosen.get(alert, {})} for alert, default in ALERTS.items()}


def needed_days(settings: Mapping[str, Mapping[str, Any]]) -> int:
    """Return how many days of history the analysis needs."""
    compared = max(
        days * (int(settings[alert][CONF_PERIODS]) + 1) for alert, days in PERIOD_DAYS.items()
    )
    return max(compared, 2 * 31) + 2


def analyze(
    hours: Sequence[tuple[datetime, float]], settings: Mapping[str, Mapping[str, Any]]
) -> Usage | None:
    """Look for leaks and unusual consumption in the published hours.

    The newest hour is left out: it is published before it ends, often as zero,
    and that would hide a leak.
    """
    if len(hours) < 2:  # noqa: PLR2004
        return None
    months = by_month(hours)
    hours = hours[:-1]
    end = hours[-1][0] + _HOUR
    known = dict(hours)
    return Usage(
        runs={
            alert: find_run(
                hours, int(settings[alert][CONF_HOURS]), float(settings[alert][CONF_MIN_FLOW])
            )
            for alert in RUN_ALERTS
        },
        comparisons={
            # Weeks and months end at midnight, so they change once a day.
            alert: compare(
                known,
                end if days == 1 else last_midnight(end),
                days,
                int(settings[alert][CONF_PERIODS]),
            )
            for alert, days in PERIOD_DAYS.items()
        },
        last_day=last_full_day(known, end),
        months=months,
    )
