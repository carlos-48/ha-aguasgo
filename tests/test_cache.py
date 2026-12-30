"""Tests for the start with the last data, the button and the connection notices."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from aguasgo import (
    AguasGoConnectionError,
    AguasGoInvalidCredentialsError,
    AguasGoRequestError,
    HourlyReading,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.aguasgo.cache import CachedData, DataCache, cache_store_key
from custom_components.aguasgo.const import (
    CONF_COST_MODE,
    CONF_PRICE,
    COST_MODE_FIXED,
    DOMAIN,
    ISSUE_CONNECTION,
    ISSUE_IMPORT,
)
from custom_components.aguasgo.coordinator import issue_id

from .conftest import CURRENT_PERIOD, INVOICES, UNIQUE_ID, serve_history

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry

NOW = datetime(2026, 12, 19, 10, 30, tzinfo=UTC)
HOUR = timedelta(hours=1)
PREFIX = "emivasa_valencia_12345678_001"
METER = f"sensor.{PREFIX}_latest_published_reading"
BUTTON = f"button.{PREFIX}_synchronize_now"
DOWN = AguasGoConnectionError("down")


@pytest.fixture(autouse=True)
def frozen_time(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Freeze time at a known instant."""
    freezer.move_to(NOW)
    return freezer


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def _advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await _settle(hass)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, client: MagicMock) -> None:
    """Import the history and refresh once more, so that there is cached data."""
    client.get_hourly_consumption.side_effect = serve_history(NOW - 3 * HOUR)
    await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    await entry.runtime_data.async_refresh()
    await _settle(hass)
    assert entry.state is ConfigEntryState.LOADED


def _states(hass: HomeAssistant) -> dict[str, tuple[str, dict[str, Any]]]:
    return {
        state.entity_id: (state.state, dict(state.attributes))
        for state in hass.states.async_all(("sensor", "binary_sensor"))
    }


def _cached(**changes: Any) -> CachedData:
    values: dict[str, Any] = {
        "contract_key": "key",
        "settings": "1",
        "refreshed_at": NOW,
        "reference": "ref",
        "status": "Activo",
        "latest": HourlyReading(start=NOW, consumption_liters=3.0),
        "total_liters": 12.5,
        "alarms": ("x",),
        "period": CURRENT_PERIOD,
        "invoices": tuple(INVOICES),
        "billing_read_at": NOW,
    }
    return CachedData(**{**values, **changes})


def test_cached_data_round_trip() -> None:
    """Everything survives, except the invoice numbers."""
    data = _cached()
    restored = CachedData.from_dict(data.to_dict())
    assert restored.invoices is not None
    assert restored.invoices[0].number == ""
    assert restored.invoices[0].issued_on == date(2026, 11, 4)
    assert (restored.latest, restored.period) == (data.latest, data.period)
    assert restored.refreshed_at == NOW
    empty = _cached(latest=None, period=None, invoices=None, billing_read_at=None, alarms=())
    assert CachedData.from_dict(empty.to_dict()) == empty


