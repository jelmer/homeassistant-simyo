"""Tests for the Simyo API client."""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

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


class ClientTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.answers: list[web.Response] = []

        async def handler(request: web.Request) -> web.Response:
            return self.answers.pop(0)

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        api_base = patch.object(api, "API_BASE", str(self.server.make_url("")))
        api_base.start()
        self.addCleanup(api_base.stop)
        self.session = aiohttp.ClientSession()
        self.addAsyncCleanup(self.session.close)
        self.client = api.SimyoClient(self.session, "0600000000", "secret")


class LoginTests(ClientTestCase):
    async def test_success(self) -> None:
        self.answers = [web.json_response({"result": {"sessionToken": "token"}})]
        await self.client.login()
        self.assertEqual("token", self.client._session_token)

    async def test_non_json_response(self) -> None:
        self.answers = [web.Response(status=502, text="<html>Bad gateway</html>")]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.login()
        self.assertEqual("Login returned invalid JSON (502)", str(cm.exception))

    async def test_non_json_auth_failure(self) -> None:
        self.answers = [web.Response(status=401, text="<html>Unauthorized</html>")]
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.login()
        self.assertEqual("Authentication failed", str(cm.exception))

    async def test_non_object_auth_failure(self) -> None:
        self.answers = [web.json_response(["denied"], status=403)]
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.login()
        self.assertEqual("Authentication failed", str(cm.exception))


class GetTests(ClientTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.client._session_token = "token"

    async def test_success(self) -> None:
        self.answers = [web.json_response({"result": {"balance": 7.5}})]
        self.assertEqual({"result": {"balance": 7.5}}, await self.client.get_balance())

    async def test_non_json_response(self) -> None:
        self.answers = [web.Response(status=503, text="<html>Unavailable</html>")]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET balance returned invalid JSON (503)", str(cm.exception))

    async def test_non_json_response_after_relogin(self) -> None:
        self.answers = [
            web.Response(status=401, text="<html>Unauthorized</html>"),
            web.json_response({"sessionToken": "new"}),
            web.Response(status=200, text="<html>Maintenance</html>"),
        ]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET balance returned invalid JSON (200)", str(cm.exception))


class LoginErrorClassTests(ClientTestCase):
    async def test_client_outdated(self) -> None:
        self.answers = [web.json_response({}, status=426)]
        with self.assertRaises(api.SimyoClientOutdatedError) as cm:
            await self.client.login()
        self.assertEqual("Login requires a newer client", str(cm.exception))

    async def test_invalid_json(self) -> None:
        self.answers = [web.Response(text="<html>Maintenance</html>")]
        with self.assertRaises(api.SimyoUnexpectedResponseError) as cm:
            await self.client.login()
        self.assertEqual("Login returned invalid JSON (200)", str(cm.exception))

    async def test_missing_session_token(self) -> None:
        self.answers = [web.json_response({"result": {}})]
        with self.assertRaises(api.SimyoUnexpectedResponseError) as cm:
            await self.client.login()
        self.assertEqual("Login response missing session token", str(cm.exception))


class ErrorMessageTests(ClientTestCase):
    def debug_log(self, message: str) -> list[str]:
        return [f"DEBUG:{api.__name__}:{message}"]

    async def test_login_failure(self) -> None:
        self.answers = [web.json_response({"phoneNumber": "0600000000"}, status=500)]
        with (
            self.assertLogs(api._LOGGER, "DEBUG") as logs,
            self.assertRaises(api.SimyoApiError) as cm,
        ):
            await self.client.login()
        self.assertEqual("Login failed (500)", str(cm.exception))
        self.assertEqual(
            self.debug_log("Login failed (500): {'phoneNumber': '0600000000'}"),
            logs.output,
        )

    async def test_login_without_session_token(self) -> None:
        self.answers = [web.json_response({"accessToken": "secret-token"})]
        with (
            self.assertLogs(api._LOGGER, "DEBUG") as logs,
            self.assertRaises(api.SimyoApiError) as cm,
        ):
            await self.client.login()
        self.assertEqual("Login response missing session token", str(cm.exception))
        self.assertEqual(
            self.debug_log(
                "Login response missing session token; fields: ['accessToken']"
            ),
            logs.output,
        )

    async def test_get_failure(self) -> None:
        self.client._session_token = "token"
        self.answers = [web.json_response({"account": "private"}, status=500)]
        with (
            self.assertLogs(api._LOGGER, "DEBUG") as logs,
            self.assertRaises(api.SimyoApiError) as cm,
        ):
            await self.client.get_balance()
        self.assertEqual("GET balance failed (500)", str(cm.exception))
        self.assertEqual(
            self.debug_log("GET balance failed (500): {'account': 'private'}"),
            logs.output,
        )

    async def test_get_failure_after_relogin(self) -> None:
        self.client._session_token = "expired"
        self.answers = [
            web.json_response({}, status=401),
            web.json_response({"sessionToken": "new"}),
            web.json_response({"account": "private"}, status=500),
        ]
        with (
            self.assertLogs(api._LOGGER, "DEBUG") as logs,
            self.assertRaises(api.SimyoApiError) as cm,
        ):
            await self.client.get_balance()
        self.assertEqual("GET balance failed (500)", str(cm.exception))
        self.assertEqual(
            self.debug_log("GET balance failed (500): {'account': 'private'}"),
            logs.output,
        )


class RedirectTests(ClientTestCase):
    def redirect(self) -> web.Response:
        return web.json_response({}, status=302, headers={"Location": "/elsewhere"})

    async def test_login(self) -> None:
        self.answers = [self.redirect(), web.json_response({"sessionToken": "token"})]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.login()
        self.assertEqual("Login failed (302)", str(cm.exception))
        self.assertEqual(1, len(self.answers))

    async def test_get(self) -> None:
        self.client._session_token = "token"
        self.answers = [self.redirect(), web.json_response({"balance": 7.5})]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET balance failed (302)", str(cm.exception))
        self.assertEqual(1, len(self.answers))

    async def test_get_after_relogin(self) -> None:
        self.client._session_token = "expired"
        self.answers = [
            web.json_response({}, status=401),
            web.json_response({"sessionToken": "new"}),
            self.redirect(),
            web.json_response({"balance": 7.5}),
        ]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET balance failed (302)", str(cm.exception))
        self.assertEqual(1, len(self.answers))


class ReloginTests(ClientTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.client._session_token = "expired"

    async def check_relogin(self, status: int) -> None:
        self.answers = [
            web.json_response({}, status=status),
            web.json_response({"sessionToken": "new"}),
            web.json_response({"balance": 7.5}),
        ]
        self.assertEqual({"balance": 7.5}, await self.client.get_balance())
        self.assertEqual("new", self.client._session_token)

    async def test_unauthorized(self) -> None:
        await self.check_relogin(401)

    async def test_forbidden(self) -> None:
        await self.check_relogin(403)
