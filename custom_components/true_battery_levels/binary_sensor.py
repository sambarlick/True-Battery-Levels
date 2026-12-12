"""Binary sensors: battery low, not responding."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import TrueBatteryEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    entities = []
    for tracker in entry.runtime_data.trackers.values():
        entities += [
            LowBinarySensor(tracker, "battery_low"),
            NotRespondingBinarySensor(tracker, "not_responding"),
        ]
    async_add_entities(entities)


class LowBinarySensor(TrueBatteryEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.BATTERY

    @property
    def is_on(self) -> bool | None:
        return self.tracker.low if self.tracker.level is not None else None


class NotRespondingBinarySensor(TrueBatteryEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        return self.tracker.silent

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        t = self.tracker
        return {
            "last_seen": t.data.get("last_seen"),
            "threshold_hours": round(t.silence_threshold.total_seconds() / 3600, 1),
            "learned_gaps": len(t.data.get("gaps", [])),
        }
