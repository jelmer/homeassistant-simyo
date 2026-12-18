"""Helpers shared by the Simyo tests."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.simyo.const import DOMAIN


def add_entry(hass: HomeAssistant, data: dict[str, Any]) -> ConfigEntry:
    """Register a Simyo config entry with ``hass`` without setting it up."""
    entry = ConfigEntry(
        data=data,
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        minor_version=1,
        options={},
        source=SOURCE_USER,
        subentries_data=None,
        title="Simyo 0600000000",
        unique_id="0600000000",
        version=1,
    )
    hass.config_entries._entries[entry.entry_id] = entry
    return entry
