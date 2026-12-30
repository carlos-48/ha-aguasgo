"""Tests for the import of the history by parts, the weekly check and the action."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from aguasgo import AguasGoConnectionError, HourlyConsumption
from aguasgo.const import LOCAL_TZ
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.aguasgo.const import (
    CONF_COST_MODE,
    CONF_PRICE,
    COST_MODE_FIXED,
    DOMAIN,
    REREAD_DAYS,
)
from custom_components.aguasgo.cost import cost_statistic_id
from custom_components.aguasgo.statistics import (
    StoredHour,
    async_get_hourly_values,
    async_get_stored_hours,
    merge_statistics,
    statistic_id,
)
from custom_components.aguasgo.usage import by_month
from custom_components.aguasgo.web import WebStore

from .conftest import (
    HISTORY_START,
    REFERENCE,
    SITE,
    UNIQUE_ID,
    hourly,
    refresh_if_needed,
    serve_history,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant, State
    from pytest_homeassistant.common import MockConfigEntry

NOW = datetime(2026, 12, 19, 10, 30, tzinfo=UTC)
TODAY = NOW.date()
PUBLISHED = NOW - timedelta(hours=3)
DAY = timedelta(days=1)
STAT_ID = statistic_id(SITE, REFERENCE)
COST_ID = cost_statistic_id(SITE, REFERENCE)
FIXED = {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1000.0}
PREFIX = "sensor.emivasa_valencia_12345678_001"
DAYS = (TODAY - HISTORY_START).days + 1

type Serve = Callable[[date, date], HourlyConsumption]


@pytest.fixture(autouse=True)
def frozen_time(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Freeze time at a known instant."""
    freezer.move_to(NOW)
    return freezer


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await refresh_if_needed(hass, entry)
    await _settle(hass)


async def _advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await _settle(hass)


def _state(hass: HomeAssistant, name: str) -> State:
    state = hass.states.get(f"{PREFIX}_{name}")
    assert state is not None, name
    return state


async def _check(hass: HomeAssistant, since: date, liters: float) -> None:
    """Check that consumption and cost are complete and their sums consistent."""
    for stat_id in (STAT_ID, COST_ID):
        hours = await async_get_stored_hours(hass, stat_id, datetime(2020, 1, 1, tzinfo=UTC))
        assert hours[0].start.astimezone(LOCAL_TZ).date() == since
        assert len(hours) == (hours[-1].start - hours[0].start) / timedelta(hours=1) + 1
        total = 0.0
        for hour in hours:
            total += hour.value
            assert hour.sum == pytest.approx(total)
        assert total == pytest.approx(liters)


