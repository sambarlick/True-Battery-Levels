"""Battery type lookup: the bundled device library, and Battery Notes entities if installed."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .chemistry import parse_battery_type
from .const import DOMAIN
from .source import DeviceSources, read_reported

LIBRARY_FILE = Path(__file__).parent / "library" / "devices.json"
DATA_LIBRARY = f"{DOMAIN}_library"
DATA_LOCAL = f"{DOMAIN}_local_library"
LOCAL_STORE_KEY = f"{DOMAIN}.local_library"
SIGNAL_LIBRARY_UPDATED = f"{DOMAIN}_library_updated"

TypeSource = tuple[str | None, int | None, str]


def _normalise_type(raw: Any) -> str | None:
    if not raw:
        return None
    text = str(raw).strip()
    if text.upper() == "MANUAL":
        return None
    return parse_battery_type(text) or text


def _model_matches(entry: dict[str, Any], model: str) -> bool:
    lib = entry["model"].casefold()
    method = entry.get("model_match_method")
    if method == "startswith":
        return model.startswith(lib)
    if method == "endswith":
        return model.endswith(lib)
    if method == "contains":
        return lib in model
    return model == lib


class Library:
    """Bundled device library, indexed by manufacturer."""

    def __init__(self, devices: list[dict[str, Any]]) -> None:
        self._by_manufacturer: dict[str, list[dict[str, Any]]] = {}
        for entry in devices:
            self._by_manufacturer.setdefault(entry["manufacturer"].casefold(), []).append(entry)

    def lookup(
        self,
        manufacturer: str | None,
        model: str | None,
        model_id: str | None = None,
        hw_version: str | None = None,
    ) -> tuple[str | None, int | None] | None:
        if not manufacturer or not model:
            return None
        model_cf = model.casefold()
        entries = [
            e for e in self._by_manufacturer.get(manufacturer.casefold(), [])
            if _model_matches(e, model_cf)
        ]

        def compatible(entry: dict[str, Any]) -> bool:
            for key, value in (("model_id", model_id), ("hw_version", hw_version)):
                wanted = entry.get(key)
                if wanted is not None and (value is None or wanted.casefold() != str(value).casefold()):
                    return False
            return True

        entries = [e for e in entries if compatible(e)]
        if not entries:
            return None

        def specificity(entry: dict[str, Any]) -> int:
            return (entry.get("model_id") is not None) + (entry.get("hw_version") is not None)

        best = max(specificity(e) for e in entries)
        results = {
            (e["battery_type"], e.get("battery_quantity"))
            for e in entries if specificity(e) == best
        }
        if len(results) != 1:
            return None  # ambiguous
        raw, qty = results.pop()
        btype = _normalise_type(raw)
        return (btype, int(qty) if qty else None) if btype else None


def _load_devices() -> list[dict[str, Any]]:
    with LIBRARY_FILE.open(encoding="utf-8") as handle:
        return json.load(handle)["devices"]


class LocalLibrary:
    """Battery types you've saved per model. Stored on this system only."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, 1, LOCAL_STORE_KEY)
        self.entries: list[dict[str, Any]] = []
        self.library = Library([])

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.entries = data.get("devices", [])
        self.library = Library(self.entries)

    async def async_save_model(
        self, manufacturer: str, model: str, battery_type: str | None, quantity: int | None
    ) -> None:
        """Save (or replace) the battery for a manufacturer and model."""
        key = (manufacturer.casefold(), model.casefold())
        self.entries = [
            e for e in self.entries
            if (e["manufacturer"].casefold(), e["model"].casefold()) != key
        ]
        entry: dict[str, Any] = {"manufacturer": manufacturer, "model": model}
        if battery_type:
            entry["battery_type"] = battery_type
        if quantity:
            entry["battery_quantity"] = quantity
        if "battery_type" in entry:
            self.entries.append(entry)
        self.library = Library(self.entries)
        await self._store.async_save({"devices": self.entries})
        async_dispatcher_send(self.hass, SIGNAL_LIBRARY_UPDATED)


async def async_load_library(hass: HomeAssistant) -> Library:
    """Load the bundled and local libraries once per Home Assistant run."""
    if (library := hass.data.get(DATA_LIBRARY)) is None:
        library = Library(await hass.async_add_executor_job(_load_devices))
        hass.data[DATA_LIBRARY] = library
    if DATA_LOCAL not in hass.data:
        local = LocalLibrary(hass)
        await local.async_load()
        hass.data[DATA_LOCAL] = local
    return library


def get_local_library(hass: HomeAssistant) -> LocalLibrary | None:
    return hass.data.get(DATA_LOCAL)


def device_model(hass: HomeAssistant, device_id: str) -> tuple[str | None, str | None]:
    device = dr.async_get(hass).async_get(device_id)
    return (device.manufacturer, device.model) if device else (None, None)


def _lookup(library: Library | None, hass: HomeAssistant, device_id: str):
    device = dr.async_get(hass).async_get(device_id)
    if library is None or device is None:
        return None
    return library.lookup(device.manufacturer, device.model, device.model_id, device.hw_version)


def library_lookup(hass: HomeAssistant, device_id: str) -> tuple[str | None, int | None] | None:
    return _lookup(hass.data.get(DATA_LIBRARY), hass, device_id)


def local_lookup(hass: HomeAssistant, device_id: str) -> tuple[str | None, int | None] | None:
    local = get_local_library(hass)
    return _lookup(local.library if local else None, hass, device_id)


def read_battery_notes(hass: HomeAssistant, src: DeviceSources) -> tuple[str | None, int | None]:
    """Battery type and count from Battery Notes' entities, if installed. Optional, never required."""
    if not src.notes_type_entity:
        return None, None
    state = hass.states.get(src.notes_type_entity)
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None, None
    btype = _normalise_type(state.attributes.get("battery_type") or state.state)
    qty = state.attributes.get("battery_quantity")
    if not qty and (match := re.match(r"\s*(\d+)\s*[×x]", state.state)):
        qty = match.group(1)
    try:
        qty = int(qty) if qty else None
    except (TypeError, ValueError):
        qty = None
    return btype, qty


def type_sources(hass: HomeAssistant, src: DeviceSources) -> list[TypeSource]:
    """Every known battery type source for a device, most trusted first."""
    sources: list[TypeSource] = []
    if found := local_lookup(hass, src.device_id):
        sources.append((found[0], found[1], "local"))
    reported_type, reported_qty = read_reported(hass, src)
    sources.append((reported_type, reported_qty, "device"))
    notes_type, notes_qty = read_battery_notes(hass, src)
    sources.append((notes_type, notes_qty, "battery_notes"))
    if found := library_lookup(hass, src.device_id):
        sources.append((found[0], found[1], "library"))
    return sources
