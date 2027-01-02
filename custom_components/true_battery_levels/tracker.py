"""Per-device battery tracking: level, chemistry, replacement and silence."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .chemistry import (
    CELL_1V5,
    CELL_3V,
    CELL_LI_ION,
    CHEM_LI_ION,
    CHEM_LI_MNO2,
    PERCENT_JUMP,
    VOLTAGE_JUMP,
    Resolution,
    curve_percent,
    detect_fresh,
    estimate_in_use,
    resolve_battery,
)
from .const import (
    AUTO,
    CHEMISTRY_SETTLE,
    CONF_BATTERY_QUANTITY,
    CONF_BATTERY_TYPE,
    CONF_CHEMISTRY,
    CONF_DEVICES,
    CONF_LOW_THRESHOLD,
    CONF_REPLACEMENT_MODE,
    CONF_SILENCE_FACTOR,
    DEFAULT_DEVICE_OPTIONS,
    DEFAULT_SILENT,
    DOMAIN,
    GAP_WINDOW,
    LEARNING_PERIOD,
    MAX_GAPS,
    MAX_LEARNED_GAP,
    MIN_GAP_SECONDS,
    MIN_GAPS,
    MIN_SILENT,
    MODE_ASK,
    MODE_AUTO,
    MODE_DEFAULT,
    POLL_INTERVAL,
    RECENT_READINGS,
    SEEN_EVENTS,
    STARTUP_GRACE,
    STORAGE_VERSION,
)
from .hub import get_hub_options
from .library import SIGNAL_LIBRARY_UPDATED, type_sources
from .source import (
    DeviceSources,
    find_sources,
    read_last_seen,
    read_percent,
    read_voltage,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_DATA: dict[str, Any] = {
    "last_seen": None,
    "gaps": [],  # [[iso timestamp, seconds], ...]
    "recent": [],  # recent per-cell voltages
    "last_percent": None,
    "chemistry": None,
    "chemistry_source": None,
    "pending_since": None,  # replacement awaiting chemistry detection
    "last_replaced": None,
    "replacement_source": None,
    "ask_issue": None,
    "cutoff": None,  # learned per-cell cutoff voltage (v0.2)
    "learning_since": None,  # when check-in learning (re)started
}


def _parse(ts: str | None) -> datetime | None:
    return dt_util.parse_datetime(ts) if ts else None


class DeviceTracker:
    """Tracks one battery device."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, device_id: str) -> None:
        self.hass = hass
        self.entry = entry
        self.device_id = device_id
        self.signal = f"{DOMAIN}_{device_id}_update"
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{self.device_id}"
        )
        self.data: dict[str, Any] = dict(DEFAULT_DATA)
        self.source: DeviceSources | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._state_unsub: CALLBACK_TYPE | None = None
        self._started = dt_util.utcnow()
        self._ignore_before = self._started + STARTUP_GRACE
        self._first_seen_after_start = True

        # Computed values read by entities
        self.voltage: float | None = None
        self.cell_voltage: float | None = None
        self.resolution = Resolution()
        self.chemistry: str | None = None
        self.chemistry_source: str | None = None
        self.level: float | None = None
        self.method: str | None = None
        self.low = False
        self.silent = False
        self._silence_checked = False  # first check also clears a repair left from before
        self.silence_threshold: timedelta = DEFAULT_SILENT

    # ----- lifecycle -------------------------------------------------------

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        self.data = {**DEFAULT_DATA, **stored}
        if not self.data["learning_since"]:
            self.data["learning_since"] = dt_util.utcnow().isoformat()
            self._save()

        self._unsubs.append(
            async_track_time_interval(self.hass, self._async_poll, POLL_INTERVAL)
        )
        for event_type in SEEN_EVENTS:
            self._unsubs.append(self.hass.bus.async_listen(event_type, self._handle_bus_event))
        self._unsubs.append(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._handle_registry_update
            )
        )
        self._unsubs.append(
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._handle_device_registry_update
            )
        )
        self._unsubs.append(async_at_started(self.hass, self._handle_started))
        self._unsubs.append(
            async_dispatcher_connect(self.hass, SIGNAL_LIBRARY_UPDATED, self._update)
        )

        self._refresh_sources()
        self._recalculate()

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._state_unsub:
            self._state_unsub()
            self._state_unsub = None

    async def async_remove_storage(self) -> None:
        await self._store.async_remove()

    # ----- options ---------------------------------------------------------

    @property
    def options(self) -> dict[str, Any]:
        devices = self.entry.options.get(CONF_DEVICES, {})
        return {**DEFAULT_DEVICE_OPTIONS, **devices.get(self.device_id, {})}

    @property
    def replacement_mode(self) -> str:
        mode = self.options[CONF_REPLACEMENT_MODE]
        if mode == MODE_DEFAULT:
            mode = get_hub_options(self.hass)[CONF_REPLACEMENT_MODE]
        return mode

    @property
    def device_name(self) -> str:
        device = dr.async_get(self.hass).async_get(self.device_id)
        if device is None:
            return "Battery device"
        return device.name_by_user or device.name or "Battery device"

    # ----- sources ---------------------------------------------------------

    @callback
    def _refresh_sources(self) -> None:
        src = find_sources(self.hass, self.device_id)
        if src == self.source:
            return
        self.source = src
        if self._state_unsub:
            self._state_unsub()
            self._state_unsub = None
        if src:
            watched = [e for e in (src.battery_entity, src.voltage_entity) if e]
            self._state_unsub = async_track_state_change_event(
                self.hass, watched, self._handle_state_change
            )
            # Baseline from the current reading; also catches a swap made while HA was down
            self._process_reading()

    @callback
    def _handle_started(self, _hass: HomeAssistant) -> None:
        self._refresh_sources()
        self._update()

    @callback
    def _handle_registry_update(self, event: Event) -> None:
        entity_id = event.data.get("entity_id")
        if event.data.get("action") == "remove":
            if self.source and entity_id in self.source.seen_entities:
                self._refresh_sources()
            return
        entry = er.async_get(self.hass).async_get(entity_id)
        if entry and entry.device_id == self.device_id and entry.platform != DOMAIN:
            self._refresh_sources()

    @callback
    def _handle_device_registry_update(self, event: Event) -> None:
        """Re-check straight away when the device or its battery monitor changes."""
        device_id = event.data.get("device_id")
        monitor = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, self.device_id)})
        if device_id == self.device_id or (monitor and device_id == monitor.id):
            self._update()

    @callback
    def _is_disabled(self) -> bool:
        """True when the device, its battery monitor or the readings it needs are off or gone."""
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get(self.device_id)
        if device is None or device.disabled_by:
            return True
        monitor = dev_reg.async_get_device(identifiers={(DOMAIN, self.device_id)})
        if monitor is not None and monitor.disabled_by:
            return True
        if self.source is None:
            return True  # no enabled battery sensor left to watch
        ent_reg = er.async_get(self.hass)
        battery = ent_reg.async_get(self.source.battery_entity)
        if battery is None or battery.disabled_by:
            return True
        not_responding = ent_reg.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{self.device_id}_not_responding"
        )
        entry = ent_reg.async_get(not_responding) if not_responding else None
        return bool(entry and entry.disabled_by)

    # ----- event handlers --------------------------------------------------

    @callback
    def _handle_state_change(self, event: Event) -> None:
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        self._process_reading()
        self._update()

    @callback
    def _handle_bus_event(self, event: Event) -> None:
        if event.data.get("device_id") != self.device_id:
            return
        self._mark_seen(dt_util.utcnow())
        self._update()

    @callback
    def _async_poll(self, _now: datetime | None = None) -> None:
        if self.source is None:
            self._refresh_sources()
        self._update_seen_from_states()
        self._check_pending_chemistry()
        self._update()

    @callback
    def _update(self) -> None:
        self._recalculate()
        self._evaluate_silence()
        async_dispatcher_send(self.hass, self.signal)

    # ----- seen / silence --------------------------------------------------

    @callback
    def _update_seen_from_states(self) -> None:
        if self.source is None:
            return
        # The integration's own last-seen time is the most reliable signal. When there is
        # one, it wins: a reload rewrites entity states without the device saying anything.
        device_seen = read_last_seen(self.hass, self.source)
        if device_seen:
            previous = _parse(self.data["last_seen"])
            if previous and device_seen < previous:
                # Correct a check-in that was really a reload; not a gap to learn from
                self.data["last_seen"] = device_seen.isoformat()
                self._save()
            else:
                self._mark_seen(device_seen)
            return
        latest: datetime | None = None
        for entity_id in self.source.seen_entities:
            state = self.hass.states.get(entity_id)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                continue
            reported = state.last_reported
            if reported < self._ignore_before:
                continue  # restored or written at startup, not a real report
            if latest is None or reported > latest:
                latest = reported
        if latest:
            self._mark_seen(latest)

    @callback
    def _mark_seen(self, when: datetime) -> None:
        previous = _parse(self.data["last_seen"])
        if previous and when <= previous:
            return
        if previous and not self._first_seen_after_start:
            gap = (when - previous).total_seconds()
            # Skip bursts and outages. A gap longer than the current threshold still counts,
            # up to a ceiling: the device came back by itself, so it was normal quiet.
            ceiling = max(self.silence_threshold, MAX_LEARNED_GAP).total_seconds()
            if MIN_GAP_SECONDS <= gap <= ceiling:
                self.data["gaps"].append([when.isoformat(), gap])
        self._first_seen_after_start = False
        self.data["last_seen"] = when.isoformat()
        cutoff = dt_util.utcnow() - GAP_WINDOW
        self.data["gaps"] = [
            g for g in self.data["gaps"][-MAX_GAPS:] if (_parse(g[0]) or cutoff) >= cutoff
        ]
        self._save()

    @callback
    def _evaluate_silence(self) -> None:
        gaps = [g[1] for g in self.data["gaps"]]
        learning_since = _parse(self.data["learning_since"]) or self._started
        learned = dt_util.utcnow() - learning_since >= LEARNING_PERIOD
        if learned and len(gaps) >= MIN_GAPS:
            factor = float(get_hub_options(self.hass)[CONF_SILENCE_FACTOR])
            self.silence_threshold = max(MIN_SILENT, timedelta(seconds=max(gaps) * factor))
        else:
            self.silence_threshold = DEFAULT_SILENT

        if self._is_disabled():
            silent = False  # never warn about a device that is switched off or removed
        else:
            # A device that has never checked in counts from when tracking began, so a
            # restart doesn't reset its clock
            reference = (
                _parse(self.data["last_seen"])
                or _parse(self.data["learning_since"])
                or self._started
            )
            silent = dt_util.utcnow() - reference > self.silence_threshold
        if silent == self.silent and self._silence_checked:
            return
        self._silence_checked = True
        self.silent = silent
        issue_id = f"silent_{self.device_id}"
        if silent:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key="device_silent",
                translation_placeholders=self.silent_placeholders(),
                data={"entry_id": self.entry.entry_id, "device_id": self.device_id},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    def silent_placeholders(self) -> dict[str, str]:
        """Names and device page links for the not responding repair."""
        device_url = f"/config/devices/device/{self.device_id}"
        monitor = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, self.device_id)})
        return {
            "name": self.device_name,
            "device_url": device_url,
            "monitor_name": (
                (monitor.name_by_user or monitor.name) if monitor else None
            ) or f"{self.device_name} Battery",
            "monitor_url": f"/config/devices/device/{monitor.id}" if monitor else device_url,
        }

    # ----- readings, replacement, chemistry --------------------------------

    def _resolve(self, voltage: float | None) -> Resolution:
        if self.source is None:
            return Resolution()
        opts = self.options
        user_type = opts[CONF_BATTERY_TYPE] if opts[CONF_BATTERY_TYPE] != AUTO else None
        user_qty = int(opts[CONF_BATTERY_QUANTITY] or 0) or None
        return resolve_battery(voltage, type_sources(self.hass, self.source), user_type, user_qty)

    @callback
    def _process_reading(self) -> None:
        if self.source is None:
            return
        voltage = read_voltage(self.hass, self.source)
        percent = read_percent(self.hass, self.source)
        res = self._resolve(voltage)
        replaced = False
        cell_voltage = None

        if voltage is not None and res.cell and res.series:
            cell_voltage = voltage / res.series
            recent = self.data["recent"]
            if recent and cell_voltage >= max(recent) + VOLTAGE_JUMP[res.cell]:
                replaced = True
        elif percent is not None:
            last = self.data["last_percent"]
            if last is not None and percent >= last + PERCENT_JUMP:
                replaced = True

        if percent is not None:
            self.data["last_percent"] = percent
        if replaced:
            self._on_replacement_detected()
        if cell_voltage is not None:
            self.data["recent"] = (self.data["recent"] + [round(cell_voltage, 3)])[
                -RECENT_READINGS:
            ]
        self._check_pending_chemistry()
        self._save()

    @callback
    def _on_replacement_detected(self) -> None:
        mode = self.replacement_mode
        if mode == MODE_AUTO:
            self.record_replacement("auto")
        elif mode == MODE_ASK:
            if old := self.data.get("ask_issue"):
                ir.async_delete_issue(self.hass, DOMAIN, old)
            issue_id = f"replaced_{self.device_id}_{int(dt_util.utcnow().timestamp())}"
            self.data["ask_issue"] = issue_id
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key="battery_replaced",
                translation_placeholders={"name": self.device_name},
                data={"entry_id": self.entry.entry_id, "device_id": self.device_id},
            )

    @callback
    def record_replacement(self, source: str) -> None:
        """Record a battery replacement (auto-detected, confirmed or button)."""
        now = dt_util.utcnow()
        self.data["last_replaced"] = now.isoformat()
        self.data["replacement_source"] = source
        self.data["recent"] = []
        if self.options[CONF_CHEMISTRY] == AUTO:
            self.data["chemistry"] = None
            self.data["chemistry_source"] = None
            self.data["pending_since"] = now.isoformat()
        if issue_id := self.data.get("ask_issue"):
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            self.data["ask_issue"] = None
        self._save()
        self._update()

    @callback
    def _check_pending_chemistry(self) -> None:
        since = _parse(self.data["pending_since"])
        if since is None or self.source is None:
            return
        if dt_util.utcnow() - since < CHEMISTRY_SETTLE:
            return
        voltage = read_voltage(self.hass, self.source)
        res = self._resolve(voltage)
        if res.cell != CELL_1V5:
            self.data["pending_since"] = None
            return
        if voltage is None or not res.series:
            return
        chemistry = detect_fresh(voltage / res.series)
        if chemistry:
            self.data["chemistry"] = chemistry
            self.data["chemistry_source"] = "detected"
        self.data["pending_since"] = None
        self._save()

    def _chemistry(self, cell: str | None, cell_voltage: float | None) -> tuple[str | None, str | None]:
        if cell == CELL_3V:
            return CHEM_LI_MNO2, "cell"
        if cell == CELL_LI_ION:
            return CHEM_LI_ION, "cell"
        if cell != CELL_1V5:
            return None, None
        user = self.options[CONF_CHEMISTRY]
        if user != AUTO:
            return user, "user"
        if self.data["chemistry"]:
            return self.data["chemistry"], self.data["chemistry_source"]
        if cell_voltage is None:
            return None, None
        if self.data["pending_since"]:
            fresh = detect_fresh(cell_voltage)
            return (fresh, "provisional") if fresh else (None, None)
        estimate = estimate_in_use(cell_voltage)
        if estimate:
            self.data["chemistry"] = estimate
            self.data["chemistry_source"] = "estimated"
            self._save()
            return estimate, "estimated"
        return None, None

    @callback
    def _recalculate(self) -> None:
        if self.source is None:
            self.voltage = self.cell_voltage = self.level = self.method = None
            self.chemistry = self.chemistry_source = None
            self.low = False
            return
        voltage = read_voltage(self.hass, self.source)
        percent = read_percent(self.hass, self.source)
        res = self._resolve(voltage)
        cell_voltage = voltage / res.series if voltage is not None and res.series else None
        chemistry, chem_source = self._chemistry(res.cell, cell_voltage)

        level: float | None = None
        method: str | None = None
        if chemistry and cell_voltage is not None:
            level = curve_percent(chemistry, cell_voltage, self.data.get("cutoff"))
            method = "voltage"
        if level is None and percent is not None:
            level, method = percent, "device"

        self.voltage = voltage
        self.cell_voltage = round(cell_voltage, 3) if cell_voltage is not None else None
        self.resolution = res
        self.chemistry, self.chemistry_source = chemistry, chem_source
        self.level, self.method = level, method
        threshold = float(
            self.options[CONF_LOW_THRESHOLD] or get_hub_options(self.hass)[CONF_LOW_THRESHOLD]
        )
        self.low = level is not None and level <= threshold

    # ----- storage ---------------------------------------------------------

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(lambda: self.data, 10)
