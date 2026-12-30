"""Tests for the detection of leaks and unusual consumption."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from aguasgo import HourlyConsumption, HourlyReading
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import yaml as yaml_util
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.aguasgo.const import (
    ALERTS,
    CONF_ALERTS,
    CONF_ENABLED,
    CONF_MAX_LITERS,
    CONF_MAX_PERCENT,
    CONF_PERIODS,
)
from custom_components.aguasgo.diagnostics import async_get_config_entry_diagnostics
from custom_components.aguasgo.usage import (
    Comparison,
    alert_settings,
    analyze,
    compare,
    find_run,
    is_high,
    last_midnight,
    needed_days,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry

START = datetime(2026, 12, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)
NOW = datetime(2026, 12, 19, 10, 30, tzinfo=UTC)
PREFIX = "emivasa_valencia_12345678_001"


def _hours(liters: Sequence[float], start: datetime = START) -> list[tuple[datetime, float]]:
    return [(start + index * HOUR, float(value)) for index, value in enumerate(liters)]


VARIED = [31, 30] * 12


def test_run_at_any_time() -> None:
    """A run is found when complete, and reported for a day after it ends."""
    assert find_run(_hours([0, *VARIED[:23]]), 24, 1) is None
    run = find_run(_hours([0, 0, *VARIED]), 24, 1)
    assert run is not None
    assert run.since == START + 2 * HOUR
    assert (run.until - run.since, run.hours, run.min_flow) == (24 * HOUR, 24, 30)
    finished = find_run(_hours([0, 0, *VARIED, *[0] * 23]), 24, 1)
    assert finished == run
    assert find_run(_hours([0, 0, *VARIED, *[0] * 24]), 24, 1) is None


def test_run_is_interrupted() -> None:
    """A quiet hour or a missing one ends the run."""
    assert find_run(_hours([*VARIED[:12], 0, *VARIED[:12]]), 24, 1) is None
    assert find_run(_hours([*VARIED[:12], 4, *VARIED[:12]]), 24, 5) is None
    hours = _hours(VARIED + VARIED[:6])
    del hours[15]
    assert find_run(hours, 24, 1) is None
    assert find_run([], 24, 1) is None


def test_estimated_hours_are_ignored() -> None:
    """Consumption spread evenly by the company is not a leak, nor hides one."""
    assert find_run(_hours([13, 9, *[7] * 25, 8, 15, 6]), 24, 1) is None
    run = find_run(_hours([0, *VARIED[:12], *[7] * 25, *VARIED[:12]]), 24, 1)
    assert run is not None
    assert (run.hours, run.min_flow) == (24, 30)


def test_compare_with_the_median() -> None:
    """The reference is the median of the previous periods that are known."""
    days = [10, 1000, 12, 14, 30]
    hours = dict(_hours([value for value in days for _ in range(24)]))
    end = START + timedelta(days=5)
    result = compare(hours, end, 1, 4)
    assert result == Comparison(end=end, consumption=720, usual=13 * 24)
    assert result.percent == pytest.approx(130.77, abs=0.01)
    # Half of the periods are enough, fewer are not.
    assert compare(hours, end, 1, 8) == result
    unknown = compare(hours, end, 1, 9)
    assert unknown is not None
    assert unknown.usual is None
    assert unknown.percent is None
    # A period with too many missing hours is not used.
    for index in range(3):
        del hours[START + timedelta(days=4) + index * HOUR]
    assert compare(hours, end, 1, 4) is None


def test_limits() -> None:
    """The percentage needs extra litres; the fixed limit needs nothing else."""
    settings: dict[str, Any] = {**ALERTS["day"], "max_percent": 50, "min_extra": 100}
    end = START

    def high(consumption: float, usual: float | None, **changes: Any) -> bool:
        comparison = Comparison(end=end, consumption=consumption, usual=usual)
        return is_high(comparison, {**settings, **changes})

    assert high(300, 200)
    assert not high(290, 200)
    assert not high(90, 10)
    assert high(90, 10, min_extra=None)
    assert not high(5000, None)
    assert not high(5000, 0)
    assert high(5000, None, max_liters=5000)
    assert not high(4999, 100, max_liters=5000, max_percent=None)


def test_an_incomplete_hour_does_not_hide_a_leak() -> None:
    """The newest hour is published before it ends, often as zero."""
    usage = analyze(_hours([0, *[5, 6] * 12, 0]), alert_settings({}))
    assert usage is not None
    leak = usage.runs["leak"]
    assert leak is not None
    assert leak.hours == 24


def test_analyze_uses_the_settings() -> None:
    """Weeks and months end at the last local midnight."""
    assert analyze([], ALERTS) is None
    settings = alert_settings({CONF_ALERTS: {"day": {CONF_PERIODS: 2}}})
    assert settings["day"] == {**ALERTS["day"], CONF_PERIODS: 2}
    assert needed_days(settings) == 392
    # The newest hour is not complete: it is never used.
    usage = analyze(_hours([*[1, 0] * 24 * 10, 0]), settings)
    assert usage is not None
    end = START + timedelta(days=20)
    assert usage.runs == {"leak": None, "high_flow": None}
    assert usage.comparisons["day"] == Comparison(end=end, consumption=12, usual=12)
    week = usage.comparisons["week"]
    assert week is not None
    assert week.end == last_midnight(end) == datetime(2026, 12, 20, 23, tzinfo=UTC)
    assert week.usual is None
    assert usage.comparisons["month"] is None


def _serve(client: MagicMock, extra: dict[datetime, float]) -> None:
    """Serve 60 days of 5 L every second hour, with changes in some hours."""
    first = datetime(2026, 10, 20, tzinfo=UTC)
    until = NOW - timedelta(hours=3)

    def serve(start: date, end: date) -> HourlyConsumption:
        readings = []
        moment = first
        while moment < until:
            if start <= moment.astimezone(UTC).date() <= end:
                liters = extra.get(moment, 5.0 if moment.hour % 2 else 0.0)
                readings.append(
                    HourlyReading(start=moment, consumption_liters=liters, meter_reading_m3=1.0)
                )
            moment += HOUR
        return HourlyConsumption(readings=tuple(readings), alarms=())

    client.get_hourly_consumption.side_effect = serve


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def test_entities(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The alerts work right after the first import and follow the options."""
    freezer.move_to(NOW)
    last = (NOW - timedelta(hours=3)).replace(minute=0)
    leak = {last - index * HOUR: 200.0 + index % 2 for index in range(27)}
    leak[last] = 0.0  # published before it ends
    _serve(mock_client, leak)
    await _setup(hass, mock_entry)

    def state(name: str) -> Any:
        return hass.states.get(name)

    found = state(f"binary_sensor.{PREFIX}_possible_leak")
    assert found.state == "on"
    assert (found.attributes["hours"], found.attributes["min_flow"]) == (26, 200)
    assert found.attributes["since"] == last - 26 * HOUR
    assert state(f"binary_sensor.{PREFIX}_continuous_high_flow").state == "on"
    day = state(f"binary_sensor.{PREFIX}_high_consumption_in_24_hours")
    assert day.state == "on"
    assert (day.attributes["consumption"], day.attributes["usual"]) == (4812, 60)
    percent = state(f"sensor.{PREFIX}_last_24_hours_compared_to_usual")
    assert float(percent.state) == pytest.approx(7920)
    assert state(f"binary_sensor.{PREFIX}_high_consumption_in_7_days").state == "on"
    # There are not enough months to compare with.
    assert state(f"binary_sensor.{PREFIX}_high_consumption_in_30_days").state == "off"
    assert state(f"sensor.{PREFIX}_last_30_days_compared_to_usual").state == "unknown"
    diagnostics = await async_get_config_entry_diagnostics(hass, mock_entry)
    assert diagnostics["usage"]["runs"]["leak"]["hours"] == 26

    hass.config_entries.async_update_entry(
        mock_entry,
        options={
            CONF_ALERTS: {
                "leak": {CONF_ENABLED: False},
                "day": {CONF_MAX_PERCENT: None, CONF_MAX_LITERS: 6000},
            }
        },
    )
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(f"binary_sensor.{PREFIX}_possible_leak") is None
    assert er.async_get(hass).async_get(f"binary_sensor.{PREFIX}_possible_leak") is None
    assert state(f"binary_sensor.{PREFIX}_high_consumption_in_24_hours").state == "off"


