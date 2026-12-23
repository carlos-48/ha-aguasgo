"""Config flow for the AguasGo integration."""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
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
    AguasGoClient,
    AguasGoConnectionError,
    AguasGoError,
    AguasGoInvalidCredentialsError,
    AguasGoInvalidOtpError,
    AguasGoPasswordResetRequiredError,
    AguasGoServiceUnavailableError,
    AguasGoTermsAcceptanceRequiredError,
    AguasGoVerificationRequiredError,
    Contract,
    OtpChallenge,
    Town,
)

from .const import (
    APP_SITE_COMPANY,
    CONF_APP_SITE,
    CONF_CODE,
    CONF_CONTRACT,
    CONF_CONTRACT_KEY,
    CONF_COST_MODE,
    CONF_DEVICE_ID,
    CONF_METER_ANCHOR,
    CONF_PRICE,
    CONF_SITE,
    CONF_SKIP_WEB,
    CONF_TOWN,
    CONF_WEB_ACTION,
    COST_MODE_FIXED,
    COST_MODE_NONE,
    COST_MODES,
    DEFAULT_COMPANY,
    DOMAIN,
    WEB_ACTION_RETRY,
    WEB_ACTION_SKIP,
)
from .helpers import (
    async_create_client,
    async_create_http_session,
    async_create_web_client,
    build_unique_id,
)
from .web import ContractNotMatchedError, WebStore, async_collect

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER = logging.getLogger(__name__)

_PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
PASSWORD_SCHEMA = probatio.Schema({probatio.Optional(CONF_PASSWORD): _PASSWORD_SELECTOR})
CODE_SCHEMA = probatio.Schema(
    {
        probatio.Optional(CONF_CODE): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="one-time-code")
        ),
        probatio.Optional(CONF_SKIP_WEB, default=False): BooleanSelector(),
    }
)
WEB_PROBLEM_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_WEB_ACTION, default=WEB_ACTION_RETRY): SelectSelector(
            SelectSelectorConfig(
                options=[WEB_ACTION_RETRY, WEB_ACTION_SKIP],
                mode=SelectSelectorMode.LIST,
                translation_key=CONF_WEB_ACTION,
            )
        )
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
    }
)

_ERROR_KEYS: tuple[tuple[type[AguasGoError], str], ...] = (
    (AguasGoInvalidCredentialsError, "invalid_auth"),
    (AguasGoVerificationRequiredError, "verification_required"),
    (AguasGoBlockedError, "blocked"),
    (AguasGoConnectionError, "cannot_connect"),
    (AguasGoServiceUnavailableError, "cannot_connect"),
)


_WEB_ERROR_KEYS: tuple[tuple[type[AguasGoError], str], ...] = (
    (AguasGoInvalidCredentialsError, "web_invalid_auth"),
    (AguasGoPasswordResetRequiredError, "web_password_expired"),
    (AguasGoTermsAcceptanceRequiredError, "web_terms_required"),
    (AguasGoInvalidOtpError, "invalid_code"),
    (ContractNotMatchedError, "web_contract_unclear"),
    (AguasGoBlockedError, "blocked"),
    (AguasGoConnectionError, "cannot_connect"),
    (AguasGoServiceUnavailableError, "cannot_connect"),
)


def _error_key(
    err: AguasGoError, keys: tuple[tuple[type[AguasGoError], str], ...] = _ERROR_KEYS
) -> str:
    """Map a library error to a config flow error key."""
    for error_type, key in keys:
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
        }
    )


class AguasGoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the AguasGo config flow.

    Every path logs in to the app API, which is what the integration needs to
    work, and then offers to synchronize with the website (one e-mailed code).
    """

    VERSION = 2
    MINOR_VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> AguasGoOptionsFlow:  # noqa: ARG004
        """Return the options flow (water cost)."""
        return AguasGoOptionsFlow()

    def __init__(self) -> None:
        """Initialize the flow."""
        self._towns: list[Town] = []
        self._data: dict[str, Any] = {}
        self._app_contract: Contract | None = None
        self._web: AguasGoClient | None = None
        self._challenge: OtpChallenge | None = None

    # App login ------------------------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the town and the credentials."""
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
            if (result := await self._async_login(data, errors)) is not None:
                return result
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_user_schema(self._towns), user_input),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:  # noqa: ARG002
        """Start reauthentication when the app API rejects the login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the login; a new password is only needed if the old one is rejected."""
        return await self._async_step_password(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the password or synchronize with the website (again)."""
        return await self._async_step_password(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _async_step_password(
        self, step_id: str, entry: ConfigEntry, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(entry.data)
            if password := user_input.get(CONF_PASSWORD):
                data[CONF_PASSWORD] = password
            if (result := await self._async_login(data, errors)) is not None:
                return result
        return self.async_show_form(
            step_id=step_id,
            data_schema=PASSWORD_SCHEMA,
            errors=errors,
            description_placeholders={"email": entry.data[CONF_EMAIL]},
        )

    async def _async_login(
        self, data: dict[str, Any], errors: dict[str, str]
    ) -> ConfigFlowResult | None:
        """Log in to the app; return the next step, or ``None`` after filling ``errors``."""
        client = async_create_client(self.hass, data[CONF_APP_SITE], device_id=data[CONF_DEVICE_ID])
        try:
            await client.login(data[CONF_EMAIL], data[CONF_PASSWORD])
            contracts = await client.get_contracts()
        except AguasGoError as err:
            errors["base"] = _error_key(err)
            if errors["base"] == "unknown":
                _LOGGER.exception("Unexpected error during login")
            return None
        if not contracts:
            return self.async_abort(reason="no_contracts")
        self._data = data
        self._app_contract = contracts[0]
        return await self._async_start_web()

    # Website synchronization (optional) -----------------------------------------------

    async def _async_start_web(self) -> ConfigFlowResult:
        """Log in to the website, which e-mails a code (if the town has a website)."""
        if self._data[CONF_APP_SITE] not in APP_SITE_COMPANY:
            return self._async_finish()
        self._web = async_create_web_client(self.hass, self._data[CONF_SITE])
        try:
            self._challenge = await self._web.login(
                self._data[CONF_EMAIL], self._data[CONF_PASSWORD]
            )
        except AguasGoError as err:
            return self._async_web_problem(err)
        if self._challenge is None:
            return await self._async_sync_web(self._web)
        return await self.async_step_code()

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the e-mailed code, or continue without the website."""
        errors: dict[str, str] = {}
        if user_input is not None and self._web is not None and self._challenge is not None:
            code = (user_input.get(CONF_CODE) or "").strip()
            if user_input.get(CONF_SKIP_WEB):
                return self._async_finish()
            if not code:
                errors[CONF_CODE] = "code_required"
            else:
                try:
                    await self._web.verify_otp(self._challenge, code)
                except AguasGoInvalidOtpError:
                    errors[CONF_CODE] = "invalid_code"
                except AguasGoError as err:
                    return self._async_web_problem(err)
                else:
                    return await self._async_sync_web(self._web)
        return self.async_show_form(
            step_id="code",
            data_schema=CODE_SCHEMA,
            errors=errors,
            description_placeholders={"email": self._data[CONF_EMAIL]},
        )

    @callback
    def _async_web_problem(self, err: AguasGoError) -> ConfigFlowResult:
        """Explain a website problem; it never prevents using the integration."""
        _LOGGER.warning("Could not synchronize with the website: %s", err)
        return self.async_show_form(
            step_id="web_problem",
            data_schema=WEB_PROBLEM_SCHEMA,
            errors={"base": _error_key(err, _WEB_ERROR_KEYS)},
        )

    async def async_step_web_problem(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the website or continue without it."""
        if user_input is not None and user_input[CONF_WEB_ACTION] == WEB_ACTION_SKIP:
            return self._async_finish()
        return await self._async_start_web()

    async def _async_sync_web(self, web: AguasGoClient) -> ConfigFlowResult:
        """Read what the app lacks; the session is left for the history import."""
        assert self._app_contract is not None  # noqa: S101 - set by the app login
        try:
            snapshot = await async_collect(web, self._app_contract, self._data.get(CONF_CONTRACT))
            session = web.export_session()
        except AguasGoError as err:
            return self._async_web_problem(err)
        self._data[CONF_CONTRACT] = snapshot.contract.reference
        if snapshot.meter is not None:
            self._data[CONF_METER_ANCHOR] = snapshot.meter.to_dict()
        unique_id = build_unique_id(self._data[CONF_SITE], self._data[CONF_EMAIL])
        await WebStore(self.hass, unique_id).async_save(snapshot, session)
        return self._async_finish()

    @callback
    def _async_finish(self) -> ConfigFlowResult:
        """Create or update the entry."""
        assert self._app_contract is not None  # noqa: S101 - set by the app login
        data = self._data
        # The key identifies the device and the statistics: once set, it never changes.
        data.setdefault(CONF_CONTRACT_KEY, data.get(CONF_CONTRACT, self._app_contract.reference))
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(self._get_reconfigure_entry(), data=data)
        return self.async_create_entry(title=f"{data[CONF_TOWN]} ({data[CONF_EMAIL]})", data=data)


class AguasGoOptionsFlow(OptionsFlowWithReload):
    """Choose how the water cost is calculated."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the cost options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            mode = user_input[CONF_COST_MODE]
            price = user_input.get(CONF_PRICE)
            if mode == COST_MODE_FIXED and not price:
                errors[CONF_PRICE] = "price_required"
            else:
                options: dict[str, Any] = {CONF_COST_MODE: mode}
                if price:
                    options[CONF_PRICE] = float(price)
                return self.async_create_entry(data=options)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, user_input or dict(self.config_entry.options)
            ),
            errors=errors,
        )
