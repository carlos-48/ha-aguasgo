"""Tests for the checks adapted to the publication time."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from aguasgo.const import LOCAL_TZ

from custom_components.aguasgo.schedule import (
    LEARNING_INTERVAL,
    OUTAGE_INTERVAL,
    PublicationSchedule,
)

if TYPE_CHECKING:
    from collections.abc import Callable

START = date(2026, 10, 10)


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    moment = START + timedelta(days=day)
    return datetime(moment.year, moment.month, moment.day, hour, minute, tzinfo=LOCAL_TZ)


def _run(
    batches: Callable[[int], list[datetime]], days: int, schedule: PublicationSchedule | None = None
) -> tuple[PublicationSchedule, Counter[int], dict[int, timedelta]]:
    """Follow the schedule; return the checks per day and the delay of each batch."""
    schedule = schedule or PublicationSchedule()
    published = sorted(moment for day in range(days) for moment in batches(day))
    now, end = _at(0, 0, 7), _at(days, 0)
    known = 0
    checks: Counter[int] = Counter()
    delays: dict[int, timedelta] = {}
    while now < end:
        available = sum(moment <= now for moment in published)
        for index in range(known, available):
            delays[index] = now - published[index]
        schedule.record(now, found_new=available > known)
        known = available
        checks[(now.astimezone(LOCAL_TZ).date() - START).days] += 1
        assert schedule.due is not None
        assert schedule.due > now
        now = schedule.due
        # The state survives a restart.
        schedule = PublicationSchedule.from_dict(schedule.to_dict())
    return schedule, checks, delays


@pytest.mark.parametrize(("hour", "minute"), [(8, 41), (14, 5), (23, 50), (0, 10), (3, 0)])
def test_learns_the_time_of_each_town(hour: int, minute: int) -> None:
    """After a few days, two or three checks a day are enough, all year round."""
    _, checks, delays = _run(lambda day: [_at(day, hour, minute)], 60)
    assert checks[1] == 12
    # One more on the night with a repeated hour.
    assert max(checks[day] for day in range(12, 59)) <= 4
    assert sum(checks[day] for day in range(12, 59)) / 47 <= 2.2
    assert max(delays[index] for index in range(12, 58)) <= timedelta(minutes=31)


def test_irregular_time() -> None:
    """Batches that move within an hour are still found soon."""
    _, checks, delays = _run(lambda day: [_at(day, 8, (day * 17) % 60)], 60)
    assert max(checks[day] for day in range(12, 59)) <= 5
    assert max(delays[index] for index in range(12, 58)) <= timedelta(minutes=31)


def test_one_late_day_changes_nothing() -> None:
    """A batch that is late once does not delay the following days."""
    _, checks, delays = _run(lambda day: [_at(day, 16 if day == 20 else 9)], 40)
    assert delays[20] <= timedelta(hours=2)
    assert checks[20] <= 11
    assert max(delays[index] for index in range(21, 39)) <= timedelta(minutes=31)


@pytest.mark.parametrize("new_hour", [6, 13])
def test_the_company_changes_the_time(new_hour: int) -> None:
    """The learned time follows a permanent change."""
    _, checks, delays = _run(lambda day: [_at(day, 9 if day < 20 else new_hour)], 60)
    assert max(delays[index] for index in range(20, 59)) <= timedelta(hours=3)
    assert max(checks[day] for day in range(30, 59)) <= 3
    assert max(delays[index] for index in range(30, 59)) <= timedelta(minutes=31)


def test_several_batches_a_day() -> None:
    """If hours arrive during the whole day, checks go on during the whole day."""
    _, checks, delays = _run(lambda day: [_at(day, hour) for hour in (3, 9, 15, 21)], 20)
    assert min(checks[day] for day in range(1, 19)) == 12
    assert max(delays.values()) <= LEARNING_INTERVAL


def test_nothing_published() -> None:
    """Without news for days, checks become rare but never stop."""
    schedule, checks, delays = _run(lambda day: [_at(day, 9)] if day < 20 or day == 35 else [], 45)
    assert max(checks[day] for day in range(24, 35)) <= 11
    assert delays[20] <= OUTAGE_INTERVAL
    assert schedule.first_check_minute is not None


def test_hours_found_after_a_long_absence_do_not_count() -> None:
    """Starting Home Assistant in the evening does not move the learned time."""
    schedule, _, _ = _run(lambda day: [_at(day, 9)], 20)
    learned = schedule.first_check_minute
    schedule.record(_at(20, 20), found_new=True)
    assert schedule.first_check_minute == learned
    assert schedule.due is not None
    assert schedule.due.astimezone(LOCAL_TZ).date() == START + timedelta(days=21)
    # And starting it before the usual time waits for it.
    schedule.record(_at(21, 1), found_new=False)
    assert schedule.due.astimezone(LOCAL_TZ).hour in {8, 9}
    assert schedule.due.astimezone(LOCAL_TZ).date() == START + timedelta(days=21)
