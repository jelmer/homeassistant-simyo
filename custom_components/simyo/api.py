"""Async client for the Simyo (mijn.simyo.nl) app API.

The Android app talks to ``https://appapi.simyo.nl/webapi/api``. Login takes a
phone number and password and returns a session token, which is then sent on
subsequent calls in the ``X-Session-Token`` header.

With two-factor authentication enabled, the token from login only allows
submitting the code Simyo sent. Verifying the code returns the real session
token.

Endpoints under ``v1`` report failures through the HTTP status. Endpoints
under ``v2`` answer 200 and put an ``error`` object in the body instead.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import aiohttp

from .const import (
    API_BASE,
    CLIENT_PLATFORM,
    CLIENT_TOKEN,
    CLIENT_VERSION,
    USER_AGENT,
)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)

_LOGGER = logging.getLogger(__name__)

_BAD_CREDENTIALS = ("caller:invalidCredentials", "invalid credentials")
_BAD_SESSION = (
    "caller:badSession",
    "caller:missingSessionToken",
    "bad session",
    "missing sessionToken",
)

_MFA_PENDING = "PENDING_VERIFICATION"
_MFA_VERIFIED = (None, "ACTIVE", "DISABLED_BY_CUSTOMER", "VERIFIED")

_REDACTED = "**REDACTED**"
# The payloads are undocumented, so only fields known to be harmless are logged.
_LOGGABLE_FIELDS = frozenset(
    {
        "amount",
        "balance",
        "code",
        "credit",
        "currencyType",
        "day",
        "endDate",
        "insideBundleValue",
        "lastUpdatedData",
        "lastUpdatedVoiceSms",
        "mfaStatus",
        "month",
        "outsideBundleCostsInclVAT",
        "outsideBundleValue",
        "status",
        "templateType",
        "total",
        "unReadActivitiesTotal",
        "unitType",
        "updatedAt",
        "used",
        "year",
    }
)


class SimyoAuthError(Exception):
    """Raised when the credentials are rejected."""


class SimyoMfaRequiredError(SimyoAuthError):
    """Raised when a login has to be completed with a verification code."""


class SimyoInvalidCodeError(SimyoAuthError):
    """Raised when a verification code is rejected."""


class SimyoChallengeExpiredError(SimyoAuthError):
    """Raised when there is no login left to verify a code against."""


class SimyoApiError(Exception):
    """Raised on any other API failure."""


class SimyoClientOutdatedError(SimyoApiError):
    """Raised when Simyo no longer accepts the client version we report."""


class SimyoUnexpectedResponseError(SimyoApiError):
    """Raised when a response is not in the shape we know how to read."""


class SimyoRateLimitError(SimyoApiError):
    """Raised when Simyo answers with HTTP 429."""


def _parse_json(body: bytes, action: str, status: int) -> Any:
    if not body.strip():
        return None
    try:
        return json.loads(body)
    except ValueError as err:
        raise SimyoUnexpectedResponseError(
            f"{action} returned invalid JSON ({status})"
        ) from err


def redact(data: Any, field: str | None = None) -> Any:
    """Return a copy of a payload that is safe to log.

    Keeps the structure, booleans and nulls, and hides every other value
    unless its field is known to be harmless.
    """
    if isinstance(data, dict):
        return {key: redact(value, key) for key, value in data.items()}
    if isinstance(data, list):
        return [redact(item, field) for item in data]
    if data is None or isinstance(data, bool) or field in _LOGGABLE_FIELDS:
        return data
    return _REDACTED


def _error(data: Any) -> dict[str, Any] | None:
    """Return the ``error`` object of a response body, if it has one."""
    if not isinstance(data, dict):
        return None
    error = data.get("error")
    return error if isinstance(error, dict) else None


def _has_error(data: Any, markers: tuple[str, ...]) -> bool:
    error = _error(data)
    if error is None:
        return False
    return error.get("code") in markers or error.get("message") in markers


def _result(data: Any) -> Any:
    """Unwrap the ``result`` envelope that some endpoints use."""
    if isinstance(data, dict) and "result" in data:
        return data["result"]
    return data


class SimyoClient:
    """Minimal Simyo app-API client."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        phone_number: str,
        password: str,
        device_id: str,
        session_token: str | None = None,
        *,
        relogin_blocked: bool = False,
    ) -> None:
        self._session = session
        self._phone_number = phone_number
        self._password = password
        self._device_id = device_id
        self._session_token = session_token
        self._challenge_token: str | None = None
        self._relogin_blocked = relogin_blocked
        self._balance_failed = False

    @property
    def phone_number(self) -> str:
        return self._phone_number

    @property
    def display_name(self) -> str:
        """A name that tells numbers apart without giving the number away."""
        return f"Simyo {self._phone_number[-4:]}"

    @property
    def device_id(self) -> str:
        return self._device_id

    @property
    def session_token(self) -> str | None:
        """The token of the verified session, if there is one.

        Worth keeping across restarts: a new login may need a new
        verification code.
        """
        return self._session_token

    @property
    def relogin_blocked(self) -> bool:
        """Whether logging in is left to the user until login() succeeds.

        Set once an automatic login is refused or needs a verification code:
        trying again would only have Simyo send more codes. Worth keeping
        across restarts for the same reason.
        """
        return self._relogin_blocked

    def _headers(self, token: str | None) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "X-Client-Token": CLIENT_TOKEN,
            "X-Client-Platform": CLIENT_PLATFORM,
            "X-Client-Version": CLIENT_VERSION,
            "X-Device-ID": self._device_id,
        }
        if token:
            headers["X-Session-Token"] = token
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        action: str,
        *,
        payload: Any = None,
        token: str | None = None,
    ) -> tuple[int, bytes]:
        """Send a request and return the status and the undecoded body."""
        try:
            async with self._session.request(
                method,
                f"{API_BASE}/{path}",
                json=payload,
                headers=self._headers(token),
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            ) as resp:
                if resp.status == 429:
                    raise SimyoRateLimitError(f"{action} rate limited")
                return resp.status, await resp.read()
        except TimeoutError as err:
            raise SimyoApiError(f"{action} timed out") from err
        except aiohttp.ClientError as err:
            raise SimyoApiError(f"{action} transport error: {err}") from err

    async def login(self) -> None:
        """Authenticate and store the session token.

        Raises SimyoMfaRequiredError if Simyo sent a verification code, which
        then has to be passed to verify_code().
        """
        self._session_token = None
        self._challenge_token = None
        status, body = await self._request(
            "POST",
            "v1/sessions",
            "Login",
            payload={"phoneNumber": self._phone_number, "password": self._password},
        )
        if status == 401 or status == 403:
            raise SimyoAuthError(self._auth_error_message(body))
        if status == 426:
            raise SimyoClientOutdatedError("Login requires a newer client")
        data = _parse_json(body, "Login", status)
        if _has_error(data, _BAD_CREDENTIALS):
            raise SimyoAuthError("Authentication failed")
        if status >= 300 or _error(data) is not None:
            _LOGGER.debug("Login failed (%s): %s", status, redact(data))
            raise SimyoApiError(f"Login failed ({status})")
        self._accept_session(data, "Login")

    async def verify_code(self, code: str) -> None:
        """Complete a login with the verification code Simyo sent."""
        if not self._challenge_token:
            raise SimyoChallengeExpiredError("No login is waiting for a code")
        if len(code) != 6 or not code.isascii() or not code.isdigit():
            raise SimyoInvalidCodeError("Verification codes have six digits")
        status, body = await self._request(
            "POST",
            "v2/security.verifyOTP",
            "Verification",
            # rememberMe makes Simyo skip the code for this device id next time.
            payload={"rememberMe": True, "token": code},
            token=self._challenge_token,
        )
        if status == 401 or status == 403:
            self._challenge_token = None
            raise SimyoChallengeExpiredError("Verification session expired")
        data = _parse_json(body, "Verification", status)
        if _has_error(data, _BAD_SESSION):
            self._challenge_token = None
            raise SimyoChallengeExpiredError("Verification session expired")
        if status == 400 or _error(data) is not None:
            raise SimyoInvalidCodeError("Verification code rejected")
        if status >= 300:
            _LOGGER.debug("Verification failed (%s): %s", status, redact(data))
            raise SimyoApiError(f"Verification failed ({status})")
        self._accept_session(data, "Verification")

    def _accept_session(self, data: Any, action: str) -> None:
        token = self._extract_session_token(data)
        if not token:
            # Only the keys: an unrecognised field may hold the token.
            _LOGGER.debug(
                "%s response missing session token; fields: %s",
                action,
                sorted(data) if isinstance(data, dict) else type(data).__name__,
            )
            raise SimyoUnexpectedResponseError(
                f"{action} response missing session token"
            )
        mfa_status = _result(data).get("mfaStatus")
        if mfa_status == _MFA_PENDING:
            self._challenge_token = token
            raise SimyoMfaRequiredError("Verification code required")
        if mfa_status not in _MFA_VERIFIED:
            # Never use a token as a session without knowing what it allows.
            raise SimyoUnexpectedResponseError(
                f"{action} response has unknown mfaStatus {mfa_status!r}"
            )
        self._session_token = token
        self._challenge_token = None
        self._relogin_blocked = False

    async def _relogin(self) -> None:
        """Log in without a user around to enter a verification code."""
        if self._relogin_blocked:
            raise SimyoAuthError("Reauthentication required")
        try:
            await self.login()
        except SimyoAuthError:
            self._relogin_blocked = True
            raise

    @staticmethod
    def _auth_error_message(body: bytes) -> str:
        default = "Authentication failed"
        try:
            data = json.loads(body)
        except ValueError:
            return default
        if not isinstance(data, dict):
            return default
        return data.get("message", default)

    @staticmethod
    def _extract_session_token(data: Any) -> str | None:
        result = _result(data)
        if not isinstance(result, dict):
            return None
        for key in ("sessionToken", "session_token", "token"):
            if key in result and isinstance(result[key], str):
                return result[key]
        return None

    async def _fetch(self, method: str, path: str, payload: Any = None) -> Any:
        if not self._session_token:
            await self._relogin()
        action = f"{method} {path}"
        status, data = await self._fetch_once(method, path, action, payload)
        if status == 401 or status == 403 or _has_error(data, _BAD_SESSION):
            self._session_token = None
            await self._relogin()
            status, data = await self._fetch_once(method, path, action, payload)
        if status >= 300 or _error(data) is not None:
            _LOGGER.debug("%s failed (%s): %s", action, status, redact(data))
            raise SimyoApiError(f"{action} failed ({status})")
        self._adopt_replacement_token(data)
        return data

    def _adopt_replacement_token(self, data: Any) -> None:
        """Switch to the session token a data response hands out, if any."""
        result = _result(data)
        if not isinstance(result, dict):
            return
        token = result.get("sessionToken")
        if not isinstance(token, str) or not token:
            return
        if result.get("mfaStatus") not in _MFA_VERIFIED:
            return
        self._session_token = token

    async def _fetch_once(
        self, method: str, path: str, action: str, payload: Any
    ) -> tuple[int, Any]:
        status, body = await self._request(
            method, path, action, payload=payload, token=self._session_token
        )
        if status == 401 or status == 403:
            return status, None
        return status, _parse_json(body, action, status)

    async def get_balance(self) -> Any:
        """Return the raw response from the prepaid overview endpoint."""
        return await self._fetch("GET", "v1/overview/prepaid")

    async def get_usage(self) -> Any:
        """Return the raw response from the aggregated usage endpoint."""
        return await self._fetch("POST", "v2/usage.aggregated", {})

    async def _get_balance_if_available(self) -> Any:
        """Return the prepaid overview, or None if Simyo will not provide it.

        The overview only exists for prepaid numbers, so failing to get it
        must not take the usage sensors down with it.
        """
        try:
            balance = await self.get_balance()
        except (SimyoAuthError, SimyoRateLimitError):
            raise
        except SimyoApiError as err:
            _LOGGER.log(
                logging.DEBUG if self._balance_failed else logging.WARNING,
                "Could not fetch the prepaid balance: %s",
                err,
            )
            self._balance_failed = True
            return None
        self._balance_failed = False
        return balance

    async def fetch_all(self) -> dict[str, Any]:
        """Fetch every supported endpoint and return them by name."""
        return {
            "balance": await self._get_balance_if_available(),
            "usage": await self.get_usage(),
        }
