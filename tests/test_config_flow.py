"""Tests for the Simyo config flow."""

from __future__ import annotations

import tempfile
import unittest
from types import MappingProxyType
from typing import Any
from uuid import UUID

import aiohttp
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_USER,
    ConfigEntries,
    ConfigEntry,
    ConfigFlowResult,
)
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import TextSelector, TextSelectorType

from custom_components.simyo import config_flow
from custom_components.simyo.api import (
    SimyoApiError,
    SimyoAuthError,
    SimyoChallengeExpiredError,
    SimyoClient,
    SimyoClientOutdatedError,
    SimyoInvalidCodeError,
    SimyoMfaRequiredError,
    SimyoRateLimitError,
    SimyoUnexpectedResponseError,
)
from custom_components.simyo.config_flow import SimyoConfigFlow
from custom_components.simyo.const import (
    CONF_DEVICE_ID,
    CONF_PHONE_NUMBER,
    CONF_RELOGIN_BLOCKED,
    CONF_SESSION_TOKEN,
    CONF_VERIFICATION_CODE,
    DOMAIN,
)

USER_INPUT = {CONF_PHONE_NUMBER: "0612345678", CONF_PASSWORD: "secret"}


class ScriptedClient(SimyoClient):
    """Client that fails as scripted rather than contacting Simyo."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        phone_number: str,
        password: str,
        device_id: str,
        login_error: Exception | None,
        verify_errors: list[Exception | None],
    ) -> None:
        super().__init__(session, phone_number, password, device_id)
        self.password = password
        self.login_error = login_error
        self.verify_errors = verify_errors
        self.codes: list[str] = []

    async def login(self) -> None:
        if self.login_error is not None:
            raise self.login_error
        self._session_token = "session"

    async def verify_code(self, code: str) -> None:
        self.codes.append(code)
        error = self.verify_errors.pop(0)
        if error is not None:
            raise error
        self._session_token = "verified"


class ScriptedFlow(SimyoConfigFlow):
    """Config flow that hands out scripted clients."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        login_error: Exception | None = None,
        verify_errors: list[Exception | None] | None = None,
    ) -> None:
        super().__init__()
        self.session = session
        self.login_error = login_error
        self.verify_errors = verify_errors or []
        self.clients: list[ScriptedClient] = []

    def _create_client(self, phone_number: str, password: str) -> SimyoClient:
        client = ScriptedClient(
            self.session,
            phone_number,
            password,
            self._device_id,
            self.login_error,
            self.verify_errors,
        )
        self.clients.append(client)
        return client

    def async_update_reload_and_abort(
        self, entry: ConfigEntry, *args: Any, **kwargs: Any
    ) -> ConfigFlowResult:
        """Update the entry without the reload, which needs a running instance."""
        return self.async_update_and_abort(entry, *args, **kwargs)


class FlowTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        self.hass = HomeAssistant(config_dir.name)
        self.hass.config_entries = ConfigEntries(self.hass, {})
        self.session = aiohttp.ClientSession()
        self.addAsyncCleanup(self.session.close)

    def assert_password_is_masked(self, result: ConfigFlowResult) -> None:
        schema = result["data_schema"]
        assert schema is not None
        selector = schema.schema[CONF_PASSWORD]
        self.assertIsInstance(selector, TextSelector)
        self.assertEqual(TextSelectorType.PASSWORD, selector.config["type"])

    def flow(
        self,
        login_error: Exception | None = None,
        verify_errors: list[Exception | None] | None = None,
        context: dict[str, Any] | None = None,
    ) -> ScriptedFlow:
        flow = ScriptedFlow(self.session, login_error, verify_errors)
        flow.hass = self.hass
        flow.handler = DOMAIN
        flow.flow_id = "test"
        flow.context = context or {"source": SOURCE_USER}  # type: ignore[assignment]
        return flow


