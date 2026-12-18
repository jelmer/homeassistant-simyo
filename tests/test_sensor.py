"""Tests for the Simyo sensors."""

from __future__ import annotations

import tempfile
import unittest

import aiohttp
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant

from custom_components.simyo import sensor
from custom_components.simyo.api import SimyoClient
from custom_components.simyo.coordinator import SimyoCoordinator
from custom_components.simyo.sensor import SENSORS, SimyoSensor

from .common import add_entry


def warning(described: str, path: str) -> str:
    return (
        f"WARNING:{sensor.__name__}:"
        f"Ignoring {described} at {path} in the Simyo response: expected a number"
    )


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

    async def test_non_numeric_values_are_reported_and_skipped(self) -> None:
        for value, described in (
            (True, "bool"),
            ("7.50 EUR", "str"),
            ({"amount": 7.5}, "dict"),
            ([7.5], "list"),
            (float("nan"), "nan"),
            (float("inf"), "inf"),
        ):
            with self.subTest(value):
                self.coordinator.data = {"balance": {"balance": value}}
                with self.assertLogs(sensor._LOGGER, "WARNING") as logs:
                    self.assertIsNone(self.sensor("balance").native_value)
                self.assertEqual([warning(described, "balance")], logs.output)

    async def test_later_path_is_used_when_an_earlier_one_is_not_a_number(self) -> None:
        self.coordinator.data = {
            "balance": {"balance": {"amount": 7.5}, "creditBalance": {"amount": 2.5}}
        }
        with self.assertLogs(sensor._LOGGER, "WARNING") as logs:
            self.assertEqual(2.5, self.sensor("balance").native_value)
        self.assertEqual([warning("dict", "balance")], logs.output)

    async def test_usage_value(self) -> None:
        self.coordinator.data = {
            "usage": {"result": {"data": {"used": 123, "remaining": "plenty"}}}
        }
        with self.assertNoLogs(sensor._LOGGER, "WARNING"):
            self.assertEqual(123, self.sensor("data_used").native_value)
        with self.assertLogs(sensor._LOGGER, "WARNING") as logs:
            self.assertIsNone(self.sensor("data_remaining").native_value)
        self.assertEqual([warning("str", "result.data.remaining")], logs.output)

    async def test_missing_value_is_not_reported(self) -> None:
        self.coordinator.data = {"balance": {"balance": None}, "usage": {}}
        with self.assertNoLogs(sensor._LOGGER, "WARNING"):
            self.assertIsNone(self.sensor("balance").native_value)
            self.assertIsNone(self.sensor("data_used").native_value)
