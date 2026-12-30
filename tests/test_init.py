"""Tests for setup, the coordinator, entities, statistics and diagnostics."""

from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aguasgo import (
    AguasGoConnectionError,
    AguasGoInvalidCredentialsError,
    AguasGoRequestError,
    AguasGoSessionExpiredError,
    BilledReading,
    Contract,
    HourlyConsumption,
    Invoice,
)
from aguasgo.const import LOCAL_TZ
from homeassistant.components.recorder.statistics import get_last_statistics, get_metadata
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.aguasgo.const import (
    BACKFILL_STOP_EMPTY_WINDOWS,
    CONF_APP_SITE,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_COST_MODE,
    CONF_DEVICE_ID,
    CONF_METER_ANCHOR,
    CONF_PRICE,
    CONF_SITE,
    COST_MODE_FIXED,
    COST_MODE_INVOICES,
    DOMAIN,
    FILL_INTERVAL,
    FILL_MAX_ATTEMPTS,
)
from custom_components.aguasgo.cost import cost_statistic_id
from custom_components.aguasgo.diagnostics import async_get_config_entry_diagnostics
from custom_components.aguasgo.statistics import (
    Walk,
    async_correct_website_days,
    async_fill_missing_hours,
    async_wait_imported,
    async_walk_history,
    clock_back_days,
    missing_days,
    statistic_id,
    statistic_name,
)
from custom_components.aguasgo.web import (
    archive_store_key,
    history_store_key,
    session_store_key,
)

from .conftest import (
    BILLED,
    CONTRACT,
    EMAIL,
    HISTORY_START,
    INVOICES,
    PASSWORD,
    REFERENCE,
    SITE,
    UNIQUE_ID,
    WEB_SESSION,
    hourly,
    refresh_if_needed,
    serve_history,
)

if TYPE_CHECKING:
    from collections.abc import Callable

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
    await refresh_if_needed(hass, entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


def _anchor(entry: MockConfigEntry, hass: HomeAssistant, start: datetime) -> None:
    """Store the meter index the website would give for one hour."""
    local = start.astimezone(LOCAL_TZ)
    index = hourly(local.date(), local.date()).readings[local.hour]
    assert index.start == start
    assert index.meter_reading_m3 is not None
    reading = index.meter_reading_m3 + index.consumption_liters / 1000
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_METER_ANCHOR: {"start": start.isoformat(), "reading_m3": reading},
        },
    )


def _web_session(hass_storage: dict[str, Any]) -> str:
    """Leave a website session for the integration, as the config flow does."""
    key = session_store_key(UNIQUE_ID)
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": WEB_SESSION.to_dict(),
    }
    return key


