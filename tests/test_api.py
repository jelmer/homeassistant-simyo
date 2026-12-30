"""Tests for the Simyo API client."""

from __future__ import annotations

import unittest
from dataclasses import dataclass
from typing import Any
from unittest.mock import Mock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.simyo import api

BAD_SESSION = {"error": {"code": "caller:badSession", "message": "Sorry"}}


class TimeoutTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = Mock(spec=aiohttp.ClientSession)
        self.session.request.side_effect = TimeoutError
        self.client = api.SimyoClient(self.session, "0600000000", "secret", "device")

    async def test_login(self) -> None:
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.login()
        self.assertEqual("Login timed out", str(cm.exception))
        self.assertEqual(
            api.REQUEST_TIMEOUT, self.session.request.call_args.kwargs["timeout"]
        )

    async def test_get(self) -> None:
        self.client._session_token = "token"
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET v1/overview/prepaid timed out", str(cm.exception))
        self.assertEqual(
            api.REQUEST_TIMEOUT, self.session.request.call_args.kwargs["timeout"]
        )


@dataclass
class Request:
    method: str
    path: str
    session_token: str | None
    body: Any


class ClientTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.answers: list[web.Response] = []
        self.requests: list[Request] = []
        self.headers: list[dict[str, str]] = []

        async def handler(request: web.Request) -> web.Response:
            self.requests.append(
                Request(
                    request.method,
                    request.path,
                    request.headers.get("X-Session-Token"),
                    await request.json() if request.can_read_body else None,
                )
            )
            self.headers.append(dict(request.headers))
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
        self.client = api.SimyoClient(
            self.session, "0600000000", "secret", device_id="device"
        )


class LoginTests(ClientTestCase):
    async def test_success(self) -> None:
        self.answers = [web.json_response({"result": {"sessionToken": "token"}})]
        await self.client.login()
        self.assertEqual("token", self.client._session_token)
        self.assertEqual(
            [
                Request(
                    "POST",
                    "/v1/sessions",
                    None,
                    {"phoneNumber": "0600000000", "password": "secret"},
                )
            ],
            self.requests,
        )

    async def test_identifies_as_the_android_app(self) -> None:
        self.answers = [web.json_response({"sessionToken": "token"})]
        await self.client.login()
        (headers,) = self.headers
        self.assertEqual(
            {
                "X-Client-Token": api.CLIENT_TOKEN,
                "X-Client-Platform": "android",
                "X-Client-Version": "4.31.2",
                "X-Device-ID": "device",
                "User-Agent": "MijnSimyoFT/4.31.2 (Android)",
            },
            {
                name: headers[name]
                for name in (
                    "X-Client-Token",
                    "X-Client-Platform",
                    "X-Client-Version",
                    "X-Device-ID",
                    "User-Agent",
                )
            },
        )

    async def test_non_json_response(self) -> None:
        self.answers = [web.Response(status=502, text="<html>Bad gateway</html>")]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.login()
        self.assertEqual("Login returned invalid JSON (502)", str(cm.exception))

    async def test_auth_failure(self) -> None:
        self.answers = [
            web.json_response({"code": 401, "message": "Unauthorised"}, status=401)
        ]
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.login()
        self.assertEqual("Unauthorised", str(cm.exception))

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

    async def test_invalid_credentials_in_body(self) -> None:
        self.answers = [
            web.json_response(
                {"error": {"code": "caller:invalidCredentials", "message": "Sorry"}}
            )
        ]
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.login()
        self.assertEqual("Authentication failed", str(cm.exception))

    async def test_other_error_in_body(self) -> None:
        self.answers = [web.json_response({"error": {"code": "callee:down"}})]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.login()
        self.assertEqual("Login failed (200)", str(cm.exception))


