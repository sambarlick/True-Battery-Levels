"""Locate and read battery, voltage and battery-description entities."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .chemistry import parse_battery_type
from .const import EXCLUDED_PLATFORMS

ZHA_VOLTAGE_ATTR = "battery_voltage"
ZHA_SIZE_ATTR = "battery_size"
ZHA_QUANTITY_ATTR = "battery_quantity"


@dataclass
class DeviceSources:
    """Entities used for one battery device."""

    device_id: str
    platform: str
    battery_entity: str
    voltage_entity: str | None = None
    quantity_entity: str | None = None
    type_entity: str | None = None
    seen_entities: list[str] = field(default_factory=list)


def _device_class(entry: er.RegistryEntry) -> str | None:
    return entry.device_class or entry.original_device_class


def find_sources(
    hass: HomeAssistant, device_id: str, platforms: Iterable[str] | None = None
) -> DeviceSources | None:
    """Find a device's battery sensor and related entities.

    platforms=None accepts any integration except our own and Battery Notes.
    """
    allowed = set(platforms) if platforms is not None else None
    entries = er.async_entries_for_device(er.async_get(hass), device_id)

    battery = next(
        (
            e
            for e in entries
            if e.domain == Platform.SENSOR
            and e.platform not in EXCLUDED_PLATFORMS
            and (allowed is None or e.platform in allowed)
            and _device_class(e) == "battery"
        ),
        None,
    )
    if battery is None:
        return None

    src = DeviceSources(device_id, battery.platform, battery.entity_id)
    src.seen_entities.append(battery.entity_id)

    for e in entries:
        if e.entity_id == battery.entity_id or e.platform != battery.platform:
            continue
        src.seen_entities.append(e.entity_id)
        if e.domain != Platform.SENSOR:
            continue
        key = f"{e.translation_key or ''} {e.entity_id}".lower()
        if _device_class(e) == "voltage" and src.voltage_entity is None:
            src.voltage_entity = e.entity_id
        elif "battery" in key and "quantity" in key:
            src.quantity_entity = e.entity_id
        elif "battery" in key and any(w in key for w in ("type", "replacement", "description")):
            src.type_entity = e.entity_id
    return src


def candidate_devices(
    hass: HomeAssistant, platforms: Iterable[str]
) -> dict[str, tuple[str, DeviceSources]]:
    """Return {device_id: (name, sources)} for battery devices on the given platforms."""
    found: dict[str, tuple[str, DeviceSources]] = {}
    for device in dr.async_get(hass).devices.values():
        if device.disabled_by:
            continue
        src = find_sources(hass, device.id, platforms)
        if src:
            found[device.id] = (device.name_by_user or device.name or device.id, src)
    return found


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _usable(state: State | None) -> bool:
    return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)


def read_voltage(hass: HomeAssistant, src: DeviceSources) -> float | None:
    """Total battery voltage in volts, from a voltage sensor or the ZHA attribute."""
    if src.voltage_entity:
        state = hass.states.get(src.voltage_entity)
        if not _usable(state):
            return None
        volts = _number(state.state)
        if volts is None:
            return None
        if state.attributes.get("unit_of_measurement") == "mV" or volts > 20:
            volts /= 1000
        return volts
    state = hass.states.get(src.battery_entity)
    if state is None:
        return None
    volts = _number(state.attributes.get(ZHA_VOLTAGE_ATTR))
    return volts if volts and volts > 0 else None


def read_percent(hass: HomeAssistant, src: DeviceSources) -> float | None:
    """The device's own reported percentage."""
    state = hass.states.get(src.battery_entity)
    return _number(state.state) if _usable(state) else None


def read_reported(hass: HomeAssistant, src: DeviceSources) -> tuple[str | None, int | None]:
    """Battery type and quantity as reported by the device or its quirk."""
    btype: str | None = None
    qty: int | None = None

    state = hass.states.get(src.battery_entity)
    if state is not None:
        btype = parse_battery_type(state.attributes.get(ZHA_SIZE_ATTR))
        q = _number(state.attributes.get(ZHA_QUANTITY_ATTR))
        qty = int(q) if q else None

    if src.quantity_entity:
        q_state = hass.states.get(src.quantity_entity)
        if _usable(q_state) and (q := _number(q_state.state)):
            qty = int(q)

    if src.type_entity and btype is None:
        t_state = hass.states.get(src.type_entity)
        if _usable(t_state):
            btype = parse_battery_type(t_state.state)

    return btype, qty
