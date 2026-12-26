"""Tests for the AguasGo config and options flows."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from aguasgo import (
    AguasGoApiError,
    AguasGoBlockedError,
    AguasGoConnectionError,
    AguasGoError,
    AguasGoInvalidCredentialsError,
    AguasGoInvalidOtpError,
    AguasGoPasswordResetRequiredError,
    AguasGoServiceUnavailableError,
    AguasGoTermsAcceptanceRequiredError,
    AguasGoVerificationRequiredError,
    Contract,
    get_site,
)
from aguasgo.app_client import BUSINESS_CODES
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aguasgo.const import (
    ALERTS,
    APP_SITE_COMPANY,
    CONF_ALERTS,
    CONF_APP_SITE,
    CONF_CODE,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_COST_MODE,
    CONF_DEVICE_ID,
    CONF_ENABLED,
    CONF_HOURS,
    CONF_MAX_LITERS,
    CONF_MAX_PERCENT,
    CONF_METER_ANCHOR,
    CONF_MIN_EXTRA,
    CONF_MIN_FLOW,
    CONF_PERIODS,
    CONF_PRICE,
    CONF_SITE,
    CONF_SKIP_WEB,
    CONF_TOWN,
    CONF_WEB_ACTION,
    COST_MODE_FIXED,
    COST_MODE_INVOICES,
    DOMAIN,
)
from custom_components.aguasgo.usage import alert_settings
from custom_components.aguasgo.web import WebStore

from .conftest import CHALLENGE, CONTRACT, EMAIL, PASSWORD, REFERENCE, SITE, UNIQUE_ID, WEB_SESSION

if TYPE_CHECKING:
    from collections.abc import Generator

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry

USER_INPUT = {CONF_TOWN: "01|010", CONF_EMAIL: f" {EMAIL} ", CONF_PASSWORD: PASSWORD}


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[MagicMock]:
    """Do not set up the integration after the flow."""
    with patch("custom_components.aguasgo.async_setup_entry", return_value=True) as mock:
        yield mock


SYNTHETIC = Contract(
    reference="S0123ABCDEF",
    address=CONTRACT.address,
    town="Y",
    status="Activo",
    selection_code="",
)


@pytest.fixture(autouse=True)
def app_contract(mock_client: MagicMock) -> None:
    """The app does not reveal the contract reference."""
    mock_client.get_contracts.return_value = [SYNTHETIC]


async def _configure(
    hass: HomeAssistant, result: ConfigFlowResult, data: dict[str, Any]
) -> ConfigFlowResult:
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def _start(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow(hass: HomeAssistant, mock_client: MagicMock, mock_web: MagicMock) -> None:
    result = await _configure(hass, await _start(hass), USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "code"
    mock_client.login.assert_awaited_once_with(EMAIL, PASSWORD)
    mock_web.login.assert_awaited_once_with(EMAIL, PASSWORD)

    result = await _configure(hass, result, {})
    assert result["errors"] == {CONF_CODE: "code_required"}
    mock_web.verify_otp.side_effect = AguasGoInvalidOtpError("x")
    result = await _configure(hass, result, {CONF_CODE: "000000"})
    assert result["errors"] == {CONF_CODE: "invalid_code"}
    mock_web.verify_otp.side_effect = None
    result = await _configure(hass, result, {CONF_CODE: " 123456 "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    mock_web.verify_otp.assert_awaited_with(CHALLENGE, "123456")
    assert mock_web.login.await_count == 1

    assert result["title"] == "VALÈNCIA (user@example.com)"
    assert result["result"].unique_id == UNIQUE_ID
    data = result["data"]
    assert data[CONF_SITE] == SITE
    assert data[CONF_APP_SITE] == "01"
    assert data[CONF_EMAIL] == EMAIL
    assert data[CONF_CONTRACT] == REFERENCE
    assert data[CONF_CONTRACT_KEY] == REFERENCE
    assert data[CONF_METER_ANCHOR]["reading_m3"] > 400
    assert len(data[CONF_DEVICE_ID]) == 16
    store = WebStore(hass, UNIQUE_ID)
    assert await store.async_load_session() == WEB_SESSION
    assert len((await store.async_load_archive()).invoices) == 1


async def test_flow_without_code(
    hass: HomeAssistant, mock_client: MagicMock, mock_web: MagicMock
) -> None:
    result = await _configure(hass, await _start(hass), {**USER_INPUT, CONF_TOWN: "03|025"})
    result = await _configure(hass, result, {CONF_SKIP_WEB: True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert CONF_CONTRACT not in data
    assert CONF_METER_ANCHOR not in data
    assert data[CONF_CONTRACT_KEY] == "S0123ABCDEF"
    assert data[CONF_SITE] == "aigues_catalunya"
    mock_web.verify_otp.assert_not_called()


def test_every_town_has_a_website() -> None:
    """Accounts belong to one company: never fall back to another website."""
    assert set(APP_SITE_COMPANY) == set(BUSINESS_CODES)
    for company in APP_SITE_COMPANY.values():
        assert get_site(company).id == company


async def test_website_login_without_code(
    hass: HomeAssistant, mock_client: MagicMock, mock_web: MagicMock
) -> None:
    mock_web.login.return_value = None
    mock_web.get_hourly_consumption.side_effect = None
    mock_web.get_hourly_consumption.return_value = MagicMock(readings=())
    result = await _configure(hass, await _start(hass), USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_CONTRACT] == REFERENCE
    assert CONF_METER_ANCHOR not in result["data"]


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (AguasGoInvalidCredentialsError("x"), "web_invalid_auth"),
        (AguasGoPasswordResetRequiredError("x"), "web_password_expired"),
        (AguasGoTermsAcceptanceRequiredError("x"), "web_terms_required"),
        (AguasGoBlockedError("x"), "blocked"),
        (AguasGoConnectionError("x"), "cannot_connect"),
        (AguasGoApiError("x"), "unknown"),
    ],
)
async def test_website_problem_does_not_block_setup(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    error: AguasGoError,
    key: str,
) -> None:
    mock_web.login.side_effect = error
    result = await _configure(hass, await _start(hass), USER_INPUT)
    assert result["step_id"] == "web_problem"
    assert result["errors"] == {"base": key}
    result = await _configure(hass, result, {CONF_WEB_ACTION: "retry"})
    assert result["step_id"] == "web_problem"
    assert mock_web.login.await_count == 2
    result = await _configure(hass, result, {CONF_WEB_ACTION: "skip"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_website_problem_after_code(
    hass: HomeAssistant, mock_client: MagicMock, mock_web: MagicMock
) -> None:
    result = await _configure(hass, await _start(hass), USER_INPUT)
    mock_web.verify_otp.side_effect = AguasGoConnectionError("x")
    result = await _configure(hass, result, {CONF_CODE: "123456"})
    assert result["errors"] == {"base": "cannot_connect"}

    mock_web.verify_otp.side_effect = None
    mock_web.get_contracts.return_value = []
    result = await _configure(hass, result, {CONF_WEB_ACTION: "retry"})
    assert result["step_id"] == "code"
    result = await _configure(hass, result, {CONF_CODE: "123456"})
    assert result["errors"] == {"base": "web_contract_unclear"}


async def test_towns_unavailable(hass: HomeAssistant, mock_client: MagicMock) -> None:
    mock_client.get_towns.side_effect = AguasGoConnectionError("down")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (AguasGoInvalidCredentialsError("x"), "invalid_auth"),
        (AguasGoVerificationRequiredError("x"), "verification_required"),
        (AguasGoBlockedError("x"), "blocked"),
        (AguasGoConnectionError("x"), "cannot_connect"),
        (AguasGoServiceUnavailableError("x"), "cannot_connect"),
        (AguasGoApiError("x"), "unknown"),
    ],
)
async def test_app_login_errors(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_web: MagicMock,
    error: AguasGoError,
    key: str,
) -> None:
    mock_client.login.side_effect = error
    result = await _configure(hass, await _start(hass), USER_INPUT)
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": key}
    # No code is e-mailed until the main login works.
    mock_web.login.assert_not_called()

    mock_client.login.side_effect = None
    result = await _configure(hass, result, USER_INPUT)
    assert result["step_id"] == "code"


async def test_no_contracts(
    hass: HomeAssistant, mock_client: MagicMock, mock_web: MagicMock
) -> None:
    mock_client.get_contracts.return_value = []
    result = await _configure(hass, await _start(hass), USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_contracts"


async def test_already_configured(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await _configure(hass, await _start(hass), USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_logs_in_to_both(
    hass: HomeAssistant, mock_client: MagicMock, mock_web: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    mock_client.login.side_effect = AguasGoInvalidCredentialsError("x")
    result = await _configure(hass, result, {})
    assert result["errors"] == {"base": "invalid_auth"}
    mock_client.login.side_effect = None
    result = await _configure(hass, result, {CONF_PASSWORD: "new"})
    assert result["step_id"] == "code"
    mock_web.login.assert_awaited_once_with(EMAIL, "new")
    result = await _configure(hass, result, {CONF_CODE: "123456"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_PASSWORD] == "new"
    assert CONF_METER_ANCHOR in mock_entry.data
    assert await WebStore(hass, UNIQUE_ID).async_load_session() == WEB_SESSION


async def test_reconfigure_adds_the_website_data(
    hass: HomeAssistant, mock_client: MagicMock, mock_web: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """An entry created without the code keeps its key when synchronized later."""
    data = {k: v for k, v in mock_entry.data.items() if k != CONF_CONTRACT}
    data[CONF_CONTRACT_KEY] = "S0123ABCDEF"
    hass.config_entries.async_update_entry(mock_entry, data=data)
    result = await mock_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await _configure(hass, result, {})
    mock_client.login.assert_awaited_with(EMAIL, PASSWORD)
    result = await _configure(hass, result, {CONF_CODE: "123456"})
    assert result["reason"] == "reconfigure_successful"
    assert mock_entry.data[CONF_CONTRACT] == REFERENCE
    assert mock_entry.data[CONF_CONTRACT_KEY] == "S0123ABCDEF"
    assert CONF_METER_ANCHOR in mock_entry.data


async def _options(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> ConfigFlowResult:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["cost", *ALERTS]
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def test_options_cost(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """The cost is configured without touching the alerts."""
    alerts = {"leak": {CONF_ENABLED: False}}
    hass.config_entries.async_update_entry(mock_entry, options={CONF_ALERTS: alerts})
    result = await _options(hass, mock_entry, "cost")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_FIXED}
    )
    assert result["errors"] == {CONF_PRICE: "price_required"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1.2181}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options == {
        CONF_COST_MODE: COST_MODE_FIXED,
        CONF_PRICE: 1.2181,
        CONF_ALERTS: alerts,
    }
    result = await _options(hass, mock_entry, "cost")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_INVOICES}
    )
    assert mock_entry.options == {CONF_COST_MODE: COST_MODE_INVOICES, CONF_ALERTS: alerts}


@pytest.mark.parametrize("alert", ["leak", "high_flow"])
async def test_options_run_alerts(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry, alert: str
) -> None:
    """Hours and flow can be changed; the cost is kept."""
    hass.config_entries.async_update_entry(mock_entry, options={CONF_COST_MODE: COST_MODE_INVOICES})
    result = await _options(hass, mock_entry, alert)
    assert result["step_id"] == alert
    chosen = {CONF_ENABLED: True, CONF_HOURS: 36, CONF_MIN_FLOW: 5}
    await hass.config_entries.options.async_configure(result["flow_id"], chosen)
    assert mock_entry.options == {CONF_COST_MODE: COST_MODE_INVOICES, CONF_ALERTS: {alert: chosen}}


@pytest.mark.parametrize("alert", ["day", "week", "month"])
async def test_options_period_alerts(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry, alert: str
) -> None:
    """An enabled alert needs a limit; an empty field is not the default one."""
    result = await _options(hass, mock_entry, alert)
    assert result["step_id"] == alert
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ENABLED: True, CONF_PERIODS: 4}
    )
    assert result["errors"] == {"base": "limit_required"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ENABLED: True, CONF_MAX_LITERS: 900, CONF_PERIODS: 4}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    settings = alert_settings(mock_entry.options)
    assert settings[alert] == {
        CONF_ENABLED: True,
        CONF_MAX_PERCENT: None,
        CONF_MIN_EXTRA: None,
        CONF_MAX_LITERS: 900,
        CONF_PERIODS: 4,
    }
    assert settings["leak"] == ALERTS["leak"]
