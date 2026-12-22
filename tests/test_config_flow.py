"""Tests for the AguasGo config and options flows."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from aguasgo import (
    AguasGoApiError,
    AguasGoBlockedError,
    AguasGoConnectionError,
    AguasGoContractNotFoundError,
    AguasGoError,
    AguasGoInvalidCredentialsError,
    AguasGoServiceUnavailableError,
    AguasGoVerificationRequiredError,
    Contract,
)
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType

from custom_components.aguasgo.const import (
    CONF_APP_SITE,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_COST_MODE,
    CONF_DEVICE_ID,
    CONF_PRICE,
    CONF_SITE,
    CONF_TOWN,
    COST_MODE_FIXED,
    COST_MODE_INVOICES,
    DOMAIN,
)

from .conftest import CONTRACT, EMAIL, PASSWORD, REFERENCE, SITE, UNIQUE_ID

if TYPE_CHECKING:
    from collections.abc import Generator

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry

USER_INPUT = {CONF_TOWN: "01|010", CONF_EMAIL: f" {EMAIL} ", CONF_PASSWORD: PASSWORD}


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[MagicMock]:
    """Do not set up the integration after the flow."""
    with patch("custom_components.aguasgo.async_setup_entry", return_value=True) as mock:
        yield mock


async def _start(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_full_flow_with_contract(hass: HomeAssistant, mock_client: MagicMock) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_CONTRACT: f" {REFERENCE} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "VALÈNCIA (user@example.com)"
    data = result["data"]
    assert data[CONF_SITE] == SITE
    assert data[CONF_APP_SITE] == "01"
    assert data[CONF_EMAIL] == EMAIL
    assert data[CONF_CONTRACT] == REFERENCE
    assert data[CONF_CONTRACT_KEY] == REFERENCE
    assert len(data[CONF_DEVICE_ID]) == 16
    assert result["result"].unique_id == UNIQUE_ID
    mock_client.login.assert_awaited_once_with(EMAIL, PASSWORD)
    mock_client.verify_contract.assert_awaited_once_with(REFERENCE)


async def test_flow_without_contract(hass: HomeAssistant, mock_client: MagicMock) -> None:
    synthetic = Contract(
        reference="S0123ABCDEF", address="X", town="Y", status="Activo", selection_code=""
    )
    mock_client.get_contracts.return_value = [synthetic]
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_TOWN: "03|025"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_CONTRACT not in result["data"]
    assert result["data"][CONF_CONTRACT_KEY] == "S0123ABCDEF"
    assert result["data"][CONF_SITE] == "global_omnium"
    mock_client.verify_contract.assert_not_called()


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
async def test_login_errors(
    hass: HomeAssistant, mock_client: MagicMock, error: AguasGoError, key: str
) -> None:
    mock_client.login.side_effect = error
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_unknown_contract(hass: HomeAssistant, mock_client: MagicMock) -> None:
    mock_client.verify_contract.side_effect = AguasGoContractNotFoundError("x")
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_CONTRACT: "1/1"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_CONTRACT: "contract_not_found"}


@pytest.mark.parametrize(
    ("contracts", "reason"),
    [(AguasGoConnectionError("x"), "cannot_connect"), ([], "no_contracts")],
)
async def test_contracts_problems(
    hass: HomeAssistant, mock_client: MagicMock, contracts: Any, reason: str
) -> None:
    if isinstance(contracts, Exception):
        mock_client.get_contracts.side_effect = contracts
    else:
        mock_client.get_contracts.return_value = contracts
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


async def test_already_configured(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert CONTRACT.reference == REFERENCE


async def test_reauth(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    mock_client.login.side_effect = AguasGoInvalidCredentialsError("x")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "invalid_auth"}
    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_PASSWORD] == "new"


async def test_reauth_with_stored_password(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["reason"] == "reauth_successful"
    mock_client.login.assert_awaited_with(EMAIL, PASSWORD)


async def test_reconfigure_contract(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    # Remove the reference: the device and statistics key is kept.
    result = await mock_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_CONTRACT: ""})
    assert result["reason"] == "reconfigure_successful"
    assert CONF_CONTRACT not in mock_entry.data
    assert mock_entry.data[CONF_CONTRACT_KEY] == REFERENCE

    # Add it back later, with a wrong one first.
    result = await mock_entry.start_reconfigure_flow(hass)
    mock_client.verify_contract.side_effect = AguasGoContractNotFoundError("x")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONTRACT: "1/1"}
    )
    assert result["errors"] == {CONF_CONTRACT: "contract_not_found"}
    mock_client.verify_contract.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONTRACT: REFERENCE, CONF_PASSWORD: "new"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert mock_entry.data[CONF_CONTRACT] == REFERENCE
    assert mock_entry.data[CONF_PASSWORD] == "new"


async def test_options_flow(
    hass: HomeAssistant, mock_client: MagicMock, mock_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_FIXED}
    )
    assert result["errors"] == {CONF_PRICE: "price_required"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1.2181}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options == {CONF_COST_MODE: COST_MODE_FIXED, CONF_PRICE: 1.2181}

    # Without loaded data the meter cannot be calibrated yet.
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_INVOICES, "meter_reading": 405.0}
    )
    assert result["errors"] == {"meter_reading": "no_consumption_yet"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_COST_MODE: COST_MODE_INVOICES}
    )
    assert mock_entry.options == {CONF_COST_MODE: COST_MODE_INVOICES}
