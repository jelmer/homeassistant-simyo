"""Tests for the Simyo sensors."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant

from custom_components.simyo.api import SimyoClient
from custom_components.simyo.binary_sensor import BINARY_SENSORS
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

    async def test_device_name_has_no_full_phone_number(self) -> None:
        device_info = self.sensor("balance").device_info
        assert device_info is not None
        self.assertEqual("Simyo 0000", device_info["name"])

    async def test_balance_from_credit_balance(self) -> None:
        self.coordinator.data = {
            "balance": {"creditBalance": {"amount": 0, "currencyType": "EUR"}}
        }
        self.assertEqual(0, self.sensor("balance").native_value)

    async def test_balance_unavailable(self) -> None:
        self.coordinator.data = {"balance": None, "usage": {}}
        self.assertIsNone(self.sensor("balance").native_value)


TODAY = date(2026, 12, 18)
CET = timezone(timedelta(hours=1))


def usage_entry(month: int, unit: str, inside: int, outside: int = 0) -> dict[str, Any]:
    return {
        "year": 2026,
        "month": month,
        "day": None,
        "unitType": unit,
        "insideBundleValue": inside,
        "outsideBundleValue": outside,
        "outsideBundleCostsInclVAT": outside / 100,
    }


def payload() -> dict[str, Any]:
    return {
        "balance": {
            "result": {
                "balance": 0,
                "dataBundle": {
                    "used": "500000000",
                    "total": "16000000000",
                    "autoExtend": False,
                    "isInfiniteBundle": False,
                    "updatedAt": "2026-12-18T01:00:00+01:00",
                    "endDate": "2027-01-01T00:00:00+01:00",
                },
                "unReadActivitiesTotal": 2,
                "fixMeBarItems": [
                    {"templateType": "invoice_reminder", "status": "ACTIVE"},
                    {"templateType": "invoice_reminder", "status": "DONE"},
                ],
            }
        },
        "usage": {
            "result": {
                "voiceSMSList": [
                    usage_entry(11, "Seconds", 6000, 50),
                    usage_entry(12, "Seconds", 2400, 25),
                ],
                "dataList": [
                    usage_entry(11, "Bytes", 12000000000),
                    usage_entry(12, "Bytes", 499000000, 100),
                ],
                "lastUpdatedVoiceSms": "2026-12-12T16:00:00+01:00",
                "lastUpdatedData": "2026-12-17T23:00:00+01:00",
            }
        },
    }


class ValueTests(unittest.TestCase):
    def values(self, data: dict[str, Any]) -> dict[str, int | float | datetime | None]:
        return {d.key: d.value_fn(data, TODAY) for d in SENSORS}

    def test_values(self) -> None:
        self.assertEqual(
            {
                "balance": 0,
                "data_used": 500000000,
                "data_remaining": 15500000000,
                "voice_used": 2425,
                "out_of_bundle_costs": 1.25,
                "data_total": 16000000000,
                "data_bundle_end": datetime(2027, 1, 1, tzinfo=CET),
                "data_out_of_bundle": 100,
                "voice_out_of_bundle": 25,
                "unread_activities": 2,
                "open_reminders": 1,
                "data_updated": datetime(2026, 12, 18, 1, tzinfo=CET),
                "voice_updated": datetime(2026, 12, 12, 16, tzinfo=CET),
            },
            self.values(payload()),
        )

    def test_infinite_bundle(self) -> None:
        data = payload()
        data["balance"]["result"]["dataBundle"]["isInfiniteBundle"] = True
        values = self.values(data)
        self.assertEqual(500000000, values["data_used"])
        self.assertIsNone(values["data_remaining"])
        self.assertIsNone(values["data_total"])

    def test_no_bundle(self) -> None:
        data = payload()
        data["balance"]["result"]["dataBundle"] = None
        values = self.values(data)
        self.assertEqual(499000100, values["data_used"])
        self.assertIsNone(values["data_remaining"])

    def test_balance_unavailable(self) -> None:
        data = payload()
        data["balance"] = None
        self.assertEqual(
            {
                "balance": None,
                "data_used": 499000100,
                "data_remaining": None,
                "voice_used": 2425,
                "out_of_bundle_costs": 1.25,
                "data_total": None,
                "data_bundle_end": None,
                "data_out_of_bundle": 100,
                "voice_out_of_bundle": 25,
                "unread_activities": None,
                "open_reminders": None,
                "data_updated": datetime(2026, 12, 17, 23, tzinfo=CET),
                "voice_updated": datetime(2026, 12, 12, 16, tzinfo=CET),
            },
            self.values(data),
        )

    def test_month_not_covered(self) -> None:
        data = payload()
        for list_name in ("voiceSMSList", "dataList"):
            del data["usage"]["result"][list_name][-1]
        data["balance"]["result"]["dataBundle"] = None
        self.assertEqual(
            {
                "balance": 0,
                "data_used": None,
                "data_remaining": None,
                "voice_used": None,
                "out_of_bundle_costs": None,
                "data_total": None,
                "data_bundle_end": None,
                "data_out_of_bundle": None,
                "voice_out_of_bundle": None,
                "unread_activities": 2,
                "open_reminders": 1,
                "data_updated": datetime(2026, 12, 17, 23, tzinfo=CET),
                "voice_updated": datetime(2026, 12, 12, 16, tzinfo=CET),
            },
            self.values(data),
        )

    def test_empty_usage(self) -> None:
        data = payload()
        data["usage"] = {}
        values = self.values(data)
        self.assertIsNone(values["voice_used"])
        self.assertIsNone(values["out_of_bundle_costs"])

    def test_other_units_are_not_counted_as_voice(self) -> None:
        data = payload()
        data["usage"]["result"]["voiceSMSList"].append(usage_entry(12, "Messages", 7))
        self.assertEqual(2425, self.values(data)["voice_used"])

    def test_malformed_bundle_fails(self) -> None:
        data = payload()
        data["balance"]["result"]["dataBundle"]["used"] = "a lot"
        with self.assertRaises(ValueError):
            self.values(data)

    def test_malformed_usage_fails(self) -> None:
        data = payload()
        data["usage"]["result"]["voiceSMSList"][-1]["insideBundleValue"] = "2400"
        with self.assertRaises(TypeError) as cm:
            self.values(data)
        self.assertEqual("expected a number, got str", str(cm.exception))

    def test_no_reminders(self) -> None:
        data = payload()
        data["balance"]["result"]["fixMeBarItems"] = []
        self.assertEqual(0, self.values(data)["open_reminders"])

    def test_malformed_timestamp_fails(self) -> None:
        data = payload()
        data["usage"]["result"]["lastUpdatedVoiceSms"] = "last week"
        with self.assertRaises(ValueError):
            self.values(data)


class BinaryValueTests(unittest.TestCase):
    def values(self, data: dict[str, Any]) -> dict[str, bool | None]:
        return {d.key: d.value_fn(data) for d in BINARY_SENSORS}

    def test_auto_extend(self) -> None:
        data = payload()
        self.assertEqual({"data_bundle_auto_extend": False}, self.values(data))
        data["balance"]["result"]["dataBundle"]["autoExtend"] = True
        self.assertEqual({"data_bundle_auto_extend": True}, self.values(data))

    def test_no_bundle(self) -> None:
        data = payload()
        data["balance"]["result"]["dataBundle"] = None
        self.assertEqual({"data_bundle_auto_extend": None}, self.values(data))

    def test_balance_unavailable(self) -> None:
        data = payload()
        data["balance"] = None
        self.assertEqual({"data_bundle_auto_extend": None}, self.values(data))

    def test_malformed_value_fails(self) -> None:
        data = payload()
        data["balance"]["result"]["dataBundle"]["autoExtend"] = "yes"
        with self.assertRaises(TypeError) as cm:
            self.values(data)
        self.assertEqual("expected a boolean, got str", str(cm.exception))
