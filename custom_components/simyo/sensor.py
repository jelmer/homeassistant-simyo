"""Sensors for the Simyo integration.

The Simyo payloads are not documented. The fields read here were taken from
the responses for one prepaid account with a data bundle.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CURRENCY_EURO, UnitOfInformation, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SimyoCoordinator

# Simyo reports usage per calendar month in Dutch time.
SIMYO_TIMEZONE = ZoneInfo("Europe/Amsterdam")


def _walk(data: Any, path: tuple[str, ...]) -> Any:
    """Walk ``data`` along ``path``; return None if any step is missing."""
    cur: Any = data
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return None
    return cur


def _first_match(data: Any, candidates: tuple[tuple[str, ...], ...]) -> Any:
    for path in candidates:
        value = _walk(data, path)
        if value is not None:
            return value
    return None


def _number(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"expected a number, got {type(value).__name__}")
    return value


def _balance(data: dict[str, Any], today: date) -> Any:
    return _first_match(
        data.get("balance"),
        (
            ("result", "balance"),
            ("balance",),
            ("result", "creditBalance", "amount"),
            ("creditBalance", "amount"),
            ("result", "credit"),
            ("credit",),
        ),
    )


def _month_entries(
    data: dict[str, Any], list_name: str, today: date
) -> list[dict[str, Any]] | None:
    """Return the entries for this month in one of the usage lists.

    The lists hold one entry per month and unit. None means the list is
    missing or does not cover this month.
    """
    entries = _walk(data, ("usage", "result", list_name))
    if entries is None:
        return None
    found = [
        entry
        for entry in entries
        if (entry["year"], entry["month"], entry["day"])
        == (today.year, today.month, None)
    ]
    return found or None


def _month_usage(
    data: dict[str, Any], list_name: str, unit: str, today: date
) -> int | float | None:
    """Return this month's usage in ``unit``, inside and outside the bundle."""
    entries = _month_entries(data, list_name, today)
    if entries is None:
        return None
    values = [
        _number(entry["insideBundleValue"]) + _number(entry["outsideBundleValue"])
        for entry in entries
        if entry["unitType"] == unit
    ]
    return sum(values) if values else None


def _data_bundle(data: dict[str, Any]) -> dict[str, Any] | None:
    bundle: dict[str, Any] | None = _walk(data, ("balance", "result", "dataBundle"))
    return bundle


def _data_used(data: dict[str, Any], today: date) -> int | float | None:
    bundle = _data_bundle(data)
    if bundle is not None:
        # The bundle counts in bytes, sent as decimal strings.
        return int(bundle["used"])
    return _month_usage(data, "dataList", "Bytes", today)


def _data_remaining(data: dict[str, Any], today: date) -> int | None:
    bundle = _data_bundle(data)
    if bundle is None or bundle["isInfiniteBundle"]:
        return None
    return int(bundle["total"]) - int(bundle["used"])


def _voice_used(data: dict[str, Any], today: date) -> int | float | None:
    return _month_usage(data, "voiceSMSList", "Seconds", today)


def _out_of_bundle_costs(data: dict[str, Any], today: date) -> int | float | None:
    entries = [
        entry
        for list_name in ("voiceSMSList", "dataList")
        for entry in _month_entries(data, list_name, today) or ()
    ]
    if not entries:
        return None
    return sum(_number(entry["outsideBundleCostsInclVAT"]) for entry in entries)


@dataclass(frozen=True, kw_only=True)
class SimyoSensorDescription(SensorEntityDescription):
    """Describes a Simyo sensor and how to extract its value."""

    # Called with everything the coordinator fetched and today's date at Simyo.
    value_fn: Callable[[dict[str, Any], date], int | float | None]


SENSORS: tuple[SimyoSensorDescription, ...] = (
    SimyoSensorDescription(
        key="balance",
        translation_key="balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        state_class=SensorStateClass.TOTAL,
        value_fn=_balance,
    ),
    SimyoSensorDescription(
        key="data_used",
        translation_key="data_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=2,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_data_used,
    ),
    SimyoSensorDescription(
        key="data_remaining",
        translation_key="data_remaining",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=2,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_data_remaining,
    ),
    SimyoSensorDescription(
        key="voice_used",
        translation_key="voice_used",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_voice_used,
    ),
    SimyoSensorDescription(
        key="out_of_bundle_costs",
        translation_key="out_of_bundle_costs",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        state_class=SensorStateClass.TOTAL,
        value_fn=_out_of_bundle_costs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SimyoCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        SimyoSensor(coordinator, entry, description) for description in SENSORS
    )


class SimyoSensor(CoordinatorEntity[SimyoCoordinator], SensorEntity):
    """A single Simyo sensor."""

    entity_description: SimyoSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SimyoCoordinator,
        entry: ConfigEntry,
        description: SimyoSensorDescription,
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

    @property
    def native_value(self) -> int | float | None:
        return self.entity_description.value_fn(
            self.coordinator.data, datetime.now(SIMYO_TIMEZONE).date()
        )
