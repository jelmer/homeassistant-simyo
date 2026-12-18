"""Tests for the Simyo sensors."""

from __future__ import annotations

import tempfile
import unittest

import aiohttp
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant

from custom_components.simyo.api import SimyoClient
from custom_components.simyo.coordinator import SimyoCoordinator
from custom_components.simyo.sensor import SENSORS, SimyoSensor

from .common import add_entry


class SensorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        hass = HomeAssistant(config_dir.name)
        hass.config_entries = ConfigEntries(hass, {})
        session = aiohttp.ClientSession()
        self.addAsyncCleanup(session.close)
        self.entry = add_entry(hass, {})
        self.coordinator = SimyoCoordinator(
            hass, SimyoClient(session, "0600000000", "secret", "device"), self.entry
        )

    def sensor(self, key: str) -> SimyoSensor:
        (description,) = (d for d in SENSORS if d.key == key)
        return SimyoSensor(self.coordinator, self.entry, description)

    async def test_balance(self) -> None:
        self.coordinator.data = {
            "balance": {"result": {"balance": 7.5, "iban": "NL00BANK0123456789"}}
        }
        sensor = self.sensor("balance")
        self.assertEqual(7.5, sensor.native_value)
        self.assertIsNone(sensor.extra_state_attributes)

    async def test_balance_from_credit_balance(self) -> None:
        self.coordinator.data = {
            "balance": {"creditBalance": {"amount": 0, "currencyType": "EUR"}}
        }
        self.assertEqual(0, self.sensor("balance").native_value)

    async def test_balance_unavailable(self) -> None:
        self.coordinator.data = {"balance": None, "usage": {}}
        self.assertIsNone(self.sensor("balance").native_value)
