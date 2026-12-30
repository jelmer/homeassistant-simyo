"""Config flow for Simyo."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    SimyoApiError,
    SimyoAuthError,
    SimyoClient,
    SimyoClientOutdatedError,
    SimyoInvalidCodeError,
    SimyoMfaRequiredError,
    SimyoRateLimitError,
    SimyoUnexpectedResponseError,
)
from .const import (
    CONF_DEVICE_ID,
    CONF_PHONE_NUMBER,
    CONF_RELOGIN_BLOCKED,
    CONF_SESSION_TOKEN,
    CONF_VERIFICATION_CODE,
    DOMAIN,
)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PHONE_NUMBER): str,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
STEP_MFA_SCHEMA = vol.Schema({vol.Required(CONF_VERIFICATION_CODE): str})

_LOGGER = logging.getLogger(__name__)


def _error_key(err: SimyoApiError) -> str:
    if isinstance(err, SimyoClientOutdatedError):
        return "client_update_required"
    if isinstance(err, SimyoUnexpectedResponseError):
        return "unexpected_response"
    if isinstance(err, SimyoRateLimitError):
        return "rate_limited"
    return "cannot_connect"


class SimyoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a Simyo config flow."""

    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._device_id = str(uuid4())
        self._session: aiohttp.ClientSession | None = None
        # Set while a login is waiting for its verification code.
        self._client: SimyoClient | None = None
        self._data: dict[str, Any] = {}

    def _create_client(self, phone_number: str, password: str) -> SimyoClient:
        if self._session is None:
            # A session of our own, without cookies; see async_setup_entry.
            self._session = async_create_clientsession(
                self.hass, cookie_jar=aiohttp.DummyCookieJar()
            )
        return SimyoClient(self._session, phone_number, password, self._device_id)

    async def _login(
        self, data: dict[str, Any]
    ) -> tuple[ConfigFlowResult | None, dict[str, str]]:
        """Log in with the credentials in ``data``, which becomes the entry data.

        Returns the next step, or None and the errors to show on the form.
        """
        client = self._create_client(data[CONF_PHONE_NUMBER], data[CONF_PASSWORD])
        try:
            await client.login()
        except SimyoMfaRequiredError:
            self._client = client
            self._data = data
            return await self.async_step_mfa(), {}
        except SimyoAuthError:
            return None, {"base": "invalid_auth"}
        except SimyoApiError as err:
            _LOGGER.warning("Simyo login failed: %s", err)
            return None, {"base": _error_key(err)}
        return self._finish(client, data), {}

    def _finish(self, client: SimyoClient, data: dict[str, Any]) -> ConfigFlowResult:
        data = {
            **data,
            CONF_SESSION_TOKEN: client.session_token,
            CONF_RELOGIN_BLOCKED: client.relogin_blocked,
        }
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data=data
            )
        return self.async_create_entry(
            title=f"Simyo {data[CONF_PHONE_NUMBER]}", data=data
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            phone_number = user_input[CONF_PHONE_NUMBER].strip()
            await self.async_set_unique_id(phone_number)
            self._abort_if_unique_id_configured()
            result, errors = await self._login(
                {
                    **user_input,
                    CONF_PHONE_NUMBER: phone_number,
                    CONF_DEVICE_ID: self._device_id,
                }
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_mfa(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._client is None:
            return self.async_abort(reason="mfa_expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._client.verify_code(
                    user_input[CONF_VERIFICATION_CODE].strip()
                )
            except SimyoInvalidCodeError:
                errors["base"] = "invalid_code"
            except SimyoAuthError:
                self._client = None
                return self.async_abort(reason="mfa_expired")
            except SimyoApiError as err:
                _LOGGER.warning("Simyo verification failed: %s", err)
                errors["base"] = _error_key(err)
            else:
                client, self._client = self._client, None
                return self._finish(client, self._data)

        return self.async_show_form(
            step_id="mfa", data_schema=STEP_MFA_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        phone_number = entry.data[CONF_PHONE_NUMBER]
        self._device_id = entry.data.get(CONF_DEVICE_ID, self._device_id)
        if user_input is not None:
            result, errors = await self._login(
                {
                    **entry.data,
                    CONF_PASSWORD: user_input[CONF_PASSWORD],
                    CONF_DEVICE_ID: self._device_id,
                }
            )
            if result is not None:
                return result

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"phone_number": phone_number},
            errors=errors,
        )
