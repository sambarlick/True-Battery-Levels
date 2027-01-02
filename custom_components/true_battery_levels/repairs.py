"""Repairs: confirm a detected battery replacement (Ask mode), and the not responding menu."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN


def _tracker(hass: HomeAssistant, entry_id: str, device_id: str):
    entry = hass.config_entries.async_get_entry(entry_id)
    manager = getattr(entry, "runtime_data", None) if entry else None
    return manager.trackers.get(device_id) if manager else None


class BatteryReplacedRepairFlow(RepairsFlow):
    """Confirm that a battery was replaced."""

    def __init__(self, entry_id: str, device_id: str) -> None:
        self._entry_id = entry_id
        self._device_id = device_id

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            tracker = _tracker(self.hass, self._entry_id, self._device_id)
            if tracker is not None:
                tracker.record_replacement("confirmed")
            return self.async_create_entry(data={})
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({}))


class DeviceSilentRepairFlow(RepairsFlow):
    """Menu for a device that isn't responding: open either device, or ignore."""

    def __init__(self, issue_id: str, entry_id: str, device_id: str) -> None:
        self._issue_id = issue_id
        self._entry_id = entry_id
        self._device_id = device_id

    def _placeholders(self) -> dict[str, str]:
        tracker = _tracker(self.hass, self._entry_id, self._device_id)
        if tracker is not None:
            return tracker.silent_placeholders()
        url = f"/config/devices/device/{self._device_id}"
        return {"name": "This device", "device_url": url,
                "monitor_name": "its battery monitor", "monitor_url": url}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["open_monitor", "open_device", "ignore"],
            description_placeholders=self._placeholders(),
        )

    async def async_step_open_monitor(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_abort(reason="open_monitor", description_placeholders=self._placeholders())

    async def async_step_open_device(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_abort(reason="open_device", description_placeholders=self._placeholders())

    async def async_step_ignore(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        # Ignored until the device checks in again; a new silence raises a fresh repair
        ir.async_ignore_issue(self.hass, DOMAIN, self._issue_id, True)
        return self.async_abort(reason="ignored", description_placeholders=self._placeholders())


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    data = data or {}
    if issue_id.startswith("silent_"):
        return DeviceSilentRepairFlow(
            issue_id, data.get("entry_id", ""), data.get("device_id", issue_id[len("silent_"):])
        )
    return BatteryReplacedRepairFlow(data["entry_id"], data.get("device_id", ""))
