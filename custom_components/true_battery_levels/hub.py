"""The one config entry: owns every battery device and finds new ones."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_INTEGRATION_DISCOVERY,
    ConfigEntry,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import (
    discovery_flow,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started

from .const import (
    CONF_AUTO_ADD,
    CONF_DEVICES,
    CONF_ENTRY_TYPE,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_IGNORED,
    DEFAULT_DEVICE_OPTIONS,
    DEFAULT_HUB_OPTIONS,
    DOMAIN,
    ENTRY_TYPE_HUB,
    SCAN_DEBOUNCE,
)
from .source import candidate_devices


@callback
def get_hub_entry(hass: HomeAssistant) -> ConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.source != SOURCE_IGNORE and entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
            return entry
    return None


ISSUE_PREFIXES = ("silent_", "replaced_")


@callback
def delete_stale_issues(hass: HomeAssistant, keep: set[str]) -> None:
    """Delete repairs for battery devices that are no longer tracked."""
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain != DOMAIN:
            continue
        for prefix in ISSUE_PREFIXES:
            if issue_id.startswith(prefix):
                device_id = issue_id[len(prefix):].split("_", 1)[0]
                if device_id not in keep:
                    ir.async_delete_issue(hass, DOMAIN, issue_id)


@callback
def get_hub_options(hass: HomeAssistant) -> dict[str, Any]:
    """Global settings (without the device list)."""
    entry = get_hub_entry(hass)
    options = dict(entry.options) if entry else {}
    options.pop(CONF_DEVICES, None)
    options.pop(CONF_IGNORED, None)
    return {**DEFAULT_HUB_OPTIONS, **options}


@callback
def device_candidates(hass: HomeAssistant) -> tuple[dict[str, str], dict[str, str]]:
    """Battery devices not yet added: ({new id: name}, {ignored id: name})."""
    entry = get_hub_entry(hass)
    added = entry.options.get(CONF_DEVICES, {}) if entry else {}
    ignored = set(entry.options.get(CONF_IGNORED, [])) if entry else set()
    excluded = get_hub_options(hass)[CONF_EXCLUDED_INTEGRATIONS]
    new: dict[str, str] = {}
    skipped: dict[str, str] = {}
    for device_id, (name, _src) in candidate_devices(hass, excluded).items():
        if device_id in added:
            continue
        (skipped if device_id in ignored else new)[device_id] = name
    return new, skipped


def options_with_devices(
    options: dict[str, Any], add: list[str], ignore: list[str]
) -> dict[str, Any]:
    """Options with devices added (on Auto settings) and others put on the ignored list."""
    devices = {k: dict(v) for k, v in options.get(CONF_DEVICES, {}).items()}
    for device_id in add:
        devices.setdefault(device_id, dict(DEFAULT_DEVICE_OPTIONS))
    ignored = (set(options.get(CONF_IGNORED, [])) | set(ignore)) - set(add) - set(devices)
    return {**options, CONF_DEVICES: devices, CONF_IGNORED: sorted(ignored)}


def options_without_device(options: dict[str, Any], device_id: str) -> dict[str, Any]:
    """Options with a device removed and put on the ignored list."""
    devices = {k: dict(v) for k, v in options.get(CONF_DEVICES, {}).items() if k != device_id}
    ignored = sorted(set(options.get(CONF_IGNORED, [])) | {device_id})
    return {**options, CONF_DEVICES: devices, CONF_IGNORED: ignored}


class Manager:
    """Runs a tracker per battery device and raises the new-devices card."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.trackers: dict[str, Any] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._scan_unsub: CALLBACK_TYPE | None = None

    async def async_start(self) -> None:
        from .tracker import DeviceTracker  # avoid import cycle

        delete_stale_issues(self.hass, set(self.entry.options.get(CONF_DEVICES, {})))
        for device_id in self.entry.options.get(CONF_DEVICES, {}):
            tracker = DeviceTracker(self.hass, self.entry, device_id)
            await tracker.async_start()
            self.trackers[device_id] = tracker

        self._unsubs.append(async_at_started(self.hass, self._handle_started))
        self._unsubs.append(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._handle_registry_update
            )
        )

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._scan_unsub:
            self._scan_unsub()
            self._scan_unsub = None
        for tracker in self.trackers.values():
            tracker.async_stop()

    @callback
    def _handle_started(self, _hass: HomeAssistant) -> None:
        self._schedule_scan(0)

    @callback
    def _handle_registry_update(self, event: Event) -> None:
        if event.data.get("action") == "create" and self.hass.is_running:
            self._schedule_scan(SCAN_DEBOUNCE)

    @callback
    def _schedule_scan(self, delay: float) -> None:
        if self._scan_unsub:
            self._scan_unsub()
        self._scan_unsub = async_call_later(self.hass, delay, self._scan)

    @callback
    def _scan(self, _now: datetime | None = None) -> None:
        self._scan_unsub = None
        new, _ignored = device_candidates(self.hass)
        if not new:
            return
        if get_hub_options(self.hass)[CONF_AUTO_ADD]:
            self.hass.config_entries.async_update_entry(
                self.entry, options=options_with_devices(dict(self.entry.options), list(new), [])
            )
            return
        # One "New battery devices found" card under Discovered
        discovery_flow.async_create_flow(
            self.hass, DOMAIN, context={"source": SOURCE_INTEGRATION_DISCOVERY}, data={}
        )
