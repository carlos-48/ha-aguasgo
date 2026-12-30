"""Tests for the unbilled period, the invoices, the last day and the data age."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from aguasgo import AguasGoRequestError, AguasGoSessionExpiredError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.aguasgo.const import DOMAIN, ISSUE_NO_NEW_DATA
from custom_components.aguasgo.coordinator import issue_id as get_issue_id
from custom_components.aguasgo.diagnostics import async_get_config_entry_diagnostics
from custom_components.aguasgo.usage import last_full_day

from .conftest import CURRENT_PERIOD, INVOICES, serve_history

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant, State
    from pytest_homeassistant.common import MockConfigEntry

NOW = datetime(2026, 12, 19, 10, 30, tzinfo=UTC)
HOUR = timedelta(hours=1)
PREFIX = "emivasa_valencia_12345678_001"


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
    await _settle(hass)


def _state(hass: HomeAssistant, name: str, domain: str = "sensor") -> State:
    state = hass.states.get(f"{domain}.{PREFIX}_{name}")
    assert state is not None, name
    return state


async def test_billing_entities(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """Amounts come from the company and are read once per batch of hours."""
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW - 3 * HOUR)
    await _setup(hass, mock_entry)
    consumption = _state(hass, "unbilled_consumption")
    assert float(consumption.state) == 16.0
    assert consumption.attributes["since"] == date(2026, 11, 1)
    assert consumption.attributes["estimated"] is False
    assert float(_state(hass, "estimated_unbilled_amount").state) == 76.74
    assert _state(hass, "next_invoice").state == "2027-01-07"
    invoice = _state(hass, "last_invoice")
    assert float(invoice.state) == 61.0
    assert invoice.attributes["status"] == "Pagado"
    assert invoice.attributes["issued_on"] == date(2026, 11, 4)
    # The website does not tell whether an invoice can be paid.
    assert _state(hass, "invoice_pending_payment", "binary_sensor").state == "unknown"

    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await _settle(hass)
    assert mock_client.get_current_period.await_count == 1

    # The next batch brings a new invoice.
    now = NOW + timedelta(days=1)
    mock_client.get_hourly_consumption.side_effect = serve_history(now)
    mock_client.get_current_period.return_value = None
    mock_client.get_invoices.return_value = [
        replace(INVOICES[0], payable=False),
        replace(INVOICES[0], issued_on=date(2026, 12, 20), amount_eur=78.99, payable=True),
    ]
    frozen_time.move_to(now)
    async_fire_time_changed(hass)
    await _settle(hass)
    assert _state(hass, "unbilled_consumption").state == "unknown"
    assert float(_state(hass, "last_invoice").state) == 78.99
    pending = _state(hass, "invoice_pending_payment", "binary_sensor")
    assert pending.state == "on"
    assert (pending.attributes["count"], pending.attributes["amount"]) == (1, 78.99)
    diagnostics = await async_get_config_entry_diagnostics(hass, mock_entry)
    assert diagnostics["billing"] == {"period": False, "invoices": 2, "statuses": ["Pagado"]}


@pytest.mark.parametrize("error", [AguasGoRequestError(["x"]), AguasGoSessionExpiredError("x")])
async def test_billing_problems_never_stop_the_consumption(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
    error: Exception,
) -> None:
    """Other companies may not offer the summary."""
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW - 3 * HOUR)
    mock_client.get_current_period.side_effect = error
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert not hass.config_entries.flow.async_progress()
    assert _state(hass, "estimated_unbilled_amount").state == "unknown"
    assert float(_state(hass, "last_full_day_consumption").state) == 2.0
    # It is retried, and the last known data stays if it fails again.
    mock_client.get_current_period.side_effect = None
    for step in range(2):
        frozen_time.tick(timedelta(hours=21))
        async_fire_time_changed(hass)
        await _settle(hass)
        assert float(_state(hass, "estimated_unbilled_amount").state) == CURRENT_PERIOD.cost_eur
        if not step:
            mock_client.get_current_period.side_effect = error


@pytest.mark.parametrize(
    ("day", "count"), [(date(2026, 12, 18), 24), (date(2026, 10, 25), 25), (date(2026, 3, 29), 23)]
)
def test_last_full_day(day: date, count: int) -> None:
    """Days with a clock change have another number of hours."""
    offset = timedelta(hours=2 if date(2026, 3, 29) < day <= date(2026, 10, 25) else 1)
    first = datetime(day.year, day.month, day.day, tzinfo=UTC) - offset
    hours = {first + index * HOUR: 5.0 for index in range(-24, count + 8)}
    hours[first + 4 * HOUR] = 1.0
    found = last_full_day(hours, first + (count + 8) * HOUR)
    assert found is not None
    assert found.start == first
    assert found.consumption == 5.0 * (count - 1) + 1.0
    assert (found.minimum, found.quietest) == (1.0, first + 4 * HOUR)
    del hours[first + 7 * HOUR]
    assert last_full_day(hours, first + (count + 8) * HOUR) is None


async def test_last_day_entities(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW - 3 * HOUR)
    await _setup(hass, mock_entry)
    day = _state(hass, "last_full_day_consumption")
    assert float(day.state) == 2.0
    assert day.attributes["date"] == date(2026, 12, 18)
    assert float(_state(hass, "last_day_lowest_hourly_consumption").state) == 0.0


async def test_no_new_data_is_reported(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The user is told when the company stops publishing, until it resumes."""
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW)
    await _setup(hass, mock_entry)
    issues = ir.async_get(hass)
    issue_id = get_issue_id(ISSUE_NO_NEW_DATA, mock_entry)

    async def advance(hours: int) -> Any:
        for _ in range(hours // 6):
            frozen_time.tick(timedelta(hours=6))
            async_fire_time_changed(hass)
            await _settle(hass)
        return issues.async_get_issue(DOMAIN, issue_id)

    assert await advance(90) is None
    issue = await advance(12)
    assert issue is not None
    assert issue.translation_placeholders is not None
    assert issue.translation_placeholders["date"] == "19/12/2026"
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW + timedelta(hours=104))
    assert await advance(6) is None

    mock_client.get_hourly_consumption.side_effect = serve_history(NOW)
    assert await advance(126) is not None
    await hass.config_entries.async_remove(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
