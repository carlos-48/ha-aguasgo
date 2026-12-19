"""Tests for setup, the coordinator, entities, statistics and diagnostics."""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aguasgo import (
    AguasGoConnectionError,
    AguasGoRequestError,
    AguasGoSessionExpiredError,
    Contract,
    HourlyConsumption,
)
from aguasgo.const import LOCAL_TZ
from homeassistant.components.recorder.statistics import get_last_statistics, get_metadata
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.aguasgo.const import BACKFILL_STOP_EMPTY_WINDOWS, DOMAIN
from custom_components.aguasgo.diagnostics import async_get_config_entry_diagnostics
from custom_components.aguasgo.helpers import session_store_key
from custom_components.aguasgo.statistics import (
    async_backfill_readings,
    statistic_id,
    statistic_name,
)

from .conftest import (
    CONTRACT,
    EMAIL,
    HISTORY_START,
    PASSWORD,
    REFERENCE,
    SITE,
    UNIQUE_ID,
    hourly,
    serve_history,
)

if TYPE_CHECKING:
    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance

NOW = datetime(2026, 12, 19, 10, 30, tzinfo=UTC)
STAT_ID = statistic_id(SITE, REFERENCE)


@pytest.fixture(autouse=True)
def frozen_time(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Freeze time at a known instant."""
    freezer.move_to(NOW)
    return freezer


def _history(client: MagicMock, published_until: datetime) -> None:
    """Serve readings from HISTORY_START up to ``published_until``."""
    client.get_hourly_consumption.side_effect = serve_history(published_until)


async def _last_stat(hass: HomeAssistant) -> dict[str, Any]:
    stats = await get_instance(hass).async_add_executor_job(
        partial(get_last_statistics, hass, 1, STAT_ID, convert_units=True, types={"sum", "state"})
    )
    return dict(stats[STAT_ID][0])


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


@pytest.mark.usefixtures("stored_session")
async def test_setup_entities_and_history(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    published = NOW - timedelta(hours=3)
    _history(mock_client, published)
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED

    meter = hass.states.get("sensor.emivasa_valencia_12345678_001_meter_reading")
    assert meter is not None
    assert meter.attributes["unit_of_measurement"] == "m³"
    assert float(meter.state) > 400
    last = hass.states.get("sensor.emivasa_valencia_12345678_001_latest_published_reading")
    assert last is not None
    assert datetime.fromisoformat(last.state) == published.replace(minute=0) + timedelta(hours=1)
    alarm = hass.states.get(
        "binary_sensor.emivasa_valencia_12345678_001_continuous_night_consumption"
    )
    assert alarm is not None
    assert alarm.state == STATE_OFF

    stat = await _last_stat(hass)
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert stat["sum"] == pytest.approx(2.0 * (days + 1))
    assert datetime.fromtimestamp(stat["start"], UTC) == published.replace(minute=0)


@pytest.mark.usefixtures("stored_session")
async def test_incremental_update(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    before = await _last_stat(hass)

    # Keep-alive only: no data request before the hourly refresh is due.
    calls = mock_client.get_hourly_consumption.call_count
    frozen_time.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert mock_client.get_hourly_consumption.call_count == calls
    assert mock_client.get_contracts.call_count >= 2

    # One day later the site published a new day of readings.
    _history(mock_client, NOW + timedelta(hours=1))
    frozen_time.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    after = await _last_stat(hass)
    assert after["start"] > before["start"]
    assert after["sum"] == pytest.approx(before["sum"] + 2.0)


@pytest.mark.usefixtures("stored_session")
async def test_incremental_update_after_gap(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    _history(mock_client, NOW - timedelta(days=12))
    await _setup(hass, mock_entry)
    before = await _last_stat(hass)

    _history(mock_client, NOW)
    frozen_time.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    after = await _last_stat(hass)
    assert after["sum"] == pytest.approx(before["sum"] + 2.0 * 12)


async def test_setup_without_session(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]
    mock_client.get_contracts.assert_not_called()


@pytest.mark.usefixtures("stored_session")
@pytest.mark.parametrize(
    ("error", "state"),
    [
        (AguasGoSessionExpiredError("x"), ConfigEntryState.SETUP_ERROR),
        (AguasGoConnectionError("x"), ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_setup_errors(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    error: Exception,
    state: ConfigEntryState,
) -> None:
    mock_client.get_contracts.side_effect = error
    mock_client.is_authenticated = False
    await _setup(hass, mock_entry)
    assert mock_entry.state is state


@pytest.mark.usefixtures("stored_session")
async def test_session_expires_later(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, mock_entry)
    mock_client.get_contracts.side_effect = AguasGoSessionExpiredError("x")
    frozen_time.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


@pytest.mark.usefixtures("stored_session")
async def test_multiple_contracts_and_alarm(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    other = Contract(
        reference="99/001", address="X", town="Y", status="Activo", selection_code="C2"
    )
    mock_client.get_contracts.return_value = [CONTRACT, other]

    history = serve_history(None)

    def serve(start: date, end: date) -> HourlyConsumption:
        data = history(start, end)
        return HourlyConsumption(readings=data.readings, alarms=("Consumo nocturno",))

    mock_client.get_hourly_consumption.side_effect = serve
    await _setup(hass, mock_entry)
    assert mock_client.select_contract.await_count >= 2
    alarm = hass.states.get("binary_sensor.emivasa_valencia_99_001_continuous_night_consumption")
    assert alarm is not None
    assert alarm.state == STATE_ON
    assert alarm.attributes["message"] == "Consumo nocturno"


@pytest.mark.usefixtures("stored_session")
async def test_contract_without_readings(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    mock_client.get_hourly_consumption.side_effect = None
    mock_client.get_hourly_consumption.return_value = HourlyConsumption(readings=())
    await _setup(hass, mock_entry)
    meter = hass.states.get("sensor.emivasa_valencia_12345678_001_meter_reading")
    assert meter is not None
    assert meter.state == "unknown"


@pytest.mark.usefixtures("stored_session")
async def test_backfill_failure_is_retried(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    recent = hourly(date(2026, 12, 13), date(2026, 12, 19))
    mock_client.get_hourly_consumption.side_effect = [recent, AguasGoConnectionError("x")]
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    stats = await get_instance(hass).async_add_executor_job(
        partial(get_last_statistics, hass, 1, STAT_ID, convert_units=True, types={"sum"})
    )
    assert stats == {}


@pytest.mark.usefixtures("stored_session")
async def test_contract_removed(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, mock_entry)
    mock_client.get_contracts.return_value = []
    frozen_time.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    meter = hass.states.get("sensor.emivasa_valencia_12345678_001_meter_reading")
    assert meter is not None
    assert meter.state == "unavailable"


@pytest.mark.usefixtures("stored_session")
async def test_unload_and_remove(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    await _setup(hass, mock_entry)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.NOT_LOADED
    await hass.config_entries.async_remove(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert session_store_key(UNIQUE_ID) not in hass_storage


@pytest.mark.usefixtures("stored_session")
async def test_diagnostics(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    await _setup(hass, mock_entry)
    result = await async_get_config_entry_diagnostics(hass, mock_entry)
    text = str(result)
    for secret in (EMAIL, PASSWORD, REFERENCE, CONTRACT.address):
        assert secret not in text
    assert result["contracts"][0]["status"] == "Activo"
    assert result["authenticated"] is True


async def test_backfill_walk(hass: HomeAssistant) -> None:
    client = MagicMock()
    calls: list[tuple[date, date]] = []

    def serve(start: date, end: date) -> HourlyConsumption:
        calls.append((start, end))
        if len(calls) in (1, 3):
            return hourly(start, end)
        return HourlyConsumption(readings=())

    client.get_hourly_consumption = AsyncMock(side_effect=serve)
    readings = await async_backfill_readings(client, date(2026, 12, 19))
    assert len(calls) == 3 + BACKFILL_STOP_EMPTY_WINDOWS
    assert len(readings) == 2 * 13 * 24
    assert all((e - s).days == 12 for s, e in calls)
    assert all(b[1] == a[0] - timedelta(days=1) for a, b in itertools.pairwise(calls))

    client.get_hourly_consumption.side_effect = AguasGoRequestError(["too old"])
    assert await async_backfill_readings(client, date(2026, 12, 19)) == []


async def test_domain_constant() -> None:
    assert DOMAIN == "aguasgo"


async def _stat_name(hass: HomeAssistant) -> str:
    meta = await get_instance(hass).async_add_executor_job(
        partial(get_metadata, hass, statistic_ids={STAT_ID})
    )
    return str(meta[STAT_ID][1]["name"])


@pytest.mark.usefixtures("stored_session")
async def test_statistic_name_follows_language(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    assert await _stat_name(hass) == f"Water consumption {REFERENCE}"

    # No new readings: the metadata (name) is still refreshed.
    hass.config.language = "es"
    frozen_time.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert await _stat_name(hass) == f"Consumo de agua {REFERENCE}"


@pytest.mark.parametrize(
    ("language", "name"),
    [
        ("es", "Consumo de agua 1/2"),
        ("ca", "Consum d'aigua 1/2"),
        ("en-GB", "Water consumption 1/2"),
        ("de", "Water consumption 1/2"),
    ],
)
def test_statistic_name(language: str, name: str) -> None:
    assert statistic_name("1/2", language) == name
