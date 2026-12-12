"""Base entity, linked to the source device."""

from __future__ import annotations

from homeassistant.helpers.device import async_device_info_to_link_from_device_id
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .tracker import DeviceTracker


class TrueBatteryEntity(Entity):
    """Shared behaviour for all True Battery Levels entities."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, tracker: DeviceTracker, key: str) -> None:
        self.tracker = tracker
        self._attr_translation_key = key
        self._attr_unique_id = f"{tracker.device_id}_{key}"
        self._attr_device_info = async_device_info_to_link_from_device_id(
            tracker.hass, tracker.device_id
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.tracker.signal, self.async_write_ha_state)
        )
