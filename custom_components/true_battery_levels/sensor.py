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
from .entity import TrueBatteryEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    tracker = entry.runtime_data
    async_add_entities(
        [
            LevelSensor(tracker, "true_battery_level"),
            VoltageSensor(tracker, "battery_voltage"),
            ChemistrySensor(tracker, "battery_chemistry"),
            LastReplacedSensor(tracker, "battery_last_replaced"),
        ]
    )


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
