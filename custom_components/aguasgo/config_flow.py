"""Config flow for the AguasGo integration."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from aguasgo import (
    SITES,
    AguasGoBlockedError,
    AguasGoClient,
    AguasGoConnectionError,
    AguasGoError,
    AguasGoInvalidCredentialsError,
    AguasGoInvalidOtpError,
    AguasGoPasswordResetRequiredError,
    AguasGoServiceUnavailableError,
    AguasGoTermsAcceptanceRequiredError,
    OtpChallenge,
    get_site,
)

from .const import CONF_CODE, CONF_SITE, DOMAIN
from .helpers import SessionStore, async_create_client, build_unique_id

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER = logging.getLogger(__name__)

_PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)

USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_SITE): SelectSelector(
            SelectSelectorConfig(
                options=[SelectOptionDict(value=site.id, label=site.name) for site in SITES],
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
PASSWORD_SCHEMA = probatio.Schema({probatio.Optional(CONF_PASSWORD): _PASSWORD_SELECTOR})
CODE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_CODE): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="one-time-code")
        )
    }
)


_ERROR_KEYS: tuple[tuple[type[AguasGoError], str], ...] = (
    (AguasGoInvalidCredentialsError, "invalid_auth"),
    (AguasGoPasswordResetRequiredError, "password_expired"),
    (AguasGoTermsAcceptanceRequiredError, "terms_required"),
    (AguasGoInvalidOtpError, "invalid_code"),
    (AguasGoBlockedError, "blocked"),
    (AguasGoConnectionError, "cannot_connect"),
    (AguasGoServiceUnavailableError, "cannot_connect"),
)


def _login_error(err: AguasGoError) -> str:
    """Map a library error to a config flow error key."""
    for error_type, key in _ERROR_KEYS:
        if isinstance(err, error_type):
            return key
    return "unknown"


class AguasGoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the AguasGo config flow (password + e-mailed verification code)."""

    VERSION = 1
    MINOR_VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._site_id = ""
        self._email = ""
        self._password = ""
        self._client: AguasGoClient | None = None
        self._challenge: OtpChallenge | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the site and the credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._site_id = user_input[CONF_SITE]
            self._email = user_input[CONF_EMAIL].strip()
            self._password = user_input[CONF_PASSWORD]
            await self.async_set_unique_id(build_unique_id(self._site_id, self._email))
            self._abort_if_unique_id_configured()
            if (result := await self._async_start_login(errors)) is not None:
                return result
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauthentication when the session expired."""
        self._site_id = entry_data[CONF_SITE]
        self._email = entry_data[CONF_EMAIL]
        self._password = entry_data[CONF_PASSWORD]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Send a new code; optionally take a new password."""
        return await self._async_step_password("reauth_confirm", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the password (and log in again)."""
        entry = self._get_reconfigure_entry()
        self._site_id = entry.data[CONF_SITE]
        self._email = entry.data[CONF_EMAIL]
        self._password = entry.data[CONF_PASSWORD]
        return await self._async_step_password("reconfigure", user_input)

    async def _async_step_password(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if new_password := user_input.get(CONF_PASSWORD):
                self._password = new_password
            if (result := await self._async_start_login(errors)) is not None:
                return result
        return self.async_show_form(
            step_id=step_id,
            data_schema=PASSWORD_SCHEMA,
            errors=errors,
            description_placeholders={
                "email": self._email,
                "site": get_site(self._site_id).name,
            },
        )

    async def _async_start_login(self, errors: dict[str, str]) -> ConfigFlowResult | None:
        """Log in; return the next step, or ``None`` after filling ``errors``."""
        self._client = async_create_client(self.hass, self._site_id)
        try:
            self._challenge = await self._client.login(self._email, self._password)
        except AguasGoError as err:
            errors["base"] = _login_error(err)
            if errors["base"] == "unknown":
                _LOGGER.exception("Unexpected error during login")
            return None
        if self._challenge is None:
            return await self._async_finish()
        return await self.async_step_code()

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the verification code e-mailed by the site."""
        errors: dict[str, str] = {}
        if user_input is not None and self._client and self._challenge:
            try:
                await self._client.verify_otp(self._challenge, user_input[CONF_CODE])
            except AguasGoError as err:
                errors["base"] = _login_error(err)
                if errors["base"] == "unknown":
                    _LOGGER.exception("Unexpected error verifying the code")
            else:
                return await self._async_finish()
        return self.async_show_form(
            step_id="code",
            data_schema=CODE_SCHEMA,
            errors=errors,
            description_placeholders={"email": self._email},
        )

    async def _async_finish(self) -> ConfigFlowResult:
        """Store the session and create or update the entry."""
        client = self._client
        if client is None:  # pragma: no cover - set before any login step
            return self.async_abort(reason="unknown")
        try:
            contracts = await client.get_contracts()
        except AguasGoError:
            _LOGGER.exception("Could not read the contracts")
            return self.async_abort(reason="cannot_connect")
        if not contracts:
            return self.async_abort(reason="no_contracts")
        unique_id = build_unique_id(self._site_id, self._email)
        await SessionStore(self.hass, unique_id).async_save(client.export_session())
        data = {CONF_SITE: self._site_id, CONF_EMAIL: self._email, CONF_PASSWORD: self._password}
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(self._get_reconfigure_entry(), data=data)
        return self.async_create_entry(
            title=f"{get_site(self._site_id).name} ({self._email})", data=data
        )
