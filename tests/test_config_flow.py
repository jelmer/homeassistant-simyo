"""Tests for the Simyo config flow."""

from __future__ import annotations

import tempfile
import unittest

from homeassistant.config_entries import SOURCE_USER, ConfigEntries
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant

from custom_components.simyo.config_flow import SimyoConfigFlow
from custom_components.simyo.const import CONF_PHONE_NUMBER, DOMAIN


class RecordingFlow(SimyoConfigFlow):
    """Config flow that records login attempts rather than contacting Simyo."""

    def __init__(self) -> None:
        super().__init__()
        self.logins: list[tuple[str, str]] = []

    async def _validate(self, phone_number: str, password: str) -> None:
        self.logins.append((phone_number, password))


class UserStepTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        hass = HomeAssistant(config_dir.name)
        hass.config_entries = ConfigEntries(hass, {})
        self.flow = RecordingFlow()
        self.flow.hass = hass
        self.flow.handler = DOMAIN
        self.flow.flow_id = "test"
        self.flow.context = {"source": SOURCE_USER}

    async def test_phone_number_is_stripped(self) -> None:
        result = await self.flow.async_step_user(
            {CONF_PHONE_NUMBER: " 0612345678\n", CONF_PASSWORD: "secret"}
        )
        self.assertEqual("0612345678", self.flow.unique_id)
        self.assertEqual([("0612345678", "secret")], self.flow.logins)
        self.assertEqual("Simyo 0612345678", result["title"])
        self.assertEqual(
            {CONF_PHONE_NUMBER: "0612345678", CONF_PASSWORD: "secret"},
            result["data"],
        )
