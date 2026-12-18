"""Config flow for Simyo."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    SimyoApiError,
    SimyoAuthError,
    SimyoClient,
    SimyoClientOutdatedError,
    SimyoRateLimitError,
    SimyoUnexpectedResponseError,
)
from .const import CONF_DEVICE_ID, CONF_PHONE_NUMBER, DOMAIN

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PHONE_NUMBER): str,
        vol.Required(CONF_PASSWORD): str,
    }
)


class SimyoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a Simyo config flow."""

    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._device_id = str(uuid4())

    def _create_client(self, phone_number: str, password: str) -> SimyoClient:
        session = async_get_clientsession(self.hass)
        return SimyoClient(session, phone_number, password, self._device_id)

    async def _validate(self, phone_number: str, password: str) -> None:
        await self._create_client(phone_number, password).login()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            phone_number = user_input[CONF_PHONE_NUMBER].strip()
            await self.async_set_unique_id(phone_number)
            self._abort_if_unique_id_configured()
            try:
                await self._validate(phone_number, user_input[CONF_PASSWORD])
            except SimyoAuthError:
                errors["base"] = "invalid_auth"
            except SimyoClientOutdatedError:
                errors["base"] = "client_update_required"
            except SimyoUnexpectedResponseError:
                errors["base"] = "unexpected_response"
            except SimyoRateLimitError:
                errors["base"] = "rate_limited"
            except SimyoApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=f"Simyo {phone_number}",
                    data={
                        **user_input,
                        CONF_PHONE_NUMBER: phone_number,
                        CONF_DEVICE_ID: self._device_id,
                    },
                )

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]  # noqa: ARG002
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
            try:
                await self._validate(phone_number, user_input[CONF_PASSWORD])
            except SimyoAuthError:
                errors["base"] = "invalid_auth"
            except SimyoClientOutdatedError:
                errors["base"] = "client_update_required"
            except SimyoUnexpectedResponseError:
                errors["base"] = "unexpected_response"
            except SimyoRateLimitError:
                errors["base"] = "rate_limited"
            except SimyoApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data={
                        **entry.data,
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_DEVICE_ID: self._device_id,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"phone_number": phone_number},
            errors=errors,
        )