class UserStepTests(FlowTestCase):
    async def login_error(self, error: Exception) -> dict[str, str] | None:
        result = await self.flow(login_error=error).async_step_user(USER_INPUT)
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual("user", result["step_id"])
        return result["errors"]

    async def test_api_failure_is_logged(self) -> None:
        with self.assertLogs(config_flow._LOGGER, "WARNING") as logs:
            await self.login_error(SimyoUnexpectedResponseError("Login failed (500)"))
        self.assertEqual(
            [
                f"WARNING:{config_flow.__name__}:"
                + "Simyo login failed: Login failed (500)"
            ],
            logs.output,
        )

    async def test_rejected_credentials_are_not_logged(self) -> None:
        with self.assertNoLogs(config_flow._LOGGER, "WARNING"):
            await self.login_error(SimyoAuthError("denied"))

    async def test_invalid_auth(self) -> None:
        self.assertEqual(
            {"base": "invalid_auth"}, await self.login_error(SimyoAuthError("denied"))
        )

    async def test_cannot_connect(self) -> None:
        self.assertEqual(
            {"base": "cannot_connect"}, await self.login_error(SimyoApiError("down"))
        )

    async def test_client_update_required(self) -> None:
        self.assertEqual(
            {"base": "client_update_required"},
            await self.login_error(SimyoClientOutdatedError("too old")),
        )

    async def test_unexpected_response(self) -> None:
        self.assertEqual(
            {"base": "unexpected_response"},
            await self.login_error(SimyoUnexpectedResponseError("garbage")),
        )

    async def test_rate_limited(self) -> None:
        self.assertEqual(
            {"base": "rate_limited"},
            await self.login_error(SimyoRateLimitError("slow down")),
        )

    async def test_password_is_masked(self) -> None:
        self.assert_password_is_masked(await self.flow().async_step_user())

    async def test_phone_number_is_stripped(self) -> None:
        flow = self.flow()
        result = await flow.async_step_user(
            {CONF_PHONE_NUMBER: " 0612345678\n", CONF_PASSWORD: "secret"}
        )
        self.assertEqual("0612345678", flow.unique_id)
        (client,) = flow.clients
        self.assertEqual(
            ("0612345678", "secret"), (client.phone_number, client.password)
        )
        self.assertEqual("Simyo 0612345678", result["title"])
        self.assertEqual(
            {
                CONF_PHONE_NUMBER: "0612345678",
                CONF_PASSWORD: "secret",
                CONF_DEVICE_ID: flow._device_id,
                CONF_SESSION_TOKEN: "session",
                CONF_RELOGIN_BLOCKED: False,
            },
            result["data"],
        )

    async def test_device_id(self) -> None:
        flow = self.flow()
        result = await flow.async_step_user(USER_INPUT)
        device_id = result["data"][CONF_DEVICE_ID]
        self.assertEqual(device_id, str(UUID(device_id)))
        self.assertNotEqual(device_id, self.flow()._device_id)
        (client,) = flow.clients
        self.assertEqual(device_id, client.device_id)


class MfaStepTests(FlowTestCase):
    async def start(self, verify_errors: list[Exception | None]) -> ScriptedFlow:
        flow = self.flow(SimyoMfaRequiredError("code required"), verify_errors)
        result = await flow.async_step_user(USER_INPUT)
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual("mfa", result["step_id"])
        self.assertEqual({}, result["errors"])
        return flow

    async def test_code_completes_the_login(self) -> None:
        flow = await self.start([None])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: " 123456\n"})
        self.assertEqual(FlowResultType.CREATE_ENTRY, result["type"])
        self.assertEqual("Simyo 0612345678", result["title"])
        self.assertEqual(
            {
                CONF_PHONE_NUMBER: "0612345678",
                CONF_PASSWORD: "secret",
                CONF_DEVICE_ID: flow._device_id,
                CONF_SESSION_TOKEN: "verified",
                CONF_RELOGIN_BLOCKED: False,
            },
            result["data"],
        )
        (client,) = flow.clients
        self.assertEqual(["123456"], client.codes)

    async def test_invalid_code_can_be_retried(self) -> None:
        flow = await self.start([SimyoInvalidCodeError("rejected"), None])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual("mfa", result["step_id"])
        self.assertEqual({"base": "invalid_code"}, result["errors"])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "222222"})
        self.assertEqual(FlowResultType.CREATE_ENTRY, result["type"])
        (client,) = flow.clients
        self.assertEqual(["111111", "222222"], client.codes)

    async def test_connection_failure_can_be_retried(self) -> None:
        flow = await self.start([SimyoApiError("down"), None])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual({"base": "cannot_connect"}, result["errors"])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(FlowResultType.CREATE_ENTRY, result["type"])

    async def test_verification_failure_is_logged(self) -> None:
        flow = await self.start([SimyoApiError("Verification failed (503)")])
        with self.assertLogs(config_flow._LOGGER, "WARNING") as logs:
            await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(
            [
                f"WARNING:{config_flow.__name__}:"
                + "Simyo verification failed: Verification failed (503)"
            ],
            logs.output,
        )

    async def test_rejected_code_is_not_logged(self) -> None:
        flow = await self.start([SimyoInvalidCodeError("rejected")])
        with self.assertNoLogs(config_flow._LOGGER, "WARNING"):
            await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})

    async def test_rate_limit_can_be_retried(self) -> None:
        flow = await self.start([SimyoRateLimitError("slow down"), None])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual({"base": "rate_limited"}, result["errors"])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(FlowResultType.CREATE_ENTRY, result["type"])

    async def test_expired_challenge_aborts(self) -> None:
        flow = await self.start([SimyoChallengeExpiredError("expired")])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(FlowResultType.ABORT, result["type"])
        self.assertEqual("mfa_expired", result["reason"])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "111111"})
        self.assertEqual(FlowResultType.ABORT, result["type"])
        (client,) = flow.clients
        self.assertEqual(["111111"], client.codes)

    async def test_without_pending_login(self) -> None:
        result = await self.flow().async_step_mfa()
        self.assertEqual(FlowResultType.ABORT, result["type"])
        self.assertEqual("mfa_expired", result["reason"])


