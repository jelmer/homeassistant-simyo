"""Base class for the Simyo entities."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SimyoCoordinator


class SimyoEntity(CoordinatorEntity[SimyoCoordinator]):
    """An entity of the device that stands for one Simyo number."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SimyoCoordinator,
        entry: ConfigEntry,
        description: EntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        phone_number = coordinator.client.phone_number
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Simyo {phone_number}",
            manufacturer="Simyo",
        )
