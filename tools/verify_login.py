"""Check the Simyo login against a real account.

Run from the repository root, in a terminal:

    python3 -m tools.verify_login

Logs in, asks for the verification code if Simyo sends one, fetches the
balance and usage, and checks that the session works on its own, without
another login. Needs Home Assistant installed, as importing the integration
does.

With --session-file the verified session is kept between runs, so that
repeated runs do not each need a new code. That file holds a session token:
keep it private.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiohttp

from custom_components.simyo.api import (
    SimyoApiError,
    SimyoAuthError,
    SimyoClient,
    SimyoMfaRequiredError,
)
from custom_components.simyo.binary_sensor import BINARY_SENSORS
from custom_components.simyo.sensor import SENSORS, SIMYO_TIMEZONE


@dataclass
class SavedSession:
    phone_number: str
    device_id: str
    session_token: str


def load_session(path: Path, phone_number: str) -> SavedSession | None:
    """Return the session saved in ``path``, if it is for ``phone_number``."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    saved = SavedSession(**json.loads(text))
    if saved.phone_number != phone_number:
        return None
    return saved


def save_session(path: Path, saved: SavedSession) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(asdict(saved), f)


async def fetch(client: SimyoClient, read_code: Callable[[], str]) -> dict[str, Any]:
    """Fetch the account data, logging in and verifying a code as needed."""
    try:
        return await client.fetch_all()
    except SimyoMfaRequiredError:
        pass
    await client.verify_code(read_code())
    return await client.fetch_all()


async def fetch_with_session_only(
    session: aiohttp.ClientSession, client: SimyoClient
) -> dict[str, Any]:
    """Fetch again the way a restart would: same session, no login allowed."""
    restored = SimyoClient(
        session,
        client.phone_number,
        "",
        client.device_id,
        client.session_token,
        relogin_blocked=True,
    )
    return await restored.fetch_all()


def sensor_values(data: dict[str, Any]) -> dict[str, Any]:
    """Return what each sensor and binary sensor would report for ``data`` now."""
    today = datetime.now(SIMYO_TIMEZONE).date()
    return {
        **{
            description.key: description.value_fn(data, today)
            for description in SENSORS
        },
        **{
            description.key: description.value_fn(data)
            for description in BINARY_SENSORS
        },
    }


def read_code() -> str:
    return getpass.getpass("Verification code (hidden): ").strip()


async def run(args: argparse.Namespace) -> int:
    phone_number = input("Phone number (06xxxxxxxx): ").strip()
    saved = None
    if args.session_file is not None:
        saved = load_session(args.session_file, phone_number)
    if saved is not None:
        print("Trying the saved session first.")
    password = getpass.getpass("Mijn Simyo password (hidden): ")

    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as session:
        client = SimyoClient(
            session,
            phone_number,
            password,
            saved.device_id if saved else str(uuid4()),
            saved.session_token if saved else None,
        )
        try:
            data = await fetch(client, read_code)
            print("Fetched the balance and usage.")
            await fetch_with_session_only(session, client)
            print("The session works without logging in again.")
        except (SimyoAuthError, SimyoApiError) as err:
            print(f"Failed: {type(err).__name__}: {err}")
            return 1
        finally:
            if args.session_file is not None and client.session_token is not None:
                save_session(
                    args.session_file,
                    SavedSession(phone_number, client.device_id, client.session_token),
                )

    print("Sensor values:")
    for key, value in sensor_values(data).items():
        print(f"  {key}: {'unknown' if value is None else value}")
    if args.show_data:
        print(json.dumps(data, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--session-file",
        type=Path,
        help="keep the verified session in this file between runs",
    )
    parser.add_argument(
        "--show-data",
        action="store_true",
        help="print the fetched payloads, which hold account details",
    )
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("run this in a terminal; it asks for a password and a code")
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
