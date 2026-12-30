"""Tests for the daily batches: incomplete hours, check times and missing readings."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from aguasgo import AguasGoConnectionError, HourlyConsumption
from aguasgo.const import LOCAL_TZ
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.aguasgo.cache import cache_store_key
from custom_components.aguasgo.const import (
    CONF_COST_MODE,
    CONF_METER_ANCHOR,
    CONF_PRICE,
    COST_MODE_FIXED,
    DOMAIN,
    ISSUE_NO_READINGS,
)
from custom_components.aguasgo.coordinator import issue_id as get_issue_id
from custom_components.aguasgo.cost import cost_statistic_id
from custom_components.aguasgo.schedule import PublicationSchedule
from custom_components.aguasgo.statistics import (
    StoredHour,
    async_get_hourly_values,
    async_import,
    async_wait_imported,
    merge_statistics,
    statistic_id,
)
from custom_components.aguasgo.web import history_store_key

from .conftest import (
    ENTRY_DATA,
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
    from homeassistant.core import HomeAssistant

# 08:53 local time: the hour of 08:00, the only one with consumption, has not ended.
NOW = datetime(2026, 12, 19, 7, 53, tzinfo=UTC)
PARTIAL = NOW.replace(minute=0)
DAY = timedelta(days=1)
STAT_ID = statistic_id(SITE, REFERENCE)
COST_ID = cost_statistic_id(SITE, REFERENCE)
METER = "sensor.emivasa_valencia_12345678_001_meter_reading"
FIXED = {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1000.0}
EMPTY = HourlyConsumption(readings=(), alarms=())


@pytest.fixture(autouse=True)
def frozen_time(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Freeze time when the batch of the day has just been published."""
    freezer.move_to(NOW)
    return freezer


def _batch(published: datetime, liters: float = 0.5) -> Callable[[date, date], HourlyConsumption]:
    """Serve the history with the newest hour still incomplete."""
    serve = serve_history(published)

    def batch(start: date, end: date) -> HourlyConsumption:
        readings = tuple(
            replace(r, consumption_liters=liters) if r.start == published.replace(minute=0) else r
            for r in serve(start, end).readings
        )
        return HourlyConsumption(readings=readings, alarms=())

    return batch


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await refresh_if_needed(hass, entry)
    await _settle(hass)


async def _advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, to: datetime | timedelta
) -> None:
    if isinstance(to, timedelta):
        freezer.tick(to)
    else:
        freezer.move_to(to)
    async_fire_time_changed(hass)
    await _settle(hass)


async def _values(hass: HomeAssistant, stat_id: str = STAT_ID) -> dict[datetime, float]:
    return dict(await async_get_hourly_values(hass, stat_id))


def _days(until: datetime = NOW) -> int:
    """Return the days with consumption published, without the newest one."""
    return (until.astimezone(LOCAL_TZ).date() - HISTORY_START).days


def test_merge_statistics() -> None:
    """Only the rows from the first difference on are written."""
    readings = hourly(date(2026, 12, 1), date(2026, 12, 1)).readings
    stored = []
    total = 100.0
    for reading in readings[:10]:
        total += reading.consumption_liters
        stored.append(StoredHour(start=reading.start, value=reading.consumption_liters, sum=total))
    assert merge_statistics(stored, readings[:10], total) == []
    assert merge_statistics([], [], total) == []

    new = merge_statistics(stored, readings[:12], total)
    assert [row["start"] for row in new] == [r.start for r in readings[10:12]]
    assert new[-1]["sum"] == total

    changed = [*readings[:5], replace(readings[5], consumption_liters=7.0), *readings[6:12]]
    rows = merge_statistics(stored, changed, total)
    assert rows[0]["start"] == readings[5].start
    assert len(rows) == 7
    assert rows[-1]["sum"] == total + 7.0

    # Impossible values change nothing, and hours without a reading stay.
    wrong = [replace(readings[8], consumption_liters=-1.0)]
    assert merge_statistics(stored, wrong, total) == []
    assert merge_statistics(stored, [readings[0], readings[9]], total) == []
    # A missing hour is inserted between the stored ones.
    gap = [hour for hour in stored if hour.start != readings[3].start]
    rows = merge_statistics(gap, [replace(readings[3], consumption_liters=2.0)], total)
    assert [row["start"] for row in rows] == [r.start for r in readings[3:10]]
    assert rows[-1]["sum"] == total + 2.0
    # Newer readings follow the last sum.
    rows = merge_statistics([], [replace(readings[11], consumption_liters=3.0)], total)
    assert rows[0]["sum"] == total + 3.0


