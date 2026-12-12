"""Base entity: each tracked battery is its own device, connected via its parent."""

from __future__ import annotations

from homeassistant.helpers import area_registry as ar, device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .tracker import DeviceTracker


def battery_device_info(tracker: DeviceTracker) -> DeviceInfo:
    """Device for this battery, linked to the device it powers."""
    hass = tracker.hass
    parent = dr.async_get(hass).async_get(tracker.device_id)
    name = tracker.entry.title
    info = DeviceInfo(
        identifiers={(DOMAIN, tracker.device_id)},
        name=f"{name} Battery",
        manufacturer="True Battery Levels",
        model="Battery monitor",
    )
    if parent is not None:
        info["name"] = f"{parent.name_by_user or parent.name or name} Battery"
        if parent.identifiers:
            info["via_device"] = next(iter(parent.identifiers))
        if parent.area_id and (area := ar.async_get(hass).async_get_area(parent.area_id)):
            info["suggested_area"] = area.name
    return info


class TrueBatteryEntity(Entity):
    """Shared behaviour for all True Battery Levels entities."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, tracker: DeviceTracker, key: str) -> None:
        self.tracker = tracker
        self._attr_translation_key = key
        self._attr_unique_id = f"{tracker.device_id}_{key}"
        self._attr_device_info = battery_device_info(tracker)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.tracker.signal, self.async_write_ha_state)
        )