class ReauthTests(FlowTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.entry = ConfigEntry(
            data={
                CONF_PHONE_NUMBER: "0612345678",
                CONF_PASSWORD: "old",
                CONF_DEVICE_ID: "device",
                CONF_SESSION_TOKEN: "expired",
                CONF_RELOGIN_BLOCKED: True,
            },
            discovery_keys=MappingProxyType({}),
            domain=DOMAIN,
            minor_version=1,
            options={},
            source=SOURCE_USER,
            subentries_data=None,
            title="Simyo 0612345678",
            unique_id="0612345678",
            version=1,
        )
        self.hass.config_entries._entries[self.entry.entry_id] = self.entry

    def reauth_flow(
        self,
        login_error: Exception | None = None,
        verify_errors: list[Exception | None] | None = None,
    ) -> ScriptedFlow:
        return self.flow(
            login_error,
            verify_errors,
            {"source": SOURCE_REAUTH, "entry_id": self.entry.entry_id},
        )

    async def test_form(self) -> None:
        result = await self.reauth_flow().async_step_reauth(self.entry.data)
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual("reauth_confirm", result["step_id"])
        self.assertEqual(
            {"phone_number": "0612345678", "name": "Simyo 0612345678"},
            result["description_placeholders"],
        )
        self.assert_password_is_masked(result)

    async def test_invalid_auth(self) -> None:
        flow = self.reauth_flow(SimyoAuthError("denied"))
        result = await flow.async_step_reauth_confirm({CONF_PASSWORD: "new"})
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual({"base": "invalid_auth"}, result["errors"])
        self.assertEqual("old", self.entry.data[CONF_PASSWORD])

    async def test_new_password(self) -> None:
        flow = self.reauth_flow()
        result = await flow.async_step_reauth_confirm({CONF_PASSWORD: "new"})
        self.assertEqual(FlowResultType.ABORT, result["type"])
        self.assertEqual("reauth_successful", result["reason"])
        self.assertEqual(
            {
                CONF_PHONE_NUMBER: "0612345678",
                CONF_PASSWORD: "new",
                CONF_DEVICE_ID: "device",
                CONF_SESSION_TOKEN: "session",
                CONF_RELOGIN_BLOCKED: False,
            },
            dict(self.entry.data),
        )
        (client,) = flow.clients
        self.assertEqual("device", client.device_id)

    async def test_with_verification_code(self) -> None:
        flow = self.reauth_flow(SimyoMfaRequiredError("code required"), [None])
        result = await flow.async_step_reauth_confirm({CONF_PASSWORD: "new"})
        self.assertEqual(FlowResultType.FORM, result["type"])
        self.assertEqual("mfa", result["step_id"])
        self.assertEqual("old", self.entry.data[CONF_PASSWORD])
        self.assertEqual("expired", self.entry.data[CONF_SESSION_TOKEN])
        result = await flow.async_step_mfa({CONF_VERIFICATION_CODE: "123456"})
        self.assertEqual(FlowResultType.ABORT, result["type"])
        self.assertEqual("reauth_successful", result["reason"])
        self.assertEqual("new", self.entry.data[CONF_PASSWORD])
        self.assertEqual("verified", self.entry.data[CONF_SESSION_TOKEN])
        self.assertFalse(self.entry.data[CONF_RELOGIN_BLOCKED])