async def test_data_of_another_version_is_ignored(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[cache_store_key(UNIQUE_ID)] = {"version": 1, "data": {"contract_key": "x"}}
    assert await DataCache(hass, UNIQUE_ID).async_load() is None


async def test_restart_without_asking_the_company(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The same data is shown at once, and the next check is the planned one."""
    await _setup(hass, mock_entry, mock_client)
    before = _states(hass)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    mock_client.reset_mock()
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await _settle(hass)
    assert _states(hass) == before
    await _advance(hass, frozen_time, timedelta(minutes=30))
    assert not mock_client.method_calls

    # The planned check logs in once.
    await _advance(hass, frozen_time, timedelta(hours=2))
    await _advance(hass, frozen_time, timedelta(hours=2))
    assert mock_client.login.await_count == 1
    assert mock_client.get_contracts.await_count == 2


async def test_restart_while_the_company_is_down(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The last data is shown for two days, and the user is told meanwhile."""
    await _setup(hass, mock_entry, mock_client)
    before = _states(hass)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    mock_client.login.side_effect = DOWN
    frozen_time.tick(timedelta(hours=5))
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await _settle(hass)
    assert mock_entry.state is ConfigEntryState.LOADED
    issues = ir.async_get(hass)
    notice = issue_id(ISSUE_CONNECTION, mock_entry)
    for wait in (timedelta(seconds=6), timedelta(minutes=31), timedelta(minutes=61)):
        assert issues.async_get_issue(DOMAIN, notice) is None
        await _advance(hass, frozen_time, wait)
        assert _states(hass) == before
    assert mock_client.login.await_count == 1 + 3
    issue = issues.async_get_issue(DOMAIN, notice)
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert issue.translation_placeholders["date"] == "19/12/2026 11:30"

    # At most one attempt every four hours from then on.
    for _ in range(24):
        await _advance(hass, frozen_time, timedelta(hours=2))
    assert mock_client.login.await_count <= 4 + 13
    assert {state for state, _ in _states(hass).values()} == {"unavailable"}

    mock_client.login.side_effect = None
    await _advance(hass, frozen_time, timedelta(hours=5))
    assert issues.async_get_issue(DOMAIN, notice) is None
    assert _states(hass)[METER][0] != "unavailable"


@pytest.mark.parametrize("reason", ["options", "version", "statistics", "session"])
async def test_restart_that_needs_a_refresh(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
    reason: str,
) -> None:
    """Changes in the settings or in the stored hours do not wait until tomorrow."""
    await _setup(hass, mock_entry, mock_client)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    mock_client.reset_mock()
    cache = DataCache(hass, UNIQUE_ID)
    cached = await cache.async_load()
    assert cached is not None
    data = cached.to_dict()
    if reason == "options":
        hass.config_entries.async_update_entry(
            mock_entry, options={CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 2.0}
        )
    elif reason == "version":
        data["settings"] = "2020.1.0|none|None"
    elif reason == "statistics":
        data["total_liters"] = 1.0
    await cache.async_save(CachedData.from_dict(data))
    with patch(
        "custom_components.aguasgo.web.WebStore.async_load_session",
        return_value=object() if reason == "session" else None,
    ):
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    assert not mock_client.method_calls
    await _advance(hass, frozen_time, timedelta(seconds=6))
    assert mock_client.login.await_count == 1
    assert mock_client.get_hourly_consumption.await_count >= 1


async def test_cache_of_another_contract_is_not_used(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    await DataCache(hass, UNIQUE_ID).async_save(_cached())
    await _setup(hass, mock_entry, mock_client)
    assert mock_client.login.await_count == 1


async def test_cache_without_statistics_is_not_used(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """The user may have deleted them: everything is imported again."""
    await DataCache(hass, UNIQUE_ID).async_save(_cached(contract_key="12345678/001"))
    await _setup(hass, mock_entry, mock_client)
    assert mock_client.login.await_count == 1
    assert float(_states(hass)[f"sensor.{PREFIX}_last_full_day_consumption"][0]) == 2.0


async def test_rejected_login_after_restart(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The user has to act, so the entities do not pretend that all is well."""
    await _setup(hass, mock_entry, mock_client)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    mock_client.login.side_effect = AguasGoInvalidCredentialsError("no")
    frozen_time.tick(timedelta(hours=5))
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await _advance(hass, frozen_time, timedelta(seconds=6))
    assert [flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()] == [
        "reauth"
    ]
    assert {state for state, _ in _states(hass).values()} == {"unavailable"}
    logins = mock_client.login.await_count
    await _advance(hass, frozen_time, timedelta(days=1))
    assert mock_client.login.await_count == logins


async def test_sync_button(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    await _setup(hass, mock_entry, mock_client)

    async def press() -> None:
        await hass.services.async_call("button", "press", {"entity_id": BUTTON}, blocking=True)
        await _settle(hass)

    mock_client.get_hourly_consumption.side_effect = serve_history(NOW - HOUR)
    await press()
    assert _states(hass)[METER][0] == "2026-12-19T10:00:00+00:00"
    mock_client.get_contracts.side_effect = DOWN
    with pytest.raises(HomeAssistantError, match="down"):
        await press()
    state = hass.states.get(BUTTON)
    assert state is not None
    assert state.state != "unavailable"
    mock_client.get_contracts.side_effect = None
    await press()


async def test_failed_import_is_reported(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The recent hours are read but the rest of the history is not."""
    recent = serve_history(None)
    since = NOW.date() - timedelta(days=10)

    def serve(start: date, end: date) -> Any:
        if start < since:
            raise DOWN
        return recent(start, end)

    mock_client.get_hourly_consumption.side_effect = serve
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await _settle(hass)
    issues = ir.async_get(hass)
    notice = issue_id(ISSUE_IMPORT, mock_entry)
    assert issues.async_get_issue(DOMAIN, notice) is None
    for _ in range(4):
        await _advance(hass, frozen_time, timedelta(hours=2, minutes=1))
    assert issues.async_get_issue(DOMAIN, notice) is not None
    mock_client.get_hourly_consumption.side_effect = recent
    for _ in range(5):
        await _advance(hass, frozen_time, timedelta(hours=2, minutes=1))
    assert issues.async_get_issue(DOMAIN, notice) is None


async def test_request_errors_are_failures_too(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Without data yet, Home Assistant itself retries the setup."""
    mock_client.get_contracts.side_effect = AguasGoRequestError(["x"])
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await _settle(hass)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    assert not ir.async_get(hass).issues
