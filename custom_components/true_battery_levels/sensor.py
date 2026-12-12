"""Sensors: true level, voltage, chemistry, last replaced."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfElectricPotential
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .chemistry import ALL_CHEMISTRIES, CHEM_UNKNOWN
from .detection import CELL_LABELS, SOURCE_LABELS
from .entity import TrueBatteryEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    entities = []
    for tracker in entry.runtime_data.trackers.values():
        entities += [
            LevelSensor(tracker, "true_battery_level"),
            VoltageSensor(tracker, "battery_voltage"),
            ChemistrySensor(tracker, "battery_chemistry"),
            LastReplacedSensor(tracker, "battery_last_replaced"),
            TypeSensor(tracker, "battery_type"),
            QuantitySensor(tracker, "battery_quantity"),
        ]
    async_add_entities(entities)


class LevelSensor(TrueBatteryEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    @property
    def native_value(self) -> float | None:
        return self.tracker.level

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        t = self.tracker
        res = t.resolution
        return {
            "method": t.method,
            "chemistry": t.chemistry,
            "chemistry_source": t.chemistry_source,
            "cell_voltage": t.cell_voltage,
            "battery_type": res.battery_type,
            "battery_type_source": res.type_source,
            "battery_quantity": res.quantity,
            "battery_quantity_source": res.quantity_source,
        }


class VoltageSensor(TrueBatteryEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 2

    @property
    def native_value(self) -> float | None:
        return self.tracker.voltage


class ChemistrySensor(TrueBatteryEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ALL_CHEMISTRIES
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str:
        return self.tracker.chemistry or CHEM_UNKNOWN

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"source": self.tracker.chemistry_source}


class LastReplacedSensor(TrueBatteryEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> datetime | None:
        value = self.tracker.data.get("last_replaced")
        return dt_util.parse_datetime(value) if value else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"source": self.tracker.data.get("replacement_source")}


class TypeSensor(TrueBatteryEntity, SensorEntity):
    """Battery type, e.g. AAA or CR2450. Shows the cell class when the size is unknown."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str | None:
        res = self.tracker.resolution
        if res.battery_type:
            return res.battery_type
        if res.cell:
            return CELL_LABELS[res.cell]
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        res = self.tracker.resolution
        return {
            "source": SOURCE_LABELS.get(res.type_source) if res.type_source else None,
            "size_known": res.battery_type is not None,
        }


class QuantitySensor(TrueBatteryEntity, SensorEntity):
    """Number of batteries."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> int | None:
        return self.tracker.resolution.quantity

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        res = self.tracker.resolution
        attrs: dict[str, Any] = {
            "source": SOURCE_LABELS.get(res.quantity_source) if res.quantity_source else None,
        }
        if res.series and res.quantity and res.series != res.quantity:
            attrs["in_series"] = res.series
        return attrs