async def test_setup_entities_and_history(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    published = NOW - timedelta(hours=3)
    _history(mock_client, published)
    _anchor(mock_entry, hass, datetime(2026, 12, 16, 20, tzinfo=UTC))
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED

    meter = hass.states.get("sensor.emivasa_valencia_12345678_001_meter_reading")
    assert meter is not None
    assert meter.attributes["unit_of_measurement"] == "m³"
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert float(meter.state) == pytest.approx(400 + 2.0 * (days + 1) / 1000)
    last = hass.states.get("sensor.emivasa_valencia_12345678_001_latest_published_reading")
    assert last is not None
    assert datetime.fromisoformat(last.state) == published.replace(minute=0) + timedelta(hours=1)
    alarm = hass.states.get(
        "binary_sensor.emivasa_valencia_12345678_001_company_night_consumption_warning"
    )
    assert alarm is not None
    assert alarm.state == STATE_OFF

    stat = await _last_stat(hass)
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert stat["sum"] == pytest.approx(2.0 * (days + 1))
    assert datetime.fromtimestamp(stat["start"], UTC) == published.replace(minute=0)


async def test_incremental_update(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    before = await _last_stat(hass)

    # One day later the site published a new day of readings.
    _history(mock_client, NOW + timedelta(hours=1))
    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    after = await _last_stat(hass)
    assert after["start"] > before["start"]
    assert after["sum"] == pytest.approx(before["sum"] + 2.0)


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
    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    after = await _last_stat(hass)
    assert after["sum"] == pytest.approx(before["sum"] + 2.0 * 12)


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (AguasGoInvalidCredentialsError("x"), ConfigEntryState.SETUP_ERROR),
        (AguasGoConnectionError("x"), ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_setup_login_errors(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    error: Exception,
    state: ConfigEntryState,
) -> None:
    mock_client.login.side_effect = error
    await _setup(hass, mock_entry)
    assert mock_entry.state is state
    mock_client.get_contracts.assert_not_called()
    if state is ConfigEntryState.SETUP_ERROR:
        flows = hass.config_entries.flow.async_progress()
        assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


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


async def test_login_rejected_later(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, mock_entry)
    mock_client.get_contracts.side_effect = AguasGoInvalidCredentialsError("x")
    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_selected_contract_and_alarm(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    other = Contract(reference="99/001", address="X", town="Y", status="Activo", selection_code="")
    mock_client.get_contracts.return_value = [CONTRACT, other]

    history = serve_history(None)

    def serve(start: date, end: date) -> HourlyConsumption:
        data = history(start, end)
        return HourlyConsumption(readings=data.readings, alarms=("Consumo nocturno",))

    mock_client.get_hourly_consumption.side_effect = serve
    await _setup(hass, mock_entry)
    # Only the contract selected in the account (the first one) is used.
    assert (
        hass.states.get("binary_sensor.emivasa_valencia_99_001_company_night_consumption_warning")
        is None
    )
    alarm = hass.states.get(
        "binary_sensor.emivasa_valencia_12345678_001_company_night_consumption_warning"
    )
    assert alarm is not None
    assert alarm.state == STATE_ON
    assert alarm.attributes["message"] == "Consumo nocturno"


async def test_contract_without_readings(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    mock_client.get_hourly_consumption.side_effect = None
    mock_client.get_hourly_consumption.return_value = HourlyConsumption(readings=())
    await _setup(hass, mock_entry)
    meter = hass.states.get("sensor.emivasa_valencia_12345678_001_meter_reading")
    assert meter is not None
    assert meter.state == "unknown"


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


async def test_contract_removed(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, mock_entry)
    mock_client.get_contracts.return_value = []
    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    meter = hass.states.get("sensor.emivasa_valencia_12345678_001_meter_reading")
    assert meter is not None
    assert meter.state == "unavailable"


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
    assert result["cost_mode"] == "none"
    assert result["website_synchronized"] is False
    assert result["meter_known"] is False
    assert result["invoices"] == []


async def test_backfill_walk(hass: HomeAssistant) -> None:
    client = MagicMock()
    calls: list[tuple[date, date]] = []

    def serve(start: date, end: date) -> HourlyConsumption:
        calls.append((start, end))
        if len(calls) in (1, 3):
            return hourly(start, end)
        return HourlyConsumption(readings=())

    client.get_hourly_consumption = AsyncMock(side_effect=serve)
    start = Walk(before=date(2026, 12, 19))
    windows = [window async for window in async_walk_history(client, start)]
    readings = [reading for window, _ in windows for reading in window]
    assert [walk.finished for _, walk in windows] == [False] * (len(calls) - 1) + [True]
    assert len(calls) == 3 + BACKFILL_STOP_EMPTY_WINDOWS
    assert len(readings) == 2 * 13 * 24
    assert all((e - s).days == 12 for s, e in calls)
    assert all(b[1] == a[0] - timedelta(days=1) for a, b in itertools.pairwise(calls))

    client.get_hourly_consumption.side_effect = AguasGoRequestError(["too old"])
    windows = [window async for window in async_walk_history(client, start)]
    assert windows == [((), Walk(before=start.before, finished=True))]
    assert Walk.from_dict(windows[0][1].to_dict()) == start


async def test_domain_constant() -> None:
    assert DOMAIN == "aguasgo"


async def _stat_name(hass: HomeAssistant) -> str:
    meta = await get_instance(hass).async_add_executor_job(
        partial(get_metadata, hass, statistic_ids={STAT_ID})
    )
    return str(meta[STAT_ID][1]["name"])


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
    frozen_time.tick(timedelta(hours=2))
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


# Cost ------------------------------------------------------------------------------

COST_ID = cost_statistic_id(SITE, REFERENCE)


async def _last_cost(hass: HomeAssistant) -> float | None:
    stats = await get_instance(hass).async_add_executor_job(
        partial(get_last_statistics, hass, 1, COST_ID, convert_units=True, types={"sum"})
    )
    rows = stats.get(COST_ID)
    return float(rows[0]["sum"] or 0.0) if rows else None


async def _setup_with_options(
    hass: HomeAssistant, entry: MockConfigEntry, client: MagicMock, options: dict[str, Any]
) -> float:
    """Set up with cost options; return the litres imported."""
    hass.config_entries.async_update_entry(entry, options=options)
    _history(client, NOW - timedelta(days=1))
    await _setup(hass, entry)
    return float((await _last_stat(hass))["sum"])


async def test_no_cost_by_default(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    assert await _last_cost(hass) is None
    mock_client.get_billed_readings.assert_not_called()


async def test_fixed_price_cost(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    liters = await _setup_with_options(
        hass, mock_entry, mock_client, {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 2.0}
    )
    assert await _last_cost(hass) == pytest.approx(liters / 1000 * 2.0)
    mock_client.get_billed_readings.assert_not_called()


@pytest.mark.parametrize(("price", "per_liter"), [(None, 0.5), (3.0, 0.003)])
async def test_invoice_cost(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
    price: float | None,
    per_liter: float,
) -> None:
    options: dict[str, Any] = {CONF_COST_MODE: COST_MODE_INVOICES}
    if price is not None:
        options[CONF_PRICE] = price
    liters = await _setup_with_options(hass, mock_entry, mock_client, options)
    # 61 EUR invoiced for 1 Sep - 1 Nov (122 L); the rest estimated.
    expected = 61.0 + (liters - 122.0) * per_liter
    assert await _last_cost(hass) == pytest.approx(expected)
    diagnostics = await async_get_config_entry_diagnostics(hass, mock_entry)
    assert diagnostics["invoices"] == [
        {
            "periods": 1,
            "period_days": 61,
            "matched_by_period": 1,
            "matched_by_date": 0,
            "unmatched": 0,
        }
    ]

    # A new day published: only the new hours are added, invoices are not re-read.
    _history(mock_client, NOW + timedelta(hours=1))
    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert await _last_cost(hass) == pytest.approx(expected + 2.0 * per_liter)
    assert mock_client.get_invoices.call_count == 1


async def test_new_invoice_recalculates_cost(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    liters = await _setup_with_options(
        hass, mock_entry, mock_client, {CONF_COST_MODE: COST_MODE_INVOICES}
    )
    assert await _last_cost(hass) == pytest.approx(61.0 + (liters - 122.0) * 0.5)

    # A day later the invoice of 1 Nov - 15 Dec (44 days, 88 L) is available.
    mock_client.get_billed_readings.return_value = [
        *BILLED,
        BilledReading(
            read_on=date(2026, 12, 15),
            period="2026/7",
            consumption_m3=0.088,
            meter_reading_m3=400.21,
            reading_type="Real",
            remarks=None,
        ),
    ]
    mock_client.get_invoices.return_value = [
        *INVOICES,
        Invoice(
            number="F2",
            concept="2026 7º Bimestre",
            billing_period="2026/7",
            issued_on=date(2026, 12, 18),
            amount_eur=10.0,
            status="Pendiente",
        ),
    ]
    frozen_time.tick(timedelta(hours=25))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    total = float((await _last_stat(hass))["sum"])
    expected = 61.0 + 10.0 + (total - 122.0 - 88.0) / 1000 * (10.0 / 0.088)
    assert await _last_cost(hass) == pytest.approx(expected)


async def test_cost_option_change_rebuilds(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    liters = await _setup_with_options(
        hass, mock_entry, mock_client, {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 2.0}
    )
    hass.config_entries.async_update_entry(
        mock_entry, options={CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 4.0}
    )
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert await _last_cost(hass) == pytest.approx(liters / 1000 * 4.0)


async def test_cost_enabled_after_history(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    liters = float((await _last_stat(hass))["sum"])
    assert await _last_cost(hass) is None
    hass.config_entries.async_update_entry(
        mock_entry, options={CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1.0}
    )
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert await _last_cost(hass) == pytest.approx(liters / 1000)


async def test_invoice_errors(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_client.get_invoices.side_effect = AguasGoRequestError(["no disponible"])
    liters = await _setup_with_options(
        hass, mock_entry, mock_client, {CONF_COST_MODE: COST_MODE_INVOICES}
    )
    assert liters > 0
    assert mock_entry.state is ConfigEntryState.LOADED
    assert await _last_cost(hass) is None
    assert "Could not read the invoices" in caplog.text

    # Next day the invoices are available again.
    mock_client.get_invoices.side_effect = None
    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert await _last_cost(hass) is not None

    # Later failures keep the last known invoices.
    mock_client.get_invoices.side_effect = AguasGoConnectionError("down")
    before = await _last_cost(hass)
    frozen_time.tick(timedelta(hours=25))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert await _last_cost(hass) == pytest.approx(before)

    # An expired session still triggers reauthentication.
    mock_client.get_invoices.side_effect = AguasGoSessionExpiredError("expired")
    frozen_time.tick(timedelta(hours=25))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


# Migration and identifiers ----------------------------------------------------------


async def test_migrate_from_website_version(
    hass: HomeAssistant, mock_client: MagicMock, hass_storage: dict[str, Any]
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Emivasa (València) (user@example.com)",
        unique_id=UNIQUE_ID,
        data={CONF_SITE: SITE, "email": EMAIL, "password": PASSWORD},
        version=1,
    )
    entry.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{SITE}_{REFERENCE}")}
    )
    key = session_store_key(UNIQUE_ID)
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": {"cookies": {}}}
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.version == 2
    assert entry.data[CONF_CONTRACT] == REFERENCE
    assert entry.data[CONF_CONTRACT_KEY] == REFERENCE
    assert entry.data[CONF_APP_SITE] == "01"
    assert len(entry.data[CONF_DEVICE_ID]) == 16
    assert key not in hass_storage
    assert hass.states.get("sensor.emivasa_valencia_12345678_001_meter_reading") is not None


async def test_migrate_unknown_company(hass: HomeAssistant, mock_client: MagicMock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=f"aigues_ondara:{EMAIL}",
        data={CONF_SITE: "aigues_ondara", "email": EMAIL, "password": PASSWORD},
        version=1,
    )
    entry.add_to_hass(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


async def test_migrate_newer_version_refused(hass: HomeAssistant, mock_client: MagicMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=UNIQUE_ID, data={}, version=3)
    entry.add_to_hass(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


async def test_contract_key_from_client(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    data = {k: v for k, v in mock_entry.data.items() if k not in (CONF_CONTRACT, CONF_CONTRACT_KEY)}
    hass.config_entries.async_update_entry(mock_entry, data=data)
    synthetic = Contract(
        reference="S0123ABCDEF", address="X", town="Y", status="Activo", selection_code=""
    )
    mock_client.get_contracts.return_value = [synthetic]
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    assert mock_entry.data[CONF_CONTRACT_KEY] == "S0123ABCDEF"
    assert hass.states.get("sensor.emivasa_valencia_s0123abcdef_meter_reading") is not None


async def test_setup_without_contracts(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    data = {k: v for k, v in mock_entry.data.items() if k != CONF_CONTRACT_KEY}
    hass.config_entries.async_update_entry(mock_entry, data=data)
    mock_client.get_contracts.return_value = []
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR


async def test_invoice_mode_keeps_cost_before_known_invoices(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """The app lists about three years of invoices: older hours keep their cost."""
    liters = await _setup_with_options(
        hass, mock_entry, mock_client, {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1.0}
    )
    mock_client.get_billed_readings.return_value = [
        BilledReading(
            read_on=date(2026, 10, 1),
            period="2026/5",
            consumption_m3=0.06,
            meter_reading_m3=None,
            reading_type="",
            remarks=None,
        ),
        BilledReading(
            read_on=date(2026, 11, 1),
            period="2026/6",
            consumption_m3=0.062,
            meter_reading_m3=None,
            reading_type="",
            remarks=None,
        ),
    ]
    mock_client.get_invoices.return_value = [
        Invoice(
            number="",
            concept="2026 6º Bimestre",
            billing_period="2026/6",
            issued_on=date(2026, 11, 4),
            amount_eur=31.0,
            status="Pagado",
        )
    ]
    hass.config_entries.async_update_entry(mock_entry, options={CONF_COST_MODE: COST_MODE_INVOICES})
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    # 1 Sep - 1 Oct (60 L) kept at 1 EUR/m3; 31 EUR for October (62 L); the rest
    # estimated with that invoice's price (0.5 EUR/L).
    expected = 0.06 + 31.0 + (liters - 60.0 - 62.0) * 0.5
    assert await _last_cost(hass) == pytest.approx(expected)


# Website synchronization ------------------------------------------------------------

METER = "sensor.emivasa_valencia_12345678_001_meter_reading"


def _no_reauth(hass: HomeAssistant) -> bool:
    return not hass.config_entries.flow.async_progress()


async def test_history_from_the_website(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The website gives the history; the app adds the hours published later."""
    key = _web_session(hass_storage)
    _anchor(mock_entry, hass, NOW.replace(minute=0) - timedelta(days=1))
    mock_web.get_hourly_consumption.side_effect = serve_history(NOW - timedelta(hours=20))
    _history(mock_client, NOW - timedelta(hours=1))
    await _setup(hass, mock_entry)
    frozen_time.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)

    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days + 1
    stat = await _last_stat(hass)
    assert stat["sum"] == pytest.approx(2.0 * days)
    assert stat["start"] == (NOW - timedelta(hours=1)).replace(minute=0).timestamp()
    meter = hass.states.get(METER)
    assert meter is not None
    assert float(meter.state) == pytest.approx(400 + 0.002 * days)
    # The app was only asked for recent days and the day with 25 hours.
    asked = {call.args for call in mock_client.get_hourly_consumption.call_args_list}
    assert asked == {
        (date(2026, 12, 18), date(2026, 12, 19)),
        (date(2026, 10, 25), date(2026, 10, 25)),
    }
    mock_web.logout.assert_awaited_once()
    assert key not in hass_storage
    assert _no_reauth(hass)


@pytest.mark.parametrize("logout_error", [None, AguasGoConnectionError("down")])
async def test_expired_website_session_never_asks_the_user(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
    logout_error: Exception | None,
) -> None:
    key = _web_session(hass_storage)
    _anchor(mock_entry, hass, NOW.replace(minute=0) - timedelta(days=2))
    mock_web.get_hourly_consumption.side_effect = AguasGoSessionExpiredError("ended")
    mock_web.logout.side_effect = logout_error
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * days)
    assert key not in hass_storage
    assert _no_reauth(hass)

    # From then on only the app is used, also after a restart.
    mock_web.reset_mock()
    for _ in range(2):
        _history(mock_client, NOW + timedelta(hours=1))
        frozen_time.tick(timedelta(hours=2))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_wait_recording_done(hass)
        assert await hass.config_entries.async_reload(mock_entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert mock_web.mock_calls == []
    assert _no_reauth(hass)
    meter = hass.states.get(METER)
    assert meter is not None
    assert float(meter.state) == pytest.approx(400 + 0.002 * (days + 1))


@pytest.mark.parametrize("web", [True, False])
async def test_long_absence_is_recovered(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    web: bool,
) -> None:
    """After months disconnected every missing hour and its cost are imported."""
    hass.config_entries.async_update_entry(mock_entry, options={CONF_COST_MODE: COST_MODE_INVOICES})
    _history(mock_client, datetime(2026, 9, 20, 12, tzinfo=UTC))
    await _setup(hass, mock_entry)
    assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * 20)
    assert await hass.config_entries.async_unload(mock_entry.entry_id)

    _history(mock_client, NOW)
    mock_client.get_hourly_consumption.reset_mock()
    mock_web.get_hourly_consumption.side_effect = serve_history(NOW)
    if web:
        _web_session(hass_storage)
    _anchor(mock_entry, hass, NOW.replace(minute=0) - timedelta(hours=2))
    await _setup(hass, mock_entry)

    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days + 1
    liters = 2.0 * days
    assert (await _last_stat(hass))["sum"] == pytest.approx(liters)
    assert await _last_cost(hass) == pytest.approx(61.0 + (liters - 122.0) * 0.5)
    meter = hass.states.get(METER)
    assert meter is not None
    assert float(meter.state) == pytest.approx(400 + 0.002 * days)
    gap = (date(2026, 9, 20), date(2026, 12, 19))
    source, other = (mock_web, mock_client) if web else (mock_client, mock_web)
    assert gap in {call.args for call in source.get_hourly_consumption.call_args_list}
    assert gap not in {call.args for call in other.get_hourly_consumption.call_args_list}
    assert _no_reauth(hass)


async def test_resync_without_missing_hours(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Reconfiguring an up-to-date entry adds the meter and closes the session."""
    _history(mock_client, NOW - timedelta(days=1))
    await _setup(hass, mock_entry)
    meter = hass.states.get(METER)
    assert meter is not None
    assert meter.state == "unknown"
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    key = _web_session(hass_storage)
    _anchor(mock_entry, hass, NOW.replace(minute=0) - timedelta(days=2))
    await _setup(hass, mock_entry)
    meter = hass.states.get(METER)
    assert meter is not None
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert float(meter.state) == pytest.approx(400 + 0.002 * days)
    mock_web.logout.assert_awaited_once()
    mock_web.get_hourly_consumption.assert_not_called()
    assert key not in hass_storage


async def test_archived_invoices_are_used(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Invoices that only the website lists still set the cost of their hours."""
    key = archive_store_key(UNIQUE_ID)
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {
            "billed": [
                {"read_on": "2026-09-01", "period": "2026/5", "consumption_m3": 0.2},
                {"read_on": "2026-10-01", "period": "2026/6", "consumption_m3": 0.06},
            ],
            "invoices": [
                {
                    "issued_on": "2026-10-04",
                    "concept": "2026 6º Bimestre",
                    "billing_period": "2026/6",
                    "amount_eur": 6.0,
                }
            ],
        },
    }
    mock_client.get_billed_readings.return_value = [
        BilledReading(
            read_on=day,
            period=day.isoformat(),
            consumption_m3=0.06,
            meter_reading_m3=None,
            reading_type="",
            remarks=None,
        )
        for day in (date(2026, 10, 1), date(2026, 11, 1))
    ]
    mock_client.get_invoices.return_value = [
        Invoice(
            number="",
            concept=concept,
            billing_period=None,
            issued_on=issued,
            amount_eur=amount,
            status="",
        )
        for concept, issued, amount in (
            ("2026 6º Bimestre", date(2026, 10, 4), 6.0),
            ("Factura", date(2026, 11, 4), 31.0),
        )
    ]
    liters = await _setup_with_options(
        hass, mock_entry, mock_client, {CONF_COST_MODE: COST_MODE_INVOICES, CONF_PRICE: 1000.0}
    )
    # September (60 L) 6 EUR, October (62 L) 31 EUR, the rest at 1 EUR/L.
    assert await _last_cost(hass) == pytest.approx(6.0 + 31.0 + (liters - 122.0))
    diagnostics = await async_get_config_entry_diagnostics(hass, mock_entry)
    assert diagnostics["invoices"][0]["unmatched"] == 0


def test_clock_back_days() -> None:
    assert clock_back_days([]) == []
    readings = [
        *hourly(date(2024, 10, 27), date(2024, 10, 27)).readings,
        *hourly(date(2026, 10, 24), date(2026, 10, 24)).readings,
    ]
    assert clock_back_days(readings) == [date(2024, 10, 27), date(2025, 10, 26)]


@pytest.mark.parametrize("cost_mode", ["none", COST_MODE_INVOICES])
async def test_negative_hours_are_corrected(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
    cost_mode: str,
) -> None:
    """Hours at -1 L imported by older versions take the app's value."""
    bad = {date(2026, 9, 10), date(2026, 11, 20)}
    good = serve_history(NOW - timedelta(days=1))

    def with_negatives(start: date, end: date) -> HourlyConsumption:
        result = good(start, end)
        return HourlyConsumption(
            readings=tuple(
                replace(r, consumption_liters=-1.0)
                if (local := r.start.astimezone(LOCAL_TZ)).date() in bad and local.hour == 3
                else r
                for r in result.readings
            )
        )

    hass.config_entries.async_update_entry(mock_entry, options={CONF_COST_MODE: cost_mode})
    _anchor(mock_entry, hass, NOW.replace(minute=0) - timedelta(days=2))
    mock_client.get_hourly_consumption.side_effect = with_negatives
    await _setup(hass, mock_entry)
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * days - 2)

    # The app fails first: nothing changes and it is retried in the next refresh.
    def failing(start: date, end: date) -> HourlyConsumption:
        if start in bad:
            raise AguasGoConnectionError("down")
        return good(start, end)

    for source, total in ((failing, 2.0 * days - 2), (good, 2.0 * days), (failing, 2.0 * days)):
        mock_client.get_hourly_consumption.side_effect = source
        frozen_time.tick(timedelta(hours=2))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_wait_recording_done(hass)
        assert (await _last_stat(hass))["sum"] == pytest.approx(total)
        meter = hass.states.get(METER)
        assert meter is not None
        assert float(meter.state) == pytest.approx(400 + 0.002 * days)
    if cost_mode == COST_MODE_INVOICES:
        assert await _last_cost(hass) == pytest.approx(61.0 + (2.0 * days - 122.0) * 0.5)
    assert _no_reauth(hass)


async def test_correct_website_days(mock_client: MagicMock) -> None:
    """Only impossible days are replaced, and never with fewer hours."""
    day, other = date(2026, 9, 10), date(2026, 9, 11)
    readings = list(hourly(day, other).readings)
    readings[3] = replace(readings[3], consumption_liters=-1.0)
    readings[30] = replace(readings[30], consumption_liters=1.0)
    mock_client.get_hourly_consumption.side_effect = serve_history(NOW)
    fixed = await async_correct_website_days(mock_client, readings)
    assert len(fixed) == 48
    assert fixed[3].consumption_liters == 0.0
    assert fixed[30].consumption_liters == 1.0
    mock_client.get_hourly_consumption.assert_awaited_once_with(day, day)
    mock_client.get_hourly_consumption.side_effect = serve_history(readings[5].start)
    assert await async_correct_website_days(mock_client, readings) == readings


@pytest.mark.parametrize("appears", [True, False])
async def test_wait_until_the_import_is_written(hass: HomeAssistant, appears: bool) -> None:
    """Rows still being written are waited for, up to a limit."""
    old, new = (NOW - timedelta(hours=1), 5.0), (NOW, 7.0)
    answers = [None, old, (NOW, 6.0), new if appears else old, old, old]
    with (
        patch("custom_components.aguasgo.statistics._IMPORT_CHECKS", 5),
        patch("custom_components.aguasgo.statistics._IMPORT_CHECK_INTERVAL", 0),
        patch(
            "custom_components.aguasgo.statistics.async_get_last_statistic", side_effect=answers
        ) as get_last,
    ):
        assert await async_wait_imported(hass, "aguasgo:x", new) is appears
    assert get_last.await_count == (4 if appears else 5)


def _without(
    days: set[date], published_until: datetime
) -> Callable[[date, date], HourlyConsumption]:
    """Serve the history without some local days, as each source has its own gaps."""
    serve = serve_history(published_until)

    def partial_history(start: date, end: date) -> HourlyConsumption:
        return HourlyConsumption(
            readings=tuple(
                r
                for r in serve(start, end).readings
                if r.start.astimezone(LOCAL_TZ).date() not in days
            )
        )

    return partial_history


WEB_GAP = {date(2026, 9, 10), date(2026, 9, 11), date(2026, 11, 20)}
APP_GAP = {date(2026, 9, 20), date(2026, 11, 20)}
YESTERDAY = NOW - timedelta(days=1)


async def _refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


def _asked(client: MagicMock) -> set[tuple[date, date]]:
    recent = (date(2026, 12, 18), date(2026, 12, 19))
    return {call.args for call in client.get_hourly_consumption.call_args_list} - {recent}


@pytest.mark.parametrize("app_fails_first", [False, True])
async def test_website_gaps_are_filled_with_the_app(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
    app_fails_first: bool,
) -> None:
    """A new installation combines both sources; a failing app only delays it."""
    _web_session(hass_storage)
    _anchor(mock_entry, hass, NOW.replace(minute=0) - timedelta(days=2))
    mock_web.get_hourly_consumption.side_effect = _without(WEB_GAP, YESTERDAY)
    good = _without(APP_GAP, YESTERDAY)

    def failing(start: date, end: date) -> HourlyConsumption:
        if start in WEB_GAP:
            raise AguasGoConnectionError("down")
        return good(start, end)

    mock_client.get_hourly_consumption.side_effect = failing if app_fails_first else good
    await _setup(hass, mock_entry)
    mock_client.get_hourly_consumption.side_effect = good
    await _refresh(hass, frozen_time)
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    # Only the day that neither of them has is missing.
    assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * (days - 1))
    meter = hass.states.get(METER)
    assert meter is not None
    assert float(meter.state) == pytest.approx(400 + 0.002 * days)
    mock_web.logout.assert_awaited_once()

    # A restart does not ask again before time.
    mock_client.get_hourly_consumption.reset_mock()
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    await _refresh(hass, frozen_time)
    assert _asked(mock_client) == set()
    assert _no_reauth(hass)


@pytest.mark.parametrize("cost_mode", [COST_MODE_INVOICES, "none"])
async def test_existing_history_is_completed_once(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    frozen_time: FrozenDateTimeFactory,
    cost_mode: str,
) -> None:
    """History imported by older versions gets the hours that the app has."""
    hass.config_entries.async_update_entry(mock_entry, options={CONF_COST_MODE: cost_mode})
    mock_client.get_hourly_consumption.side_effect = _without(WEB_GAP, YESTERDAY)
    await _setup(hass, mock_entry)
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * (days - 3))
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    hass_storage.pop(history_store_key(UNIQUE_ID))

    _history(mock_client, YESTERDAY)
    for _ in range(2):
        mock_client.get_hourly_consumption.reset_mock()
        await _setup(hass, mock_entry)
        await _refresh(hass, frozen_time)
        assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * days)
        if cost_mode == COST_MODE_INVOICES:
            assert await _last_cost(hass) == pytest.approx(61.0 + (2.0 * days - 122.0) * 0.5)
        assert await hass.config_entries.async_unload(mock_entry.entry_id)
    assert _asked(mock_client) == set()


@pytest.mark.parametrize("web_works", [True, False])
async def test_later_synchronization_fills_app_gaps(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    web_works: bool,
) -> None:
    """Adding the website later completes a history imported from the app."""
    mock_client.get_hourly_consumption.side_effect = _without(APP_GAP, YESTERDAY)
    await _setup(hass, mock_entry)
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days
    assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * (days - 2))
    assert await hass.config_entries.async_unload(mock_entry.entry_id)

    key = _web_session(hass_storage)
    mock_web.get_hourly_consumption.side_effect = (
        _without(WEB_GAP, YESTERDAY) if web_works else AguasGoSessionExpiredError("ended")
    )
    await _setup(hass, mock_entry)
    assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * (days - (1 if web_works else 2)))
    assert key not in hass_storage
    assert _no_reauth(hass)


async def test_fill_missing_hours(mock_client: MagicMock) -> None:
    """Known hours never change, and impossible values are not added."""
    assert missing_days([]) == []
    full = hourly(date(2026, 10, 23), date(2026, 10, 27)).readings
    assert missing_days(full) == []
    kept = [r for i, r in enumerate(full) if i not in {30, 31, 60}]
    assert missing_days(kept) == [date(2026, 10, 24), date(2026, 10, 25)]
    other = [replace(r, consumption_liters=7.0) for r in full]
    other[31] = replace(other[31], consumption_liters=-1.0)
    mock_client.get_hourly_consumption.side_effect = None
    mock_client.get_hourly_consumption.return_value = HourlyConsumption(readings=tuple(other))
    result = await async_fill_missing_hours(mock_client, kept)
    mock_client.get_hourly_consumption.assert_awaited_once_with(
        date(2026, 10, 24), date(2026, 10, 25)
    )
    assert [r.start for r in result] == [r.start for i, r in enumerate(full) if i != 31]
    assert sum(r.consumption_liters == 7.0 for r in result) == 2


async def test_empty_answers_are_asked_again(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    frozen_time: FrozenDateTimeFactory,
) -> None:
    """The server returns some old days only later; asking for them has an end."""
    first, second = date(2026, 9, 20), date(2026, 11, 20)
    never = date(2026, 10, 10)
    mock_client.get_hourly_consumption.side_effect = _without({first, second, never}, YESTERDAY)
    await _setup(hass, mock_entry)
    days = (NOW.astimezone(LOCAL_TZ).date() - HISTORY_START).days

    async def later(expected_missing: int, still_empty: set[date]) -> set[tuple[date, date]]:
        mock_client.get_hourly_consumption.reset_mock()
        mock_client.get_hourly_consumption.side_effect = _without(still_empty, YESTERDAY)
        frozen_time.tick(FILL_INTERVAL + timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_wait_recording_done(hass)
        assert (await _last_stat(hass))["sum"] == pytest.approx(2.0 * (days - expected_missing))
        old = {call.args for call in mock_client.get_hourly_consumption.call_args_list}
        return {(start, end) for start, end in old if end < date(2026, 12, 1)}

    assert await later(2, {second, never}) == {(d, d) for d in (first, second, never)}
    assert await later(2, {second, never}) == {(d, d) for d in (second, never)}
    assert await later(1, {never}) == {(d, d) for d in (second, never)}
    for _ in range(FILL_MAX_ATTEMPTS):
        assert await later(1, {never}) == {(never, never)}
    assert await later(1, {never}) == set()

    # Neither does a restart.
    mock_client.get_hourly_consumption.reset_mock()
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await refresh_if_needed(hass, mock_entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert all(
        call.args[1] >= date(2026, 12, 1)
        for call in mock_client.get_hourly_consumption.call_args_list
    )