async def test_without_history(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Nothing is claimed before there is data."""
    mock_client.get_hourly_consumption.side_effect = None
    mock_client.get_hourly_consumption.return_value = HourlyConsumption(readings=(), alarms=())
    await _setup(hass, mock_entry)
    for name in ("possible_leak", "high_consumption_in_24_hours"):
        state = hass.states.get(f"binary_sensor.{PREFIX}_{name}")
        assert state is not None
        assert state.state == "unknown"


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        (
            {"since": START, "until": START + 26 * HOUR, "hours": 26, "min_flow": 30.0},
            (
                "El agua no ha dejado de correr durante 26 horas, desde el 01/12 a las 01:00, con "
                "30 L/h como mínimo."
            ),
        ),
        ({"consumption": 900, "usual": 210}, "Se han gastado 900 L; lo habitual son 210 L."),
        ({"consumption": 900, "usual": None}, "Se han gastado 900 L."),
        ({"message": "Aviso"}, "Aviso"),
        ({}, "Revisa el consumo de agua."),
    ],
)
async def test_blueprint(hass: HomeAssistant, attributes: dict[str, Any], expected: str) -> None:
    """The blueprint prepares the text of every kind of alert."""
    await hass.config.async_set_time_zone("Europe/Madrid")
    path = Path(__file__).parent.parent / "blueprints/automation/aguasgo/avisos_agua.yaml"
    data = await hass.async_add_executor_job(yaml_util.load_yaml, path)
    calls: list[dict[str, Any]] = []
    hass.services.async_register("test", "notify", lambda call: calls.append(dict(call.data)))
    with patch(
        "homeassistant.components.blueprint.models.DomainBlueprints._load_blueprint",
        side_effect=lambda _: _blueprint(data, path),
    ):
        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": {
                    "use_blueprint": {
                        "path": "aguasgo/avisos_agua.yaml",
                        "input": {
                            "sensors": ["binary_sensor.water"],
                            "actions": [
                                {
                                    "action": "test.notify",
                                    "data": {"title": "{{ title }}", "message": "{{ message }}"},
                                }
                            ],
                        },
                    }
                }
            },
        )
    for value in ("unavailable", "on", "off", "on"):
        hass.states.async_set("binary_sensor.water", value, {**attributes, "friendly_name": "Fuga"})
        await hass.async_block_till_done()
    assert [
        {"title": call["title"], "message": " ".join(call["message"].split())} for call in calls
    ] == [{"title": "Agua: Fuga", "message": expected}]


def _blueprint(data: Any, path: Path) -> Any:
    from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA  # noqa: PLC0415
    from homeassistant.components.blueprint.models import Blueprint  # noqa: PLC0415

    return Blueprint(
        data, expected_domain="automation", path=str(path), schema=AUTOMATION_BLUEPRINT_SCHEMA
    )
