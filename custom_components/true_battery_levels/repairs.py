"""Repairs: confirm a detected battery replacement (Ask mode)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult


class BatteryReplacedRepairFlow(RepairsFlow):
    """Confirm that a battery was replaced."""

    def __init__(self, entry_id: str, device_id: str) -> None:
        self._entry_id = entry_id
        self._device_id = device_id

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            entry = self.hass.config_entries.async_get_entry(self._entry_id)
            manager = getattr(entry, "runtime_data", None) if entry else None
            tracker = manager.trackers.get(self._device_id) if manager else None
            if tracker is not None:
                tracker.record_replacement("confirmed")
            return self.async_create_entry(data={})
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({}))


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    data = data or {}
    return BatteryReplacedRepairFlow(data["entry_id"], data.get("device_id", ""))
