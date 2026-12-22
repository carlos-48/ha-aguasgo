"""Config flow for the AguasGo integration."""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from aguasgo import (
    AguasGoAppClient,
    AguasGoBlockedError,
    AguasGoConnectionError,
    AguasGoContractNotFoundError,
    AguasGoError,
    AguasGoInvalidCredentialsError,
    AguasGoServiceUnavailableError,
    AguasGoVerificationRequiredError,
    Town,
)

from .const import (
    APP_SITE_COMPANY,
    CONF_APP_SITE,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_COST_MODE,
    CONF_DEVICE_ID,
    CONF_METER_OFFSET,
    CONF_METER_READING,
    CONF_PRICE,
    CONF_SITE,
    CONF_TOWN,
    COST_MODE_FIXED,
    COST_MODE_NONE,
    COST_MODES,
    DEFAULT_COMPANY,
    DOMAIN,
)
from .helpers import async_create_client, async_create_http_session, build_unique_id

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .coordinator import AguasGoConfigEntry

_LOGGER = logging.getLogger(__name__)

_PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
_CONTRACT_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
PASSWORD_SCHEMA = probatio.Schema({probatio.Optional(CONF_PASSWORD): _PASSWORD_SELECTOR})
RECONFIGURE_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_PASSWORD): _PASSWORD_SELECTOR,
        probatio.Optional(CONF_CONTRACT): _CONTRACT_SELECTOR,
    }
)
OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_COST_MODE, default=COST_MODE_NONE): SelectSelector(
            SelectSelectorConfig(
                options=list(COST_MODES),
                mode=SelectSelectorMode.LIST,
                translation_key=CONF_COST_MODE,
            )
        ),
        probatio.Optional(CONF_PRICE): NumberSelector(
            NumberSelectorConfig(
                min=0, max=100, step="any", mode=NumberSelectorMode.BOX, unit_of_measurement="€/m³"
            )
        ),
        probatio.Optional(CONF_METER_READING): NumberSelector(
            NumberSelectorConfig(
                min=0,
                max=1_000_000,
                step="any",
                mode=NumberSelectorMode.BOX,
                unit_of_measurement="m³",
            )
        ),
    }
)

_ERROR_KEYS: tuple[tuple[type[AguasGoError], str], ...] = (
    (AguasGoInvalidCredentialsError, "invalid_auth"),
    (AguasGoVerificationRequiredError, "verification_required"),
    (AguasGoContractNotFoundError, "contract_not_found"),
    (AguasGoBlockedError, "blocked"),
    (AguasGoConnectionError, "cannot_connect"),
    (AguasGoServiceUnavailableError, "cannot_connect"),
)


def _error_key(err: AguasGoError) -> str:
    """Map a library error to a config flow error key."""
    for error_type, key in _ERROR_KEYS:
        if isinstance(err, error_type):
            return key
    return "unknown"


def _user_schema(towns: list[Town]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_TOWN): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=f"{t.site_code}|{t.town_code}", label=t.name)
                        for t in towns
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                    sort=True,
                )
            ),
            probatio.Required(CONF_EMAIL): TextSelector(
                TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
            ),
            probatio.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
            probatio.Optional(CONF_CONTRACT): _CONTRACT_SELECTOR,
        }
    )


class AguasGoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the AguasGo config flow (town, e-mail, password, optional contract)."""

    VERSION = 2
    MINOR_VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> AguasGoOptionsFlow:  # noqa: ARG004
        """Return the options flow (water cost and meter reading)."""
        return AguasGoOptionsFlow()

    def __init__(self) -> None:
        """Initialize the flow."""
        self._towns: list[Town] = []

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the town, the credentials and, optionally, the contract reference."""
        if not self._towns:
            try:
                self._towns = await AguasGoAppClient(
                    "01", session=async_create_http_session(self.hass)
                ).get_towns()
            except AguasGoError:
                _LOGGER.exception("Could not read the town list")
                return self.async_abort(reason="cannot_connect")
        errors: dict[str, str] = {}
        if user_input is not None:
            site_code, town_code = user_input[CONF_TOWN].split("|", 1)
            town = next(
                t for t in self._towns if t.site_code == site_code and t.town_code == town_code
            )
            email = user_input[CONF_EMAIL].strip()
            company = APP_SITE_COMPANY.get(site_code, DEFAULT_COMPANY)
            await self.async_set_unique_id(build_unique_id(company, email))
            self._abort_if_unique_id_configured()
            data = {
                CONF_SITE: company,
                CONF_APP_SITE: site_code,
                CONF_TOWN: town.name,
                CONF_EMAIL: email,
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_DEVICE_ID: secrets.token_hex(8),
            }
            if contract := (user_input.get(CONF_CONTRACT) or "").strip():
                data[CONF_CONTRACT] = contract
            client = await self._async_login(data, errors)
            if client is not None:
                try:
                    contracts = await client.get_contracts()
                except AguasGoError:
                    _LOGGER.exception("Could not read the contracts")
                    return self.async_abort(reason="cannot_connect")
                if not contracts:
                    return self.async_abort(reason="no_contracts")
                data[CONF_CONTRACT_KEY] = contracts[0].reference
                return self.async_create_entry(title=f"{town.name} ({email})", data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_user_schema(self._towns), user_input),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:  # noqa: ARG002
        """Start reauthentication when the login fails."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the login; a new password is only needed if the old one is rejected."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(entry.data)
            if password := user_input.get(CONF_PASSWORD):
                data[CONF_PASSWORD] = password
            if await self._async_login(data, errors) is not None:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=PASSWORD_SCHEMA,
            errors=errors,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the password or add, change or remove the contract reference.

        Devices and statistics keep their IDs: only the shown reference changes.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(entry.data)
            if password := user_input.get(CONF_PASSWORD):
                data[CONF_PASSWORD] = password
            if contract := (user_input.get(CONF_CONTRACT) or "").strip():
                data[CONF_CONTRACT] = contract
            else:
                data.pop(CONF_CONTRACT, None)
            if await self._async_login(data, errors) is not None:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA,
                user_input or {CONF_CONTRACT: entry.data.get(CONF_CONTRACT, "")},
            ),
            errors=errors,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
        )

    async def _async_login(
        self, data: dict[str, Any], errors: dict[str, str]
    ) -> AguasGoAppClient | None:
        """Log in (and check the contract reference); fill ``errors`` on failure."""
        client = async_create_client(
            self.hass,
            data[CONF_APP_SITE],
            device_id=data[CONF_DEVICE_ID],
            contract=data.get(CONF_CONTRACT),
        )
        try:
            await client.login(data[CONF_EMAIL], data[CONF_PASSWORD])
            if contract := data.get(CONF_CONTRACT):
                await client.verify_contract(contract)
        except AguasGoContractNotFoundError:
            errors[CONF_CONTRACT] = "contract_not_found"
            return None
        except AguasGoError as err:
            errors["base"] = _error_key(err)
            if errors["base"] == "unknown":
                _LOGGER.exception("Unexpected error during login")
            return None
        return client


class AguasGoOptionsFlow(OptionsFlowWithReload):
    """Choose how the water cost is calculated and calibrate the meter reading."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        entry: AguasGoConfigEntry = self.config_entry
        coordinator = getattr(entry, "runtime_data", None)
        errors: dict[str, str] = {}
        if user_input is not None:
            mode = user_input[CONF_COST_MODE]
            price = user_input.get(CONF_PRICE)
            options: dict[str, Any] = {CONF_COST_MODE: mode}
            if price:
                options[CONF_PRICE] = float(price)
            if CONF_METER_OFFSET in entry.options:
                options[CONF_METER_OFFSET] = entry.options[CONF_METER_OFFSET]
            reading = user_input.get(CONF_METER_READING)
            if mode == COST_MODE_FIXED and not price:
                errors[CONF_PRICE] = "price_required"
            elif reading is not None:
                total = coordinator.total_liters if coordinator is not None else None
                if total is None:
                    errors[CONF_METER_READING] = "no_consumption_yet"
                else:
                    options[CONF_METER_OFFSET] = round(float(reading) - total / 1000, 4)
            if not errors:
                return self.async_create_entry(data=options)
        suggested = dict(entry.options)
        if coordinator is not None and coordinator.meter_index is not None:
            suggested[CONF_METER_READING] = coordinator.meter_index
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, user_input or suggested
            ),
            errors=errors,
        )
