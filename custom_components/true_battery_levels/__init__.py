"""True Battery Levels: accurate battery levels from voltage."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store

from .const import (
    CONF_DEVICE_ID,
    CONF_DEVICES,
    CONF_ENTRY_TYPE,
    CONF_IGNORED,
    DATA_MIGRATING,
    DEFAULT_DEVICE_OPTIONS,
    DOMAIN,
    ENTRY_TYPE_DEVICE,
    ENTRY_TYPE_HUB,
    NEW_DEVICES_UNIQUE_ID,
    STORAGE_VERSION,
)
from .hub import Manager, delete_stale_issues, options_without_device
from .library import DATA_LOCAL, LOCAL_STORE_KEY, async_load_library

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]


def _device_store(hass: HomeAssistant, device_id: str) -> Store:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{device_id}")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_HUB:
        return True  # leftover per-device entry from before 0.9; the main entry migrates it

    await async_load_library(hass)
    await _async_migrate_old_entries(hass, entry)

    manager = Manager(hass, entry)
    entry.runtime_data = manager
    await manager.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_HUB:
        return True
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if entry.source == SOURCE_IGNORE:
        return
    if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_DEVICE:
        if not hass.data.get(DATA_MIGRATING):
            await _device_store(hass, entry.data[CONF_DEVICE_ID]).async_remove()
        return
    # Removing the integration removes every device's history, saved model settings and repairs
    delete_stale_issues(hass, set())
    for device_id in entry.options.get(CONF_DEVICES, {}):
        await _device_store(hass, device_id).async_remove()
    await Store(hass, 1, LOCAL_STORE_KEY).async_remove()
    hass.data.pop(DATA_LOCAL, None)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Delete a battery device from its device page; it goes on the ignored list."""
    device_ids = [ident[1] for ident in device_entry.identifiers if ident[0] == DOMAIN]
    if not device_ids:
        return False
    device_id = device_ids[0]
    await _device_store(hass, device_id).async_remove()
    hass.config_entries.async_update_entry(
        entry, options=options_without_device(dict(entry.options), device_id)
    )
    return True


async def _async_migrate_old_entries(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Fold per-device entries (before 0.9) into the main entry, keeping their settings."""
    old = [
        e for e in hass.config_entries.async_entries(DOMAIN, include_ignore=True)
        if e.entry_id != entry.entry_id and e.unique_id != NEW_DEVICES_UNIQUE_ID
    ]
    if not old:
        return
    devices = dict(entry.options.get(CONF_DEVICES, {}))
    ignored = set(entry.options.get(CONF_IGNORED, []))
    for e in old:
        if e.source == SOURCE_IGNORE and e.unique_id:
            ignored.add(e.unique_id)
        elif e.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_DEVICE:
            devices[e.data[CONF_DEVICE_ID]] = {**DEFAULT_DEVICE_OPTIONS, **e.options}
    hass.data[DATA_MIGRATING] = True
    try:
        for e in old:
            await hass.config_entries.async_remove(e.entry_id)
    finally:
        hass.data.pop(DATA_MIGRATING, None)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, CONF_DEVICES: devices, CONF_IGNORED: sorted(ignored - set(devices))},
    )


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
