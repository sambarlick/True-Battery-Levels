"""Main entry: finds battery devices and offers them under Discovered."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.config_entries import SOURCE_IMPORT, SOURCE_INTEGRATION_DISCOVERY, ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import discovery_flow, entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started

from .const import (
    CONF_DEVICE_ID,
    CONF_ENTRY_TYPE,
    CONF_NAME,
    CONF_AUTO_ADD,
    CONF_EXCLUDED_INTEGRATIONS,
    DEFAULT_HUB_OPTIONS,
    DOMAIN,
    ENTRY_TYPE_HUB,
    SCAN_DEBOUNCE,
)
from .source import candidate_devices


@callback
def get_hub_entry(hass: HomeAssistant) -> ConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
            return entry
    return None


@callback
def get_hub_options(hass: HomeAssistant) -> dict[str, Any]:
    entry = get_hub_entry(hass)
    return {**DEFAULT_HUB_OPTIONS, **(entry.options if entry else {})}


class Hub:
    """Scans for battery devices and raises discovery flows for new ones."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._unsubs: list[CALLBACK_TYPE] = []
        self._scan_unsub: CALLBACK_TYPE | None = None

    async def async_start(self) -> None:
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
        options = get_hub_options(self.hass)
        new = {
            device_id: name
            for device_id, (name, _src) in candidate_devices(
                self.hass, options[CONF_EXCLUDED_INTEGRATIONS]
            ).items()
            if not self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, device_id)
        }
        if not new:
            return
        if options[CONF_AUTO_ADD]:
            for device_id, name in new.items():
                self.hass.async_create_task(
                    self.hass.config_entries.flow.async_init(
                        DOMAIN,
                        context={"source": SOURCE_IMPORT},
                        data={CONF_DEVICE_ID: device_id, CONF_NAME: name},
                    )
                )
            return
        # One "New battery devices found" card under Discovered, not one per device
        discovery_flow.async_create_flow(
            self.hass, DOMAIN, context={"source": SOURCE_INTEGRATION_DISCOVERY}, data={}
        )
