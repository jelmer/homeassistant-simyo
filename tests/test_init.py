"""Tests for setting up a Simyo config entry."""

from __future__ import annotations

import tempfile
import unittest
from types import MappingProxyType
from typing import Any
from unittest.mock import Mock
from uuid import UUID

import aiohttp
from homeassistant.config_entries import SOURCE_USER, ConfigEntries, ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.simyo import ensure_device_id, shorten_title
from custom_components.simyo.api import SimyoClient
from custom_components.simyo.const import CONF_DEVICE_ID, CONF_PHONE_NUMBER, DOMAIN


class SetupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        self.hass = HomeAssistant(config_dir.name)
        self.hass.config_entries = ConfigEntries(self.hass, {})
        self.client = SimyoClient(
            Mock(spec=aiohttp.ClientSession), "0600000000", "secret", "device"
        )

    def add_entry(self, data: dict[str, Any]) -> ConfigEntry:
        entry = ConfigEntry(
            data=data,
            discovery_keys=MappingProxyType({}),
            domain=DOMAIN,
            minor_version=1,
            options={},
            source=SOURCE_USER,
            subentries_data=None,
            title="Simyo 0600000000",
            unique_id="0600000000",
            version=1,
        )
        self.hass.config_entries._entries[entry.entry_id] = entry
        return entry

    async def test_existing(self) -> None:
        entry = self.add_entry(
            {CONF_PHONE_NUMBER: "0600000000", CONF_DEVICE_ID: "device"}
        )
        self.assertEqual("device", ensure_device_id(self.hass, entry))
        self.assertEqual(
            {CONF_PHONE_NUMBER: "0600000000", CONF_DEVICE_ID: "device"},
            dict(entry.data),
        )

    async def test_created_once_for_older_entries(self) -> None:
        entry = self.add_entry({CONF_PHONE_NUMBER: "0600000000"})
        device_id = ensure_device_id(self.hass, entry)
        self.assertEqual(device_id, str(UUID(device_id)))
        self.assertEqual(
            {CONF_PHONE_NUMBER: "0600000000", CONF_DEVICE_ID: device_id},
            dict(entry.data),
        )
        self.assertEqual(device_id, ensure_device_id(self.hass, entry))

    async def test_default_title_is_shortened(self) -> None:
        entry = self.add_entry({CONF_PHONE_NUMBER: "0600000000"})
        shorten_title(self.hass, entry, self.client)
        self.assertEqual("Simyo 0000", entry.title)

    async def test_custom_title_is_kept(self) -> None:
        entry = self.add_entry({CONF_PHONE_NUMBER: "0600000000"})
        self.hass.config_entries.async_update_entry(entry, title="My phone")
        shorten_title(self.hass, entry, self.client)
        self.assertEqual("My phone", entry.title)
