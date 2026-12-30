"""Tests for the Simyo coordinator."""

from __future__ import annotations

import tempfile
import unittest
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.simyo import coordinator
from custom_components.simyo.api import SimyoApiError, SimyoAuthError, SimyoClient
from custom_components.simyo.const import (
    CONF_PHONE_NUMBER,
    CONF_RELOGIN_BLOCKED,
    CONF_SESSION_TOKEN,
)
from custom_components.simyo.coordinator import SimyoCoordinator

from .common import add_entry


class ScriptedClient(SimyoClient):
    """Client whose fetch ends with a given session and outcome."""

    def __init__(self, session: aiohttp.ClientSession, token: str | None) -> None:
        super().__init__(session, "0600000000", "secret", "device", token)
        self.next_token: str | None = token
        self.next_relogin_blocked = False
        self.error: Exception | None = None
        self.balance: dict[str, Any] = {"balance": 7.5}

    async def fetch_all(self) -> dict[str, Any]:
        self._session_token = self.next_token
        self._relogin_blocked = self.next_relogin_blocked
        if self.error is not None:
            raise self.error
        return {"balance": self.balance, "usage": {}}


class SessionTokenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        self.hass = HomeAssistant(config_dir.name)
        self.hass.config_entries = ConfigEntries(self.hass, {})
        session = aiohttp.ClientSession()
        self.addAsyncCleanup(session.close)
        self.entry = add_entry(
            self.hass,
            {
                CONF_PHONE_NUMBER: "0600000000",
                CONF_SESSION_TOKEN: "old",
                CONF_RELOGIN_BLOCKED: False,
            },
        )
        self.client = ScriptedClient(session, "old")
        self.coordinator = SimyoCoordinator(self.hass, self.client, self.entry)

    async def test_unchanged(self) -> None:
        data = self.entry.data
        self.assertEqual(
            {"balance": {"balance": 7.5}, "usage": {}},
            await self.coordinator._async_update_data(),
        )
        self.assertIs(data, self.entry.data)

    async def test_logged_payload_is_redacted(self) -> None:
        self.client.balance = {"balance": 7.5, "sessionToken": "new"}
        with self.assertLogs(coordinator._LOGGER, "DEBUG") as logs:
            data = await self.coordinator._async_update_data()
        self.assertEqual({"balance": self.client.balance, "usage": {}}, data)
        redacted = {
            "balance": {"balance": 7.5, "sessionToken": "**REDACTED**"},
            "usage": {},
        }
        self.assertEqual(
            [f"DEBUG:{coordinator.__name__}:Fetched {redacted}"], logs.output
        )

    async def test_new_session_is_stored(self) -> None:
        self.client.next_token = "new"
        await self.coordinator._async_update_data()
        self.assertEqual(
            {
                CONF_PHONE_NUMBER: "0600000000",
                CONF_SESSION_TOKEN: "new",
                CONF_RELOGIN_BLOCKED: False,
            },
            dict(self.entry.data),
        )

    async def test_new_session_is_stored_when_the_update_fails(self) -> None:
        self.client.next_token = "new"
        self.client.error = SimyoApiError("usage is down")
        with self.assertRaises(UpdateFailed) as cm:
            await self.coordinator._async_update_data()
        self.assertEqual("usage is down", str(cm.exception))
        self.assertEqual("new", self.entry.data[CONF_SESSION_TOKEN])

    async def test_rejected_session_is_forgotten(self) -> None:
        self.client.next_token = None
        self.client.next_relogin_blocked = True
        self.client.error = SimyoAuthError("code required")
        with self.assertRaises(ConfigEntryAuthFailed) as cm:
            await self.coordinator._async_update_data()
        self.assertEqual("code required", str(cm.exception))
        self.assertEqual(
            {
                CONF_PHONE_NUMBER: "0600000000",
                CONF_SESSION_TOKEN: None,
                CONF_RELOGIN_BLOCKED: True,
            },
            dict(self.entry.data),
        )

    async def test_name_has_no_full_phone_number(self) -> None:
        self.assertEqual("Simyo 0000", self.coordinator.name)