async def test_the_newest_hour_is_completed(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The batch of the next day corrects consumption, cost and meter index."""
    anchor = PARTIAL - DAY
    hass.config_entries.async_update_entry(
        mock_entry,
        data={
            **mock_entry.data,
            CONF_METER_ANCHOR: {"start": anchor.isoformat(), "reading_m3": 400.0},
        },
        options=FIXED,
    )
    mock_client.get_hourly_consumption.side_effect = _batch(NOW)
    await _setup(hass, mock_entry)
    assert (await _values(hass))[PARTIAL] == 0.5
    assert sum((await _values(hass, COST_ID)).values()) == pytest.approx(2.0 * _days() + 0.5)
    meter = hass.states.get(METER)
    assert meter is not None
    assert float(meter.state) == pytest.approx(400.0005, abs=0.0006)

    for day in (1, 2):
        now = NOW + day * DAY
        mock_client.get_hourly_consumption.side_effect = _batch(now)
        await _advance(hass, frozen_time, now)
        values = await _values(hass)
        assert values[PARTIAL + (day - 1) * DAY] == 2.0
        assert values[PARTIAL + day * DAY] == 0.5
        assert sum(values.values()) == pytest.approx(2.0 * _days(now) + 0.5)
        cost = await _values(hass, COST_ID)
        assert cost.keys() == values.keys()
        assert sum(cost.values()) == pytest.approx(2.0 * _days(now) + 0.5)
    meter = hass.states.get(METER)
    assert meter is not None
    assert float(meter.state) == pytest.approx(400.0045, abs=0.0006)


async def _import_like_older_versions(
    hass: HomeAssistant,
    client: MagicMock,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    wrong: set[datetime],
) -> None:
    """Leave some hours incomplete, without a trace of having been checked."""
    serve = serve_history(NOW)

    def old(start: date, end: date) -> HourlyConsumption:
        return HourlyConsumption(
            readings=tuple(
                replace(r, consumption_liters=0.0) if r.start in wrong else r
                for r in serve(start, end).readings
            )
        )

    client.get_hourly_consumption.side_effect = old
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass_storage.pop(history_store_key(UNIQUE_ID))
    hass_storage.pop(cache_store_key(UNIQUE_ID), None)
    client.get_hourly_consumption.side_effect = serve


@pytest.mark.parametrize("anchor_days", [1, 9])
async def test_old_incomplete_hours_are_repaired_once(
    hass: HomeAssistant,
    mock_client: MagicMock,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
    anchor_days: int,
) -> None:
    """Updating the integration repairs consumption, cost and meter index."""
    frozen_time.move_to(NOW - 12 * DAY)  # when the integration was installed
    mock_entry = MockConfigEntry(
        domain=DOMAIN, title="Emivasa", unique_id=UNIQUE_ID, data=ENTRY_DATA, version=2
    )
    frozen_time.move_to(NOW)
    mock_entry.add_to_hass(hass)
    anchor = PARTIAL - anchor_days * DAY
    hass.config_entries.async_update_entry(
        mock_entry,
        data={
            **mock_entry.data,
            CONF_METER_ANCHOR: {"start": anchor.isoformat(), "reading_m3": 400.0},
        },
        options=FIXED,
    )
    wrong = {PARTIAL - days * DAY for days in (1, 2, 9)}
    await _import_like_older_versions(hass, mock_client, mock_entry, hass_storage, wrong)
    assert sum((await _values(hass)).values()) == pytest.approx(2.0 * (_days() + 1 - 3))

    for _ in range(2):
        mock_client.get_hourly_consumption.reset_mock()
        await _setup(hass, mock_entry)
        values = await _values(hass)
        assert {values[start] for start in wrong} == {2.0}
        assert sum(values.values()) == pytest.approx(2.0 * (_days() + 1))
        assert sum((await _values(hass, COST_ID)).values()) == pytest.approx(2.0 * (_days() + 1))
        # The index was read before the end of that hour: it had 2 L more.
        assert mock_entry.data[CONF_METER_ANCHOR]["reading_m3"] == pytest.approx(400.002)
        meter = hass.states.get(METER)
        assert meter is not None
        assert float(meter.state) == pytest.approx(400.002 + 0.002 * anchor_days)
        assert await hass.config_entries.async_unload(mock_entry.entry_id)
    # The second start only reads the latest days.
    assert mock_client.get_hourly_consumption.await_count <= 1


async def test_nothing_waits_for_the_database_during_startup(
    hass: HomeAssistant,
    mock_client: MagicMock,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """Home Assistant writes nothing until it has started: waiting would delay it."""
    frozen_time.move_to(NOW - 12 * DAY)
    mock_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Emivasa",
        unique_id=UNIQUE_ID,
        data=ENTRY_DATA,
        options=FIXED,
        version=2,
    )
    frozen_time.move_to(NOW)
    mock_entry.add_to_hass(hass)
    wrong = {PARTIAL - days * DAY for days in (0, 1, 9)}
    await _import_like_older_versions(hass, mock_client, mock_entry, hass_storage, wrong)
    before = await _values(hass)

    held: list[tuple[Any, ...]] = []

    def hold(*args: Any) -> None:
        if hass.state is CoreState.running:
            async_import(*args)
        else:
            held.append(args)

    hass.set_state(CoreState.starting)
    with (
        patch("custom_components.aguasgo.coordinator.async_import", side_effect=hold),
        patch(
            "custom_components.aguasgo.coordinator.async_wait_imported",
            side_effect=async_wait_imported,
        ) as wait,
    ):
        assert await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
        assert mock_entry.state is ConfigEntryState.LOADED
        wait.assert_not_called()
        assert held
        assert await _values(hass) == before
        # The alerts already use the corrected hours.
        usage = mock_entry.runtime_data.usage
        assert usage is not None
        assert usage.comparisons["day"].consumption == 2.0

        hass.set_state(CoreState.running)
        for args in held:
            async_import(*args)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await _settle(hass)
    values = await _values(hass)
    assert {values[start] for start in wrong} == {2.0}
    cost = await _values(hass, COST_ID)
    assert cost.keys() == values.keys()
    assert sum(cost.values()) == pytest.approx(sum(values.values()))


async def test_cost_left_behind_is_recalculated(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """Consumption imported without its cost does not leave a hole."""
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW - 3 * DAY)
    hass.config_entries.async_update_entry(mock_entry, options=FIXED)
    await _setup(hass, mock_entry)
    hass.config_entries.async_update_entry(mock_entry, options={})
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW - DAY)
    await _advance(hass, frozen_time, timedelta(hours=2))
    hass.config_entries.async_update_entry(mock_entry, options=FIXED)
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW)
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    await _settle(hass)
    values = await _values(hass)
    cost = await _values(hass, COST_ID)
    assert cost.keys() == values.keys()
    assert sum(cost.values()) == pytest.approx(sum(values.values()))


async def test_checks_follow_the_publication_time(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """Once learned, there are two or three checks a day, also after a restart."""
    published = [NOW]

    def serve(start: date, end: date) -> HourlyConsumption:
        return _batch(published[0])(start, end)

    mock_client.get_hourly_consumption.side_effect = serve
    await _setup(hass, mock_entry)
    counts = []
    for day in range(8):
        mock_client.get_contracts.reset_mock()
        if day == 6:
            await hass.config_entries.async_reload(mock_entry.entry_id)
            await _settle(hass)
        for quarter in range(96):
            moment = NOW + day * DAY + (quarter + 1) * timedelta(minutes=15)
            if quarter == 95:
                published[0] = moment
            frozen_time.move_to(moment)
            async_fire_time_changed(hass)
            await hass.async_block_till_done(wait_background_tasks=True)
        counts.append(mock_client.get_contracts.await_count)
    assert counts[0] >= 11
    assert max(counts[5:]) <= 4
    stored = hass_storage[history_store_key(UNIQUE_ID)]["data"][REFERENCE]["schedule"]
    assert PublicationSchedule.from_dict(stored).first_check_minute is not None


async def test_partial_answers_are_not_news(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """An answer with fewer hours, and then the same ones, is not a new batch."""
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW)
    await _setup(hass, mock_entry)
    for until in (NOW - DAY, NOW):
        mock_client.get_hourly_consumption.side_effect = serve_history(until)
        await _advance(hass, frozen_time, timedelta(hours=2))
    stored = hass_storage[history_store_key(UNIQUE_ID)]["data"][REFERENCE]["schedule"]
    assert datetime.fromisoformat(stored["last_new"]) <= NOW + timedelta(minutes=1)


async def test_meter_without_hourly_readings(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The whole history is searched three times at most, and the user is told."""
    mock_client.get_hourly_consumption.side_effect = None
    mock_client.get_hourly_consumption.return_value = EMPTY
    await _setup(hass, mock_entry)
    search = mock_client.get_hourly_consumption.await_count
    assert search > 20
    issues = ir.async_get(hass)
    issue_id = get_issue_id(ISSUE_NO_READINGS, mock_entry)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    mock_client.get_hourly_consumption.reset_mock()
    for _ in range(23):
        await _advance(hass, frozen_time, timedelta(hours=1))
    assert mock_client.get_hourly_consumption.await_count <= 2
    # A restart does not search again either, and keeps the notice.
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    await _settle(hass)
    assert mock_client.get_hourly_consumption.await_count <= 3
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    mock_client.get_hourly_consumption.reset_mock()
    for _ in range(30):
        await _advance(hass, frozen_time, timedelta(hours=24, minutes=1))
    count = mock_client.get_hourly_consumption.await_count
    assert 2 * (search - 1) <= count <= 2 * search + 31

    # The company installs a smart meter.
    now = NOW + 40 * DAY
    mock_client.get_hourly_consumption.side_effect = serve_history(now)
    await _advance(hass, frozen_time, now)
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert sum((await _values(hass)).values()) == pytest.approx(2.0 * (_days(now) + 1))


async def test_the_notice_disappears_with_the_entry(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    mock_client.get_hourly_consumption.side_effect = None
    mock_client.get_hourly_consumption.return_value = EMPTY
    await _setup(hass, mock_entry)
    issue_id = get_issue_id(ISSUE_NO_READINGS, mock_entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    await hass.config_entries.async_remove(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize("absence", [False, True])
async def test_failing_imports_wait_longer_each_time(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
    absence: bool,
) -> None:
    """A long import that always fails is not repeated in every check."""
    start = NOW
    if absence:
        mock_client.get_hourly_consumption.side_effect = serve_history(NOW)
        await _setup(hass, mock_entry)
        assert await hass.config_entries.async_unload(mock_entry.entry_id)
        start = NOW + 20 * DAY
        frozen_time.move_to(start)
    attempts = 0
    good = serve_history(start)

    def failing(first: date, last: date) -> HourlyConsumption:
        nonlocal attempts
        if (last - first).days > 1 or last < start.date() - DAY:
            attempts += 1
            raise AguasGoConnectionError("down")
        return good(first, last)

    mock_client.get_hourly_consumption.side_effect = failing
    await _setup(hass, mock_entry)
    assert attempts == 1
    for _ in range(48):
        await _advance(hass, frozen_time, timedelta(hours=1))
    # After 2, 4, 8, 16 and 24 hours, instead of 48 times.
    assert 4 <= attempts <= 6

    mock_client.get_hourly_consumption.side_effect = good
    for _ in range(26):
        await _advance(hass, frozen_time, timedelta(hours=1))
    assert sum((await _values(hass)).values()) == pytest.approx(2.0 * (_days(start) + 1))
