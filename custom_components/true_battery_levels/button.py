"""Battery replaced button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import TrueBatteryEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(
        ReplacedButton(tracker, "battery_replaced")
        for tracker in entry.runtime_data.trackers.values()
    )


class ReplacedButton(TrueBatteryEntity, ButtonEntity):
    async def async_press(self) -> None:
        self.tracker.record_replacement("button")
