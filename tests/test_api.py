"""Tests for the Simyo API client."""

from __future__ import annotations

import unittest
from unittest.mock import Mock

import aiohttp

from custom_components.simyo import api


class TimeoutTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = Mock(spec=aiohttp.ClientSession)
        self.session.post.side_effect = TimeoutError
        self.session.get.side_effect = TimeoutError
        self.client = api.SimyoClient(self.session, "0600000000", "secret")

    async def test_login(self) -> None:
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.login()
        self.assertEqual("Login timed out", str(cm.exception))
        self.assertEqual(
            api.REQUEST_TIMEOUT, self.session.post.call_args.kwargs["timeout"]
        )

    async def test_get(self) -> None:
        self.client._session_token = "token"
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET balance timed out", str(cm.exception))
        self.assertEqual(
            api.REQUEST_TIMEOUT, self.session.get.call_args.kwargs["timeout"]
        )
