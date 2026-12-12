"""True Battery Levels: accurate battery levels from voltage."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store

from .const import CONF_DEVICE_ID, CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_HUB
from .hub import Hub
from .library import DATA_LOCAL, LOCAL_STORE_KEY, async_load_library
from .tracker import DeviceTracker

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await async_load_library(hass)
    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
        hub = Hub(hass, entry)
        await hub.async_start()
        entry.runtime_data = hub
        entry.async_on_unload(entry.add_update_listener(_async_reload))
        return True

    # Earlier versions put entities on the parent device; detach our entry from it
    dev_reg = dr.async_get(hass)
    parent = dev_reg.async_get(entry.data[CONF_DEVICE_ID])
    if parent is not None and entry.entry_id in parent.config_entries:
        dev_reg.async_update_device(parent.id, remove_config_entry_id=entry.entry_id)

    tracker = DeviceTracker(hass, entry)
    await tracker.async_start()
    entry.runtime_data = tracker
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
        entry.runtime_data.async_stop()
        return True
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
        # Deleting the main entry removes the whole integration: every device,
        # the Ignored list and saved model settings
        for other in hass.config_entries.async_entries(DOMAIN, include_ignore=True):
            if other.entry_id != entry.entry_id:
                await hass.config_entries.async_remove(other.entry_id)
        await Store(hass, 1, LOCAL_STORE_KEY).async_remove()
        hass.data.pop(DATA_LOCAL, None)
        return
    tracker = DeviceTracker(hass, entry)
    await tracker.async_remove_storage()


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