class FetchTests(ClientTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.client._session_token = "token"

    async def test_balance(self) -> None:
        self.answers = [web.json_response({"creditBalance": {"amount": 7.5}})]
        self.assertEqual(
            {"creditBalance": {"amount": 7.5}}, await self.client.get_balance()
        )
        self.assertEqual(
            [Request("GET", "/v1/overview/prepaid", "token", None)], self.requests
        )

    async def test_usage(self) -> None:
        self.answers = [web.json_response({"result": {"data": {"used": 123}}})]
        self.assertEqual(
            {"result": {"data": {"used": 123}}}, await self.client.get_usage()
        )
        self.assertEqual(
            [Request("POST", "/v2/usage.aggregated", "token", {})], self.requests
        )

    async def test_logs_in_first_without_a_session(self) -> None:
        self.client._session_token = None
        self.answers = [
            web.json_response({"sessionToken": "new"}),
            web.json_response({"balance": 7.5}),
        ]
        self.assertEqual({"balance": 7.5}, await self.client.get_balance())
        self.assertEqual(
            [("/v1/sessions", None), ("/v1/overview/prepaid", "new")],
            [(r.path, r.session_token) for r in self.requests],
        )

    async def test_non_json_response(self) -> None:
        self.answers = [web.Response(status=503, text="<html>Unavailable</html>")]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual(
            "GET v1/overview/prepaid returned invalid JSON (503)", str(cm.exception)
        )

    async def test_error_status(self) -> None:
        self.answers = [web.json_response({"code": 500}, status=500)]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET v1/overview/prepaid failed (500)", str(cm.exception))

    async def test_error_in_body(self) -> None:
        self.answers = [web.json_response({"error": {"code": "callee:down"}})]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_usage()
        self.assertEqual(
            "POST v2/usage.aggregated failed (200)",
            str(cm.exception),
        )


class ReloginTests(ClientTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.client._session_token = "expired"

    async def test_unauthorized_status(self) -> None:
        self.answers = [
            web.Response(status=401, text="<html>Unauthorized</html>"),
            web.json_response({"sessionToken": "new"}),
            web.json_response({"balance": 7.5}),
        ]
        self.assertEqual({"balance": 7.5}, await self.client.get_balance())
        self.assertEqual(
            [
                ("/v1/overview/prepaid", "expired"),
                ("/v1/sessions", None),
                ("/v1/overview/prepaid", "new"),
            ],
            [(r.path, r.session_token) for r in self.requests],
        )

    async def test_forbidden_status(self) -> None:
        self.answers = [
            web.json_response({}, status=403),
            web.json_response({"sessionToken": "new"}),
            web.json_response({"balance": 7.5}),
        ]
        self.assertEqual({"balance": 7.5}, await self.client.get_balance())
        self.assertEqual("new", self.client._session_token)

    async def test_bad_session_in_body(self) -> None:
        self.answers = [
            web.json_response(BAD_SESSION),
            web.json_response({"sessionToken": "new"}),
            web.json_response({"result": {}}),
        ]
        self.assertEqual({"result": {}}, await self.client.get_usage())
        self.assertEqual(
            [
                ("/v2/usage.aggregated", "expired"),
                ("/v1/sessions", None),
                ("/v2/usage.aggregated", "new"),
            ],
            [(r.path, r.session_token) for r in self.requests],
        )

    async def test_gives_up_after_one_attempt(self) -> None:
        self.answers = [
            web.json_response(BAD_SESSION),
            web.json_response({"sessionToken": "new"}),
            web.json_response(BAD_SESSION),
        ]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_usage()
        self.assertEqual("POST v2/usage.aggregated failed (200)", str(cm.exception))

    async def test_non_json_response_after_relogin(self) -> None:
        self.answers = [
            web.Response(status=401, text="<html>Unauthorized</html>"),
            web.json_response({"sessionToken": "new"}),
            web.Response(status=200, text="<html>Maintenance</html>"),
        ]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.get_balance()
        self.assertEqual(
            "GET v1/overview/prepaid returned invalid JSON (200)", str(cm.exception)
        )


class FetchAllTests(ClientTestCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.client._session_token = "token"

    async def test_success(self) -> None:
        self.answers = [
            web.json_response({"balance": 7.5}),
            web.json_response({"result": {"data": {"used": 123}}}),
        ]
        self.assertEqual(
            {"balance": {"balance": 7.5}, "usage": {"result": {"data": {"used": 123}}}},
            await self.client.fetch_all(),
        )

    async def test_usage_survives_missing_balance(self) -> None:
        self.answers = [
            web.json_response({"code": 404, "message": "Not prepaid"}, status=404),
            web.json_response({"result": {"data": {"used": 123}}}),
            web.json_response({"code": 404, "message": "Not prepaid"}, status=404),
            web.json_response({"result": {"data": {"used": 456}}}),
        ]
        failure = "GET v1/overview/prepaid failed (404)"
        details = f"DEBUG:{api.__name__}:{failure}: " + str(
            {"code": 404, "message": "**REDACTED**"}
        )
        message = f"Could not fetch the prepaid balance: {failure}"
        with self.assertLogs(api._LOGGER, "DEBUG") as logs:
            first = await self.client.fetch_all()
            second = await self.client.fetch_all()
        self.assertEqual(
            {"balance": None, "usage": {"result": {"data": {"used": 123}}}}, first
        )
        self.assertEqual(
            {"balance": None, "usage": {"result": {"data": {"used": 456}}}}, second
        )
        self.assertEqual(
            [
                details,
                f"WARNING:{api.__name__}:{message}",
                details,
                f"DEBUG:{api.__name__}:{message}",
            ],
            logs.output,
        )

    async def test_usage_failure_is_reported(self) -> None:
        self.answers = [
            web.json_response({"balance": 7.5}),
            web.json_response({"code": 500}, status=500),
        ]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.fetch_all()
        self.assertEqual("POST v2/usage.aggregated failed (500)", str(cm.exception))

    async def test_rejected_credentials_are_reported(self) -> None:
        self.answers = [
            web.json_response({}, status=401),
            web.json_response({"message": "Wrong password"}, status=401),
        ]
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.fetch_all()
        self.assertEqual("Wrong password", str(cm.exception))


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


class RedactTests(unittest.TestCase):
    def test_known_fields_are_kept(self) -> None:
        data = {
            "result": {
                "balance": 7.5,
                "dataBundle": {"used": "500", "autoExtend": False},
                "fixMeBarItems": [{"status": "ACTIVE"}],
                "lastUpdatedData": None,
            }
        }
        self.assertEqual(data, api.redact(data))

    def test_other_fields_are_redacted(self) -> None:
        data = {
            "result": {
                "sessionToken": "token",
                "customerId": 12345,
                "numbers": ["0600000000"],
                "customer": {"name": "Someone", "isActive": True, "email": None},
            }
        }
        self.assertEqual(
            {
                "result": {
                    "sessionToken": "**REDACTED**",
                    "customerId": "**REDACTED**",
                    "numbers": ["**REDACTED**"],
                    "customer": {
                        "name": "**REDACTED**",
                        "isActive": True,
                        "email": None,
                    },
                }
            },
            api.redact(data),
        )
        self.assertEqual("token", data["result"]["sessionToken"])

    def test_bare_value(self) -> None:
        self.assertEqual("**REDACTED**", api.redact("token"))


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
            self.debug_log("Login failed (500): {'phoneNumber': '**REDACTED**'}"),
            logs.output,
        )

    async def test_verification_failure(self) -> None:
        self.client._challenge_token = "challenge"
        self.answers = [web.json_response({"sessionToken": "token"}, status=500)]
        with (
            self.assertLogs(api._LOGGER, "DEBUG") as logs,
            self.assertRaises(api.SimyoApiError) as cm,
        ):
            await self.client.verify_code("123456")
        self.assertEqual("Verification failed (500)", str(cm.exception))
        self.assertEqual(
            self.debug_log(
                "Verification failed (500): {'sessionToken': '**REDACTED**'}"
            ),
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

    async def test_fetch_failure(self) -> None:
        self.client._session_token = "token"
        self.answers = [web.json_response({"account": "private"}, status=500)]
        with (
            self.assertLogs(api._LOGGER, "DEBUG") as logs,
            self.assertRaises(api.SimyoApiError) as cm,
        ):
            await self.client.get_balance()
        self.assertEqual("GET v1/overview/prepaid failed (500)", str(cm.exception))
        self.assertEqual(
            self.debug_log(
                "GET v1/overview/prepaid failed (500): {'account': '**REDACTED**'}"
            ),
            logs.output,
        )

    async def test_fetch_failure_after_relogin(self) -> None:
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
        self.assertEqual("GET v1/overview/prepaid failed (500)", str(cm.exception))
        self.assertEqual(
            self.debug_log(
                "GET v1/overview/prepaid failed (500): {'account': '**REDACTED**'}"
            ),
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
        self.assertEqual("GET v1/overview/prepaid failed (302)", str(cm.exception))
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
        self.assertEqual("GET v1/overview/prepaid failed (302)", str(cm.exception))
        self.assertEqual(1, len(self.answers))


class RateLimitTests(ClientTestCase):
    def rate_limited(self) -> web.Response:
        return web.Response(status=429, text="Too many requests")

    async def test_login(self) -> None:
        self.answers = [self.rate_limited()]
        with self.assertRaises(api.SimyoRateLimitError) as cm:
            await self.client.login()
        self.assertEqual("Login rate limited", str(cm.exception))

    async def test_get(self) -> None:
        self.client._session_token = "token"
        self.answers = [self.rate_limited()]
        with self.assertRaises(api.SimyoRateLimitError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET v1/overview/prepaid rate limited", str(cm.exception))

    async def test_get_after_relogin(self) -> None:
        self.client._session_token = "expired"
        self.answers = [
            web.json_response({}, status=401),
            web.json_response({"sessionToken": "new"}),
            self.rate_limited(),
        ]
        with self.assertRaises(api.SimyoRateLimitError) as cm:
            await self.client.get_balance()
        self.assertEqual("GET v1/overview/prepaid rate limited", str(cm.exception))

    async def test_fetch_all_stops_at_the_balance(self) -> None:
        self.client._session_token = "token"
        self.answers = [self.rate_limited()]
        with self.assertRaises(api.SimyoRateLimitError) as cm:
            await self.client.fetch_all()
        self.assertEqual("GET v1/overview/prepaid rate limited", str(cm.exception))
        self.assertEqual(1, len(self.requests))


class MfaTests(ClientTestCase):
    def pending(self) -> web.Response:
        return web.json_response(
            {
                "result": {
                    "sessionToken": "challenge",
                    "mfaStatus": "PENDING_VERIFICATION",
                }
            }
        )

    async def start(self) -> None:
        self.answers = [self.pending()]
        with self.assertRaises(api.SimyoMfaRequiredError) as cm:
            await self.client.login()
        self.assertEqual("Verification code required", str(cm.exception))
        self.assertIsNone(self.client._session_token)

    async def test_verified_login_needs_no_code(self) -> None:
        for mfa_status in ("ACTIVE", "DISABLED_BY_CUSTOMER", "VERIFIED"):
            with self.subTest(mfa_status):
                self.answers = [
                    web.json_response(
                        {"sessionToken": "token", "mfaStatus": mfa_status}
                    )
                ]
                await self.client.login()
                self.assertEqual("token", self.client._session_token)

    async def test_unknown_status_is_not_a_session(self) -> None:
        self.answers = [
            web.json_response({"sessionToken": "token", "mfaStatus": "SOMETHING_NEW"})
        ]
        with self.assertRaises(api.SimyoUnexpectedResponseError) as cm:
            await self.client.login()
        self.assertEqual(
            "Login response has unknown mfaStatus 'SOMETHING_NEW'", str(cm.exception)
        )
        self.assertIsNone(self.client._session_token)

    async def test_code_completes_the_login(self) -> None:
        await self.start()
        self.answers = [
            web.json_response({"result": {"token": "verified", "mfaStatus": "ACTIVE"}}),
            web.json_response({"balance": 7.5}),
        ]
        await self.client.verify_code("123456")
        self.assertEqual({"balance": 7.5}, await self.client.get_balance())
        self.assertEqual(
            [
                Request(
                    "POST",
                    "/v1/sessions",
                    None,
                    {"phoneNumber": "0600000000", "password": "secret"},
                ),
                Request(
                    "POST",
                    "/v2/security.verifyOTP",
                    "challenge",
                    {"rememberMe": True, "token": "123456"},
                ),
                Request("GET", "/v1/overview/prepaid", "verified", None),
            ],
            self.requests,
        )

    async def test_challenge_token_is_not_used_for_data(self) -> None:
        await self.start()
        self.answers = [self.pending()]
        with self.assertRaises(api.SimyoMfaRequiredError):
            await self.client.get_balance()
        self.assertEqual(
            [("/v1/sessions", None), ("/v1/sessions", None)],
            [(r.path, r.session_token) for r in self.requests],
        )

    async def test_rejected_code_can_be_retried(self) -> None:
        await self.start()
        self.answers = [
            web.json_response({"error": {"code": "caller:invalidToken"}}),
            web.json_response({"token": "verified"}),
        ]
        with self.assertRaises(api.SimyoInvalidCodeError) as cm:
            await self.client.verify_code("111111")
        self.assertEqual("Verification code rejected", str(cm.exception))
        await self.client.verify_code("222222")
        self.assertEqual("verified", self.client._session_token)
        self.assertEqual(
            ["challenge", "challenge"], [r.session_token for r in self.requests[1:]]
        )

    async def test_malformed_code_is_not_sent(self) -> None:
        await self.start()
        for code in ("abc123", "12345", "1234567", "１２３４５６", ""):
            with self.subTest(code), self.assertRaises(api.SimyoInvalidCodeError) as cm:
                await self.client.verify_code(code)
            self.assertEqual("Verification codes have six digits", str(cm.exception))
        self.assertEqual(1, len(self.requests))

    async def test_expired_challenge(self) -> None:
        for answer in (
            web.json_response(BAD_SESSION),
            web.json_response({"code": 401, "message": "bad session"}, status=401),
        ):
            with self.subTest(answer.status):
                await self.start()
                self.answers = [answer]
                with self.assertRaises(api.SimyoChallengeExpiredError) as cm:
                    await self.client.verify_code("123456")
                self.assertEqual("Verification session expired", str(cm.exception))
                with self.assertRaises(api.SimyoChallengeExpiredError) as cm:
                    await self.client.verify_code("123456")
                self.assertEqual("No login is waiting for a code", str(cm.exception))

    async def test_code_without_login(self) -> None:
        with self.assertRaises(api.SimyoChallengeExpiredError) as cm:
            await self.client.verify_code("123456")
        self.assertEqual("No login is waiting for a code", str(cm.exception))
        self.assertEqual([], self.requests)

    async def test_server_error_keeps_the_challenge(self) -> None:
        await self.start()
        self.answers = [
            web.json_response({"code": 503}, status=503),
            web.json_response({"token": "verified"}),
        ]
        with self.assertRaises(api.SimyoApiError) as cm:
            await self.client.verify_code("123456")
        self.assertEqual("Verification failed (503)", str(cm.exception))
        await self.client.verify_code("123456")
        self.assertEqual("verified", self.client._session_token)

    async def test_rate_limit_keeps_the_challenge(self) -> None:
        await self.start()
        self.answers = [
            web.Response(status=429, text="Too many requests"),
            web.json_response({"token": "verified"}),
        ]
        with self.assertRaises(api.SimyoRateLimitError) as cm:
            await self.client.verify_code("123456")
        self.assertEqual("Verification rate limited", str(cm.exception))
        await self.client.verify_code("123456")
        self.assertEqual("verified", self.client._session_token)


class SessionTokenTests(ClientTestCase):
    async def test_restored_session_is_used_without_login(self) -> None:
        client = api.SimyoClient(
            self.session, "0600000000", "secret", "device", "restored"
        )
        self.answers = [web.json_response({"balance": 7.5})]
        await client.get_balance()
        self.assertEqual(
            [Request("GET", "/v1/overview/prepaid", "restored", None)], self.requests
        )
        self.assertEqual("restored", client.session_token)

    async def test_none_before_login(self) -> None:
        self.assertIsNone(self.client.session_token)

    async def test_none_while_a_code_is_pending(self) -> None:
        self.answers = [
            web.json_response(
                {"sessionToken": "challenge", "mfaStatus": "PENDING_VERIFICATION"}
            )
        ]
        with self.assertRaises(api.SimyoMfaRequiredError):
            await self.client.login()
        self.assertIsNone(self.client.session_token)

    async def test_replacement_from_data_response(self) -> None:
        self.client._session_token = "old"
        self.answers = [
            web.json_response({"result": {"balance": 7.5, "sessionToken": "new"}}),
            web.json_response({}),
        ]
        await self.client.fetch_all()
        self.assertEqual("new", self.client.session_token)
        self.assertEqual(["old", "new"], [r.session_token for r in self.requests])

    async def test_unverified_replacement_is_ignored(self) -> None:
        self.client._session_token = "old"
        self.answers = [
            web.json_response(
                {"sessionToken": "new", "mfaStatus": "PENDING_VERIFICATION"}
            )
        ]
        await self.client.get_balance()
        self.assertEqual("old", self.client.session_token)

    async def test_rejected_session_is_forgotten(self) -> None:
        self.client._session_token = "expired"
        self.answers = [
            web.json_response({}, status=401),
            web.json_response({"message": "Wrong password"}, status=401),
        ]
        with self.assertRaises(api.SimyoAuthError):
            await self.client.get_balance()
        self.assertIsNone(self.client.session_token)


class ReloginBlockTests(ClientTestCase):
    def pending(self) -> web.Response:
        return web.json_response(
            {"sessionToken": "challenge", "mfaStatus": "PENDING_VERIFICATION"}
        )

    async def test_blocked_once_a_code_is_needed(self) -> None:
        self.client._session_token = "expired"
        self.answers = [web.json_response({}, status=401), self.pending()]
        with self.assertRaises(api.SimyoMfaRequiredError):
            await self.client.fetch_all()
        self.assertTrue(self.client.relogin_blocked)
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.fetch_all()
        self.assertEqual("Reauthentication required", str(cm.exception))
        self.assertEqual(
            ["/v1/overview/prepaid", "/v1/sessions"], [r.path for r in self.requests]
        )

    async def test_blocked_once_credentials_are_refused(self) -> None:
        self.answers = [web.json_response({"message": "Wrong password"}, status=401)]
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.fetch_all()
        self.assertEqual("Wrong password", str(cm.exception))
        self.assertTrue(self.client.relogin_blocked)
        with self.assertRaises(api.SimyoAuthError) as cm:
            await self.client.fetch_all()
        self.assertEqual("Reauthentication required", str(cm.exception))
        self.assertEqual(1, len(self.requests))

    async def test_not_blocked_by_an_unreachable_api(self) -> None:
        self.answers = [
            web.json_response({"code": 503}, status=503),
            web.json_response({"sessionToken": "new"}),
            web.json_response({"balance": 7.5}),
            web.json_response({}),
        ]
        with self.assertRaises(api.SimyoApiError):
            await self.client.get_balance()
        self.assertFalse(self.client.relogin_blocked)
        await self.client.fetch_all()
        self.assertEqual("new", self.client.session_token)

    async def test_not_blocked_by_a_successful_relogin(self) -> None:
        self.client._session_token = "expired"
        self.answers = [
            web.json_response({}, status=401),
            web.json_response({"sessionToken": "new"}),
            web.json_response({"balance": 7.5}),
            web.json_response({}),
        ]
        await self.client.fetch_all()
        self.assertFalse(self.client.relogin_blocked)

    async def test_restored_block_prevents_login(self) -> None:
        client = api.SimyoClient(
            self.session, "0600000000", "secret", "device", relogin_blocked=True
        )
        with self.assertRaises(api.SimyoAuthError) as cm:
            await client.fetch_all()
        self.assertEqual("Reauthentication required", str(cm.exception))
        self.assertEqual([], self.requests)

    async def test_restored_block_still_allows_the_stored_session(self) -> None:
        client = api.SimyoClient(
            self.session,
            "0600000000",
            "secret",
            "device",
            "token",
            relogin_blocked=True,
        )
        self.answers = [web.json_response({"balance": 7.5}), web.json_response({})]
        await client.fetch_all()
        self.assertEqual(["token", "token"], [r.session_token for r in self.requests])

    async def test_cleared_by_a_login_from_the_user(self) -> None:
        client = api.SimyoClient(
            self.session, "0600000000", "secret", "device", relogin_blocked=True
        )
        self.answers = [web.json_response({"sessionToken": "new"})]
        await client.login()
        self.assertFalse(client.relogin_blocked)

    async def test_cleared_by_a_verified_code(self) -> None:
        client = api.SimyoClient(
            self.session, "0600000000", "secret", "device", relogin_blocked=True
        )
        self.answers = [self.pending(), web.json_response({"token": "verified"})]
        with self.assertRaises(api.SimyoMfaRequiredError):
            await client.login()
        self.assertTrue(client.relogin_blocked)
        await client.verify_code("123456")
        self.assertFalse(client.relogin_blocked)
