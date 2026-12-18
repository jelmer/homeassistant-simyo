"""Tests for the Simyo config flow."""

from __future__ import annotations

import tempfile
import unittest
from uuid import UUID

from homeassistant.config_entries import SOURCE_USER, ConfigEntries
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant

from custom_components.simyo.api import (
    SimyoApiError,
    SimyoAuthError,
    SimyoClientOutdatedError,
    SimyoRateLimitError,
    SimyoUnexpectedResponseError,
)
from custom_components.simyo.config_flow import SimyoConfigFlow
from custom_components.simyo.const import CONF_DEVICE_ID, CONF_PHONE_NUMBER, DOMAIN


class RecordingFlow(SimyoConfigFlow):
    """Config flow that records login attempts rather than contacting Simyo."""

    def __init__(self) -> None:
        super().__init__()
        self.logins: list[tuple[str, str]] = []

    async def _validate(self, phone_number: str, password: str) -> None:
        self.logins.append((phone_number, password))


class FailingFlow(SimyoConfigFlow):
    """Config flow in which every login attempt fails with ``error``."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    async def _validate(self, phone_number: str, password: str) -> None:
        raise self.error


class UserStepTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        self.hass = HomeAssistant(config_dir.name)
        self.hass.config_entries = ConfigEntries(self.hass, {})
        self.flow = self.prepare(RecordingFlow())

    def prepare[FlowT: SimyoConfigFlow](self, flow: FlowT) -> FlowT:
        flow.hass = self.hass
        flow.handler = DOMAIN
        flow.flow_id = "test"
        flow.context = {"source": SOURCE_USER}
        return flow

    async def login_error(self, error: Exception) -> dict[str, str] | None:
        flow = self.prepare(FailingFlow(error))
        result = await flow.async_step_user(
            {CONF_PHONE_NUMBER: "0612345678", CONF_PASSWORD: "secret"}
        )
        return result["errors"]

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

    async def test_phone_number_is_stripped(self) -> None:
        result = await self.flow.async_step_user(
            {CONF_PHONE_NUMBER: " 0612345678\n", CONF_PASSWORD: "secret"}
        )
        self.assertEqual("0612345678", self.flow.unique_id)
        self.assertEqual([("0612345678", "secret")], self.flow.logins)
        self.assertEqual("Simyo 0612345678", result["title"])
        self.assertEqual(
            {
                CONF_PHONE_NUMBER: "0612345678",
                CONF_PASSWORD: "secret",
                CONF_DEVICE_ID: self.flow._device_id,
            },
            result["data"],
        )

    async def test_device_id(self) -> None:
        result = await self.flow.async_step_user(
            {CONF_PHONE_NUMBER: "0612345678", CONF_PASSWORD: "secret"}
        )
        device_id = result["data"][CONF_DEVICE_ID]
        self.assertEqual(device_id, str(UUID(device_id)))
        self.assertNotEqual(device_id, RecordingFlow()._device_id)
