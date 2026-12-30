"""Fixtures for the AguasGo tests."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from aguasgo import (
    AguasGoAppClient,
    AguasGoClient,
    BilledReading,
    Contract,
    CurrentPeriod,
    HourlyConsumption,
    HourlyReading,
    Invoice,
    OtpChallenge,
    SessionState,
    Town,
)
from aguasgo.const import LOCAL_TZ
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from pytest_homeassistant.common import MockConfigEntry

from custom_components.aguasgo.const import (
    CONF_APP_SITE,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_DEVICE_ID,
    CONF_SITE,
    CONF_TOWN,
    DOMAIN,
    REFRESH_SOON,
)
from custom_components.aguasgo.helpers import build_unique_id

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from homeassistant.core import HomeAssistant

EMAIL = "user@example.com"
PASSWORD = "s3cret"
SITE = "emivasa"
REFERENCE = "12345678/001"
UNIQUE_ID = build_unique_id(SITE, EMAIL)
ENTRY_DATA = {
    CONF_SITE: SITE,
    CONF_APP_SITE: "01",
    CONF_TOWN: "VALÈNCIA",
    CONF_EMAIL: EMAIL,
    CONF_PASSWORD: PASSWORD,
    CONF_DEVICE_ID: "0123456789abcdef",
    CONF_CONTRACT: REFERENCE,
    CONF_CONTRACT_KEY: REFERENCE,
}
TOWNS = [
    Town(name="VALÈNCIA", town_code="010", site_code="01"),
    Town(name="ÀGER", town_code="025", site_code="03"),
]

CONTRACT = Contract(
    reference=REFERENCE,
    address="C/ FALSA 123",
    town="VALÈNCIA",
    status="Activo",
    selection_code="CODE",
)


def hourly(start: date, end: date, *, until: datetime | None = None) -> HourlyConsumption:
    """Build hourly readings (2 L at 08:00 local, 0 otherwise) between local dates."""
    readings: list[HourlyReading] = []
    moment = datetime.combine(start, datetime.min.time(), LOCAL_TZ).astimezone(UTC)
    stop = datetime.combine(end + timedelta(days=1), datetime.min.time(), LOCAL_TZ).astimezone(UTC)
    if until is not None:
        stop = min(stop, until)
    while moment < stop:
        local = moment.astimezone(LOCAL_TZ)
        liters = 2.0 if local.hour == 8 else 0.0
        # Index at the start of the hour: 400 m³ on HISTORY_START, 2 L per day since.
        meter = 400.0 + 0.002 * ((local.date() - HISTORY_START).days + (local.hour > 8))
        readings.append(
            HourlyReading(start=moment, consumption_liters=liters, meter_reading_m3=meter)
        )
        moment += timedelta(hours=1)
    return HourlyConsumption(readings=tuple(readings), alarms=())


HISTORY_START = date(2026, 9, 1)

BILLED = [
    BilledReading(
        read_on=date(2026, 9, 1),
        period="2026/5",
        consumption_m3=0.2,
        meter_reading_m3=400.0,
        reading_type="Real",
        remarks=None,
    ),
    BilledReading(
        read_on=date(2026, 11, 1),
        period="2026/6",
        consumption_m3=0.122,
        meter_reading_m3=400.122,
        reading_type="Real",
        remarks=None,
    ),
]

INVOICES = [
    Invoice(
        number="F1",
        concept="2026  6º Bimestre",
        billing_period="2026/6",
        issued_on=date(2026, 11, 4),
        amount_eur=61.0,
        status="Pagado",
    )
]


CURRENT_PERIOD = CurrentPeriod(
    start=date(2026, 11, 1),
    end=date(2026, 12, 19),
    consumption_m3=16.0,
    cost_eur=76.74,
    next_reading_on=None,
    next_invoice_on=date(2027, 1, 7),
    estimated=False,
)


def serve_history(published_until: datetime | None) -> Callable[[date, date], HourlyConsumption]:
    """Serve readings from HISTORY_START up to ``published_until`` (like the site)."""

    def serve(start: date, end: date) -> HourlyConsumption:
        if end < HISTORY_START:
            return HourlyConsumption(readings=(), alarms=())
        return hourly(max(start, HISTORY_START), end, until=published_until)

    return serve


@pytest.fixture(autouse=True)
def quiet_sql_logs() -> None:
    """Keep the recorder's SQL echo out of the test output."""
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock: Any, enable_custom_integrations: Any) -> None:
    """Enable custom integrations; the recorder must start before ``hass``."""


@pytest.fixture
def mock_client() -> Generator[MagicMock]:
    """Return a mocked AguasGo app client used by the flow and the integration."""
    client = MagicMock(spec=AguasGoAppClient)
    client.login.return_value = None
    client.verify_contract.return_value = None
    client.get_towns.return_value = TOWNS
    client.get_contracts.return_value = [CONTRACT]
    client.contract_reference = REFERENCE
    client.is_authenticated = True
    client.get_hourly_consumption.side_effect = serve_history(None)
    client.get_billed_readings.return_value = BILLED
    client.get_invoices.return_value = INVOICES
    client.get_current_period.return_value = CURRENT_PERIOD
    with (
        patch("custom_components.aguasgo.config_flow.async_create_client", return_value=client),
        patch("custom_components.aguasgo.async_create_client", return_value=client),
        patch("custom_components.aguasgo.config_flow.AguasGoAppClient", return_value=client),
    ):
        yield client


CHALLENGE = OtpChallenge(email=EMAIL, password=PASSWORD, login_use="u", user_token="t", state="s")
WEB_SESSION = SessionState(
    base_url="https://www.emivasa.es",
    cookies={"ASP.NET_SessionId": "x"},
    authenticated_at=datetime(2026, 12, 19, 10, tzinfo=UTC),
)


@pytest.fixture
def mock_web() -> Generator[MagicMock]:
    """Return a mocked website client used by the flow and the history import."""
    client = MagicMock(spec=AguasGoClient)
    client.login.return_value = CHALLENGE
    client.verify_otp.return_value = None
    client.get_contracts.return_value = [CONTRACT]
    client.export_session.return_value = WEB_SESSION
    client.get_hourly_consumption.side_effect = serve_history(None)
    client.get_billed_readings.return_value = BILLED
    client.get_invoices.return_value = INVOICES
    with (
        patch("custom_components.aguasgo.config_flow.async_create_web_client", return_value=client),
        patch("custom_components.aguasgo.coordinator.async_create_web_client", return_value=client),
    ):
        yield client


@pytest.fixture
def mock_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return a config entry added to Home Assistant."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Emivasa (València) (user@example.com)",
        unique_id=UNIQUE_ID,
        data=ENTRY_DATA,
        version=2,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture(autouse=True)
def no_import_pause() -> Generator[None]:
    """Check the database without pauses: they never end while the clock is frozen."""
    with (
        patch("custom_components.aguasgo.statistics._IMPORT_CHECKS", 5000),
        patch("custom_components.aguasgo.statistics._IMPORT_CHECK_INTERVAL", 0),
    ):
        yield


async def refresh_if_needed(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Do now the refresh that follows a start with cached data, seconds later."""
    await hass.async_block_till_done(wait_background_tasks=True)
    if entry.state is ConfigEntryState.LOADED:
        coordinator = entry.runtime_data
        if coordinator.update_interval == REFRESH_SOON:
            await coordinator.async_refresh()
