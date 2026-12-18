"""Binary sensors for the Simyo integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import SimyoCoordinator
from .entity import SimyoEntity
from .sensor import data_bundle


def _auto_extend(data: dict[str, Any]) -> bool | None:
    bundle = data_bundle(data)
    if bundle is None:
        return None
    value = bundle["autoExtend"]
    if not isinstance(value, bool):
        raise TypeError(f"expected a boolean, got {type(value).__name__}")
    return value


@dataclass(frozen=True, kw_only=True)
class SimyoBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Simyo binary sensor and how to extract its value."""

    value_fn: Callable[[dict[str, Any]], bool | None]


BINARY_SENSORS: tuple[SimyoBinarySensorDescription, ...] = (
    SimyoBinarySensorDescription(
        key="data_bundle_auto_extend",
        translation_key="data_bundle_auto_extend",
        value_fn=_auto_extend,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SimyoCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        SimyoBinarySensor(coordinator, entry, description)
        for description in BINARY_SENSORS
    )


class SimyoBinarySensor(SimyoEntity, BinarySensorEntity):
    """A single Simyo binary sensor."""

    entity_description: SimyoBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.coordinator.data)