async def test_history_is_stored_on_the_way(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """An interruption keeps the newest hours, and the import goes on from there."""
    hass.config_entries.async_update_entry(mock_entry, options=FIXED)
    limit = date(2026, 11, 1)
    good = serve_history(PUBLISHED)

    def serve(start: date, end: date) -> HourlyConsumption:
        if end < limit:
            raise AguasGoConnectionError("down")
        return good(start, end)

    mock_client.get_hourly_consumption.side_effect = serve
    await _setup(hass, mock_entry)
    # Whole windows of 13 days from today backwards.
    since = TODAY - timedelta(days=13 * 4 - 1)
    await _check(hass, since, 2.0 * 52)
    status = _state(hass, "consumption_history")
    assert status.state == "retrying"
    assert status.attributes["last_error"] == "down"
    assert status.attributes["next_attempt"] == NOW + timedelta(hours=2)
    assert status.attributes["since"].astimezone(LOCAL_TZ).date() == since
    assert float(_state(hass, "last_full_day_consumption").state) == 2.0

    # Also after a restart, and without asking for those days again.
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    mock_client.get_hourly_consumption.reset_mock()
    mock_client.get_hourly_consumption.side_effect = good
    await _setup(hass, mock_entry)
    await _check(hass, HISTORY_START, 2.0 * DAYS)
    asked = [call.args for call in mock_client.get_hourly_consumption.await_args_list]
    assert next(end for start, end in asked if (end - start).days == 12) == since - DAY
    status = _state(hass, "consumption_history")
    assert status.state == "up_to_date"
    assert status.attributes["since"].astimezone(LOCAL_TZ).date() == HISTORY_START

    # Finished: it is not started again.
    mock_client.get_hourly_consumption.reset_mock()
    await _advance(hass, frozen_time, timedelta(hours=2, minutes=1))
    assert mock_client.get_hourly_consumption.await_count <= 2


async def test_first_hours_are_shown_while_importing(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """The user does not wait for the whole history to see something."""
    seen: list[tuple[str, str]] = []
    good = serve_history(PUBLISHED)

    def serve(start: date, end: date) -> HourlyConsumption:
        if end < HISTORY_START and hass.states.get(f"{PREFIX}_consumption_history"):
            seen.append(
                (
                    _state(hass, "consumption_history").state,
                    _state(hass, "last_full_day_consumption").state,
                )
            )
        return good(start, end)

    mock_client.get_hourly_consumption.side_effect = serve
    await _setup(hass, mock_entry)
    assert seen[-1] == ("importing", "2.0")


async def test_interrupted_import_whose_hours_were_lost(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """After a power cut, the note of the progress may be newer than the database."""
    hass.config_entries.async_update_entry(mock_entry, options=FIXED)
    mock_client.get_hourly_consumption.side_effect = serve_history(PUBLISHED)
    with patch("custom_components.aguasgo.statistics._EARLIEST", TODAY - 20 * DAY):
        await _setup(hass, mock_entry)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await WebStore(hass, UNIQUE_ID).async_update_state(
        REFERENCE, walk={"before": "2026-10-01", "empty": 0}, since="2026-10-02T00:00:00+00:00"
    )
    await _setup(hass, mock_entry)
    await _check(hass, HISTORY_START, 2.0 * DAYS)


async def test_hours_published_during_the_import(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """A refresh leaves the history alone meanwhile, so another one follows."""
    refreshed = False
    serve: Serve = serve_history(PUBLISHED - DAY)

    async def answer(start: date, end: date) -> HourlyConsumption:
        nonlocal refreshed, serve
        if end < HISTORY_START and not refreshed:
            refreshed = True
            serve = serve_history(PUBLISHED)
            await mock_entry.runtime_data.async_refresh()
        return serve(start, end)

    mock_client.get_hourly_consumption.side_effect = answer
    await _setup(hass, mock_entry)
    hours = await async_get_hourly_values(hass, STAT_ID)
    assert hours[-1][0] == PUBLISHED.replace(minute=0)


def _changed(changes: dict[datetime, float]) -> Serve:
    good = serve_history(PUBLISHED)

    def serve(start: date, end: date) -> HourlyConsumption:
        readings = tuple(
            type(r)(start=r.start, consumption_liters=changes.get(r.start, r.consumption_liters))
            for r in good(start, end).readings
        )
        return HourlyConsumption(readings=readings, alarms=())

    return serve


async def test_weekly_check(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """Corrections of the company are found, but not mere rounding."""
    hass.config_entries.async_update_entry(mock_entry, options=FIXED)
    mock_client.get_hourly_consumption.side_effect = serve_history(PUBLISHED)
    await _setup(hass, mock_entry)
    await _advance(hass, frozen_time, timedelta(hours=2, minutes=1))
    noon = datetime(2026, 12, 14, 11, tzinfo=UTC)
    mock_client.get_hourly_consumption.side_effect = _changed(
        {noon: 30.0, noon + timedelta(hours=1): 1.0}
    )
    mock_client.get_hourly_consumption.reset_mock()
    long_reads = 0
    for _ in range(8 * 4):
        await _advance(hass, frozen_time, timedelta(hours=6))
    for call in mock_client.get_hourly_consumption.await_args_list:
        long_reads += (call.args[1] - call.args[0]).days >= REREAD_DAYS
    assert long_reads == 1
    values = dict(await async_get_hourly_values(hass, STAT_ID))
    assert (values[noon], values[noon + timedelta(hours=1)]) == (30.0, 0.0)
    await _check(hass, HISTORY_START, 2.0 * DAYS + 30.0)


async def _reimport(hass: HomeAssistant, entry_id: str, since: date) -> None:
    await hass.services.async_call(
        DOMAIN,
        "reimport",
        {"config_entry_id": entry_id, "start_date": since.isoformat()},
        blocking=True,
    )


async def test_reimport(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """The user can read older days again, even before the oldest imported one."""
    hass.config_entries.async_update_entry(mock_entry, options=FIXED)
    good = serve_history(PUBLISHED)
    first = date(2026, 10, 1)

    def later(start: date, end: date) -> HourlyConsumption:
        if end < first:
            return HourlyConsumption(readings=(), alarms=())
        return good(max(start, first), end)

    mock_client.get_hourly_consumption.side_effect = later
    await _setup(hass, mock_entry)
    await _check(hass, first, 2.0 * ((TODAY - first).days + 1))
    wrong = datetime(2026, 11, 5, 11, tzinfo=UTC)
    mock_client.get_hourly_consumption.side_effect = _changed({wrong: 50.0})
    since = date(2026, 9, 10)
    await _reimport(hass, mock_entry.entry_id, since)
    assert _state(hass, "consumption_history").state == "importing"
    with pytest.raises(ServiceValidationError) as error:
        await _reimport(hass, mock_entry.entry_id, since)
    assert error.value.translation_key == "history_busy"
    await _settle(hass)
    status = _state(hass, "consumption_history")
    assert status.state == "up_to_date"
    assert status.attributes["since"].astimezone(LOCAL_TZ).date() == since
    await _check(hass, since, 2.0 * ((TODAY - since).days + 1) + 50.0)

    # A failure changes nothing.
    mock_client.get_hourly_consumption.side_effect = AguasGoConnectionError("down")
    await _reimport(hass, mock_entry.entry_id, since)
    await _settle(hass)
    await _check(hass, since, 2.0 * ((TODAY - since).days + 1) + 50.0)


async def test_reimport_errors(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    mock_client.get_hourly_consumption.side_effect = serve_history(PUBLISHED)
    await _setup(hass, mock_entry)
    for entry_id, since, key in (
        ("other", TODAY, "entry_not_loaded"),
        (mock_entry.entry_id, TODAY + DAY, "invalid_start_date"),
        (mock_entry.entry_id, TODAY - timedelta(days=400), "invalid_start_date"),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await _reimport(hass, entry_id, since)
        assert error.value.translation_key == key


def test_merge_tolerance() -> None:
    """Impossible hours are always replaced."""
    readings = hourly(date(2026, 12, 1), date(2026, 12, 1)).readings[:4]
    stored = []
    total = 0.0
    for reading, liters in zip(readings, (1.0, -1.0, 5.0, 0.0), strict=True):
        total += liters
        stored.append(StoredHour(start=reading.start, value=liters, sum=total))
    rows = merge_statistics(stored, readings, total, 1.0)
    assert [row["state"] for row in rows] == [0.0, 0.0, 0.0]
    assert [row["sum"] for row in rows] == [1.0, 1.0, 1.0]


def test_months() -> None:
    """Months follow the local time, also across a year and a clock change."""

    def hours(first: date, last: date) -> list[tuple[datetime, float]]:
        moment = datetime(first.year, first.month, first.day, tzinfo=LOCAL_TZ).astimezone(UTC)
        end = datetime(last.year, last.month, last.day, tzinfo=LOCAL_TZ).astimezone(UTC)
        result: list[tuple[datetime, float]] = []
        while moment < end:
            result.append((moment, 1.0))
            moment += timedelta(hours=1)
        return result

    months = by_month(hours(date(2026, 11, 20), date(2027, 1, 3)))
    assert (months.start, months.consumption) == (date(2027, 1, 1), 48.0)
    assert (months.previous_start, months.previous) == (date(2026, 12, 1), 31 * 24.0)
    assert by_month(hours(date(2026, 10, 1), date(2026, 11, 2))).previous == 31 * 24.0 + 1
    assert by_month(hours(date(2026, 10, 9), date(2026, 11, 2))).previous is None


async def test_month_sensors(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    mock_client.get_hourly_consumption.side_effect = serve_history(PUBLISHED)
    await _setup(hass, mock_entry)
    month = _state(hass, "consumption_this_month")
    assert float(month.state) == pytest.approx(0.002 * 19)
    assert month.attributes["since"] == date(2026, 12, 1)
    previous = _state(hass, "consumption_last_month")
    assert float(previous.state) == pytest.approx(0.002 * 30)
    assert previous.attributes["since"] == date(2026, 11, 1)
    assert float(_state(hass, "daily_average_of_the_last_30_days").state) == 2.0
