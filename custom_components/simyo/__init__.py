"""The Simyo integration."""

from __future__ import annotations

from uuid import uuid4

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import SimyoClient
from .const import (
    CONF_DEVICE_ID,
    CONF_PHONE_NUMBER,
    CONF_RELOGIN_BLOCKED,
    CONF_SESSION_TOKEN,
    DOMAIN,
)
from .coordinator import SimyoCoordinator

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


def ensure_device_id(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Return the entry's device id, creating one for entries that predate it.

    Simyo remembers a device after two-factor verification, so the id has to
    stay the same across restarts.
    """
    try:
        return entry.data[CONF_DEVICE_ID]
    except KeyError:
        device_id = str(uuid4())
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE_ID: device_id}
    )
    return device_id


def shorten_title(hass: HomeAssistant, entry: ConfigEntry, client: SimyoClient) -> None:
    """Drop the full phone number that older versions put in the entry title.

    Home Assistant includes the title in log messages.
    """
    if entry.title == f"Simyo {client.phone_number}":
        hass.config_entries.async_update_entry(entry, title=client.display_name)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Simyo from a config entry."""
    # A session of our own: the API authenticates by header, and the shared
    # session would keep and replay any cookies Simyo sets.
    session = async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())
    client = SimyoClient(
        session,
        entry.data[CONF_PHONE_NUMBER],
        entry.data[CONF_PASSWORD],
        ensure_device_id(hass, entry),
        entry.data.get(CONF_SESSION_TOKEN),
        relogin_blocked=entry.data.get(CONF_RELOGIN_BLOCKED, False),
    )
    shorten_title(hass, entry, client)
    # No login here: the stored session is tried first, and the first refresh
    # reports a rejected login or an unreachable API.
    coordinator = SimyoCoordinator(hass, client, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
