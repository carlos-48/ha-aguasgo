"""Tests for the AguasGo config flow."""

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
)
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aguasgo.const import (
    CONF_CODE,
    CONF_COST_MODE,
    CONF_PRICE,
    CONF_SITE,
    COST_MODE_FIXED,
    COST_MODE_INVOICES,
    DOMAIN,
)
from custom_components.aguasgo.helpers import session_store_key

from .conftest import CHALLENGE, EMAIL, ENTRY_DATA, PASSWORD, SESSION, SITE, UNIQUE_ID

if TYPE_CHECKING:
    from collections.abc import Generator

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry

USER_INPUT = {CONF_SITE: SITE, CONF_EMAIL: f" {EMAIL} ", CONF_PASSWORD: PASSWORD}


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[MagicMock]:
    """Do not set up the integration after the flow."""
    with patch("custom_components.aguasgo.async_setup_entry", return_value=True) as mock:
        yield mock


def _fields(result: ConfigFlowResult) -> list[Any]:
    schema = result["data_schema"]
    assert schema is not None
    return list(schema.schema)


async def _start(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow(
    hass: HomeAssistant, mock_client: MagicMock, hass_storage: dict[str, Any]
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "code"
    mock_client.login.assert_awaited_once_with(EMAIL, PASSWORD)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CODE: "123456"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Emivasa (València) (user@example.com)"
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == UNIQUE_ID
    mock_client.verify_otp.assert_awaited_once()
    await hass.async_block_till_done()
    assert hass_storage[session_store_key(UNIQUE_ID)]["data"] == SESSION.to_dict()


async def test_login_without_code(hass: HomeAssistant, mock_client: MagicMock) -> None:
    mock_client.login.return_value = None
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (AguasGoInvalidCredentialsError("x"), "invalid_auth"),
        (AguasGoPasswordResetRequiredError("x"), "password_expired"),
        (AguasGoTermsAcceptanceRequiredError("x"), "terms_required"),
        (AguasGoBlockedError("x"), "blocked"),
        (AguasGoConnectionError("x"), "cannot_connect"),
        (AguasGoServiceUnavailableError("x"), "cannot_connect"),
        (AguasGoApiError("x"), "unknown"),
    ],
)
async def test_user_errors(
    hass: HomeAssistant, mock_client: MagicMock, error: AguasGoError, key: str
) -> None:
    mock_client.login.side_effect = error
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["step_id"] == "code"


@pytest.mark.parametrize(
    ("error", "key"),
    [(AguasGoInvalidOtpError("x"), "invalid_code"), (AguasGoApiError("x"), "unknown")],
)
async def test_code_errors(
    hass: HomeAssistant, mock_client: MagicMock, error: AguasGoError, key: str
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    mock_client.verify_otp.side_effect = error
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CODE: "000000"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_client.verify_otp.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CODE: "123456"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_client.login.assert_not_called()


@pytest.mark.parametrize(
    ("contracts", "reason"),
    [([], "no_contracts"), (AguasGoConnectionError("x"), "cannot_connect")],
)
async def test_finish_aborts(
    hass: HomeAssistant, mock_client: MagicMock, contracts: Any, reason: str
) -> None:
    if isinstance(contracts, Exception):
        mock_client.get_contracts.side_effect = contracts
    else:
        mock_client.get_contracts.return_value = contracts
    mock_client.login.return_value = None
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


async def test_reauth(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    assert _fields(result) == []  # no password asked
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    assert placeholders["email"] == EMAIL
    assert placeholders["site"] == "Emivasa (València)"
    expected = PASSWORD
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "code"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CODE: "123456"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_PASSWORD] == expected
    mock_client.login.assert_awaited_once_with(EMAIL, expected)


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (AguasGoPasswordResetRequiredError("x"), "password_expired"),
        (AguasGoInvalidCredentialsError("x"), "invalid_auth"),
    ],
)
async def test_reauth_asks_password_when_rejected(
    hass: HomeAssistant,
    mock_client: MagicMock,
    mock_entry: MockConfigEntry,
    error: AguasGoError,
    key: str,
) -> None:
    mock_client.login.side_effect = [error, CHALLENGE]
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": key}
    assert _fields(result) == [CONF_PASSWORD]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-pass"}
    )
    assert result["step_id"] == "code"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CODE: "123456"}
    )
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_PASSWORD] == "new-pass"


async def test_reauth_connection_error_keeps_form_without_password(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    mock_client.login.side_effect = AguasGoConnectionError("down")
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "cannot_connect"}
    assert _fields(result) == []


async def test_reconfigure(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await mock_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "other"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CODE: "123456"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_entry.data[CONF_PASSWORD] == "other"
    assert mock_client.login.await_args is not None


async def test_options_flow(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_FIXED}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PRICE: "price_required"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1.2181}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options == {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1.2181}

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_INVOICES}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options == {CONF_COST_MODE: COST_MODE_INVOICES}
