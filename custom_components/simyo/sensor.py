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
from homeassistant.const import (
    CURRENCY_EURO,
    EntityCategory,
    UnitOfInformation,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import SimyoCoordinator
from .entity import SimyoEntity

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
    data: dict[str, Any],
    list_name: str,
    unit: str,
    today: date,
    fields: tuple[str, ...] = ("insideBundleValue", "outsideBundleValue"),
) -> int | float | None:
    """Return this month's usage in ``unit``, by default inside and outside the bundle."""
    entries = _month_entries(data, list_name, today)
    if entries is None:
        return None
    values = [
        _number(entry[field])
        for entry in entries
        if entry["unitType"] == unit
        for field in fields
    ]
    return sum(values) if values else None


def data_bundle(data: dict[str, Any]) -> dict[str, Any] | None:
    bundle: dict[str, Any] | None = _walk(data, ("balance", "result", "dataBundle"))
    return bundle


def _data_used(data: dict[str, Any], today: date) -> int | float | None:
    bundle = data_bundle(data)
    if bundle is not None:
        # The bundle counts in bytes, sent as decimal strings.
        return int(bundle["used"])
    return _month_usage(data, "dataList", "Bytes", today)


def _data_remaining(data: dict[str, Any], today: date) -> int | None:
    bundle = data_bundle(data)
    if bundle is None or bundle["isInfiniteBundle"]:
        return None
    return int(bundle["total"]) - int(bundle["used"])


def _data_total(data: dict[str, Any], today: date) -> int | None:
    bundle = data_bundle(data)
    if bundle is None or bundle["isInfiniteBundle"]:
        return None
    return int(bundle["total"])


def _data_bundle_end(data: dict[str, Any], today: date) -> datetime | None:
    bundle = data_bundle(data)
    if bundle is None:
        return None
    return datetime.fromisoformat(bundle["endDate"])


def _data_updated(data: dict[str, Any], today: date) -> datetime | None:
    """Return when the figure behind the data used sensor was last updated."""
    bundle = data_bundle(data)
    if bundle is not None:
        return datetime.fromisoformat(bundle["updatedAt"])
    return _timestamp(data, ("usage", "result", "lastUpdatedData"))


def _voice_updated(data: dict[str, Any], today: date) -> datetime | None:
    return _timestamp(data, ("usage", "result", "lastUpdatedVoiceSms"))


def _timestamp(data: dict[str, Any], path: tuple[str, ...]) -> datetime | None:
    value = _walk(data, path)
    if value is None:
        return None
    return datetime.fromisoformat(value)


def _data_out_of_bundle(data: dict[str, Any], today: date) -> int | float | None:
    return _month_usage(data, "dataList", "Bytes", today, ("outsideBundleValue",))


def _voice_out_of_bundle(data: dict[str, Any], today: date) -> int | float | None:
    return _month_usage(data, "voiceSMSList", "Seconds", today, ("outsideBundleValue",))


def _unread_activities(data: dict[str, Any], today: date) -> int | float | None:
    value = _walk(data, ("balance", "result", "unReadActivitiesTotal"))
    if value is None:
        return None
    return _number(value)


def _open_reminders(data: dict[str, Any], today: date) -> int | None:
    """Count the notices the app shows as needing attention, such as an invoice."""
    items = _walk(data, ("balance", "result", "fixMeBarItems"))
    if items is None:
        return None
    return sum(1 for item in items if item["status"] == "ACTIVE")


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
    value_fn: Callable[[dict[str, Any], date], int | float | datetime | None]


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
    SimyoSensorDescription(
        key="data_total",
        translation_key="data_total",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=2,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_data_total,
    ),
    SimyoSensorDescription(
        key="data_bundle_end",
        translation_key="data_bundle_end",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_data_bundle_end,
    ),
    SimyoSensorDescription(
        key="data_out_of_bundle",
        translation_key="data_out_of_bundle",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.MEGABYTES,
        suggested_display_precision=1,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_data_out_of_bundle,
    ),
    SimyoSensorDescription(
        key="voice_out_of_bundle",
        translation_key="voice_out_of_bundle",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_voice_out_of_bundle,
    ),
    SimyoSensorDescription(
        key="unread_activities",
        translation_key="unread_activities",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_unread_activities,
    ),
    SimyoSensorDescription(
        key="open_reminders",
        translation_key="open_reminders",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_open_reminders,
    ),
    SimyoSensorDescription(
        key="data_updated",
        translation_key="data_updated",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_data_updated,
    ),
    SimyoSensorDescription(
        key="voice_updated",
        translation_key="voice_updated",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_voice_updated,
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


class SimyoSensor(SimyoEntity, SensorEntity):
    """A single Simyo sensor."""

    entity_description: SimyoSensorDescription

    @property
    def native_value(self) -> int | float | datetime | None:
        return self.entity_description.value_fn(
            self.coordinator.data, datetime.now(SIMYO_TIMEZONE).date()
        )
