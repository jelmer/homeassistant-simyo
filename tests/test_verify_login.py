"""Tests for the login check script."""

from __future__ import annotations

import json
import stat
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from aiohttp import web

from custom_components.simyo import api
from tools.verify_login import (
    SavedSession,
    fetch,
    fetch_with_session_only,
    load_session,
    save_session,
    sensor_values,
)

from .test_api import ClientTestCase


def no_code() -> str:
    raise AssertionError("no verification code should be needed")


class FetchTests(ClientTestCase):
    async def test_without_code(self) -> None:
        self.answers = [
            web.json_response({"sessionToken": "token"}),
            web.json_response({"balance": 7.5}),
            web.json_response({}),
        ]
        self.assertEqual(
            {"balance": {"balance": 7.5}, "usage": {}},
            await fetch(self.client, no_code),
        )

    async def test_with_code(self) -> None:
        self.answers = [
            web.json_response(
                {"sessionToken": "challenge", "mfaStatus": "PENDING_VERIFICATION"}
            ),
            web.json_response({"token": "verified"}),
            web.json_response({"balance": 7.5}),
            web.json_response({}),
        ]
        self.assertEqual(
            {"balance": {"balance": 7.5}, "usage": {}},
            await fetch(self.client, lambda: "123456"),
        )
        self.assertEqual(
            [
                ("/v1/sessions", None),
                ("/v2/security.verifyOTP", "challenge"),
                ("/v1/overview/prepaid", "verified"),
                ("/v2/usage.aggregated", "verified"),
            ],
            [(r.path, r.session_token) for r in self.requests],
        )

    async def test_session_only(self) -> None:
        self.client._session_token = "token"
        self.answers = [web.json_response({"balance": 7.5}), web.json_response({})]
        self.assertEqual(
            {"balance": {"balance": 7.5}, "usage": {}},
            await fetch_with_session_only(self.session, self.client),
        )
        self.assertEqual(["token", "token"], [r.session_token for r in self.requests])

    async def test_session_only_does_not_log_in(self) -> None:
        self.client._session_token = "expired"
        self.answers = [web.json_response({}, status=401)]
        with self.assertRaises(api.SimyoAuthError) as cm:
            await fetch_with_session_only(self.session, self.client)
        self.assertEqual("Reauthentication required", str(cm.exception))
        self.assertEqual(["/v1/overview/prepaid"], [r.path for r in self.requests])


class SensorValuesTests(unittest.TestCase):
    def test_values(self) -> None:
        self.assertEqual(
            {
                "balance": 7.5,
                "data_used": 100,
                "data_remaining": 900,
                "voice_used": None,
                "out_of_bundle_costs": None,
                "data_total": 1000,
                "data_bundle_end": datetime(2027, 1, 1, tzinfo=UTC),
                "data_out_of_bundle": None,
                "voice_out_of_bundle": None,
                "unread_activities": None,
                "open_reminders": None,
                "data_updated": datetime(2026, 12, 18, 1, tzinfo=UTC),
                "voice_updated": None,
                "data_bundle_auto_extend": True,
            },
            sensor_values(
                {
                    "balance": {
                        "result": {
                            "balance": 7.5,
                            "dataBundle": {
                                "used": "100",
                                "total": "1000",
                                "isInfiniteBundle": False,
                                "autoExtend": True,
                                "updatedAt": "2026-12-18T01:00:00+00:00",
                                "endDate": "2027-01-01T00:00:00+00:00",
                            },
                        }
                    },
                    "usage": {},
                }
            ),
        )

    def test_missing_balance(self) -> None:
        self.assertIsNone(sensor_values({"balance": None, "usage": {}})["balance"])


class SavedSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "session.json"
        self.saved = SavedSession("0600000000", "device", "token")

    def test_round_trip(self) -> None:
        save_session(self.path, self.saved)
        self.assertEqual(self.saved, load_session(self.path, "0600000000"))
        self.assertEqual(0o600, stat.S_IMODE(self.path.stat().st_mode))

    def test_other_account(self) -> None:
        save_session(self.path, self.saved)
        self.assertIsNone(load_session(self.path, "0611111111"))

    def test_missing_file(self) -> None:
        self.assertIsNone(load_session(self.path, "0600000000"))

    def test_malformed_file(self) -> None:
        self.path.write_text("not json", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            load_session(self.path, "0600000000")
