"""Config flow: main entry, discovered devices and options."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .chemistry import BATTERY_TYPES, USER_CHEMISTRIES, resolve_battery
from .const import (
    AUTO,
    CONF_BATTERY_QUANTITY,
    CONF_BATTERY_TYPE,
    CONF_CHEMISTRY,
    CONF_DEVICE_ID,
    CONF_ENTRY_TYPE,
    CONF_LOW_THRESHOLD,
    CONF_NAME,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_REPLACEMENT_MODE,
    CONF_SILENCE_FACTOR,
    DEFAULT_DEVICE_OPTIONS,
    DEFAULT_HUB_OPTIONS,
    DOMAIN,
    ENTRY_TYPE_DEVICE,
    ENTRY_TYPE_HUB,
    HUB_UNIQUE_ID,
    MODE_DEFAULT,
    EXCLUSION_SUGGESTIONS,
    REPLACEMENT_MODES,
)
from .hub import get_hub_entry, get_hub_options
from .source import candidate_devices, find_sources, read_reported, read_voltage


def _device_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_BATTERY_TYPE): SelectSelector(
                SelectSelectorConfig(
                    options=[AUTO, *BATTERY_TYPES],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="battery_type",
                )
            ),
            vol.Required(CONF_BATTERY_QUANTITY): NumberSelector(
                NumberSelectorConfig(min=0, max=8, step=1, mode=NumberSelectorMode.BOX)
            ),
            vol.Required(CONF_CHEMISTRY): SelectSelector(
                SelectSelectorConfig(
                    options=[AUTO, *USER_CHEMISTRIES],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="chemistry",
                )
            ),
            vol.Required(CONF_REPLACEMENT_MODE): SelectSelector(
                SelectSelectorConfig(
                    options=[MODE_DEFAULT, *REPLACEMENT_MODES],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="replacement_mode",
                )
            ),
        }
    )


def _hub_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_EXCLUDED_INTEGRATIONS): SelectSelector(
                SelectSelectorConfig(
                    options=EXCLUSION_SUGGESTIONS,
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_LOW_THRESHOLD): NumberSelector(
                NumberSelectorConfig(min=1, max=50, step=1, unit_of_measurement="%")
            ),
            vol.Required(CONF_SILENCE_FACTOR): NumberSelector(
                NumberSelectorConfig(min=1.0, max=5.0, step=0.1, mode=NumberSelectorMode.BOX)
            ),
            vol.Required(CONF_REPLACEMENT_MODE): SelectSelector(
                SelectSelectorConfig(
                    options=REPLACEMENT_MODES,
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="replacement_mode",
                )
            ),
        }
    )


def _clean_device(user_input: dict[str, Any]) -> dict[str, Any]:
    return {**user_input, CONF_BATTERY_QUANTITY: int(user_input[CONF_BATTERY_QUANTITY])}


def _clean_hub(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_EXCLUDED_INTEGRATIONS: [],
        **user_input,
        CONF_LOW_THRESHOLD: int(user_input[CONF_LOW_THRESHOLD]),
        CONF_SILENCE_FACTOR: float(user_input[CONF_SILENCE_FACTOR]),
    }


def _describe_detection(hass: HomeAssistant, device_id: str) -> str:
    """One-line summary of what was detected, shown on the confirm form."""
    src = find_sources(hass, device_id)
    if src is None:
        return "No battery sensor found yet."
    voltage = read_voltage(hass, src)
    reported_type, reported_qty = read_reported(hass, src)
    res = resolve_battery(voltage, reported_type, reported_qty, None, None)
    parts = [f"Source: {src.platform}"]
    if res.battery_type:
        qty = f"{res.quantity} × " if res.quantity else ""
        parts.append(f"Battery: {qty}{res.battery_type} ({res.type_source})")
    elif res.cell:
        parts.append(f"Battery: {res.cell} cell, type unknown")
    else:
        parts.append("Battery: unknown, please set below")
    parts.append(f"Voltage: {voltage:.2f} V" if voltage is not None else "Voltage: not reported")
    return " · ".join(parts)


class TrueBatteryLevelsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._device_id: str | None = None
        self._name: str | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if get_hub_entry(self.hass) is None:
            await self.async_set_unique_id(HUB_UNIQUE_ID)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title="True Battery Levels",
                data={CONF_ENTRY_TYPE: ENTRY_TYPE_HUB},
                options=dict(DEFAULT_HUB_OPTIONS),
            )
        return await self.async_step_pick()

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        excluded = get_hub_options(self.hass)[CONF_EXCLUDED_INTEGRATIONS]
        candidates = {
            device_id: name
            for device_id, (name, _src) in candidate_devices(self.hass, excluded).items()
            if not self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, device_id)
        }
        if not candidates:
            return self.async_abort(reason="no_devices")
        if user_input is not None:
            self._device_id = user_input[CONF_DEVICE_ID]
            self._name = candidates.get(self._device_id, self._device_id)
            await self.async_set_unique_id(self._device_id)
            self._abort_if_unique_id_configured()
            return await self.async_step_confirm()
        options = [
            SelectOptionDict(value=device_id, label=name)
            for device_id, name in sorted(candidates.items(), key=lambda item: item[1])
        ]
        return self.async_show_form(
            step_id="pick",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEVICE_ID): SelectSelector(SelectSelectorConfig(options=options))}
            ),
        )

    async def async_step_integration_discovery(
        self, discovery_info: dict[str, Any]
    ) -> ConfigFlowResult:
        self._device_id = discovery_info[CONF_DEVICE_ID]
        self._name = discovery_info.get(CONF_NAME) or self._device_id
        await self.async_set_unique_id(self._device_id)
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._name or "Battery device",
                data={CONF_ENTRY_TYPE: ENTRY_TYPE_DEVICE, CONF_DEVICE_ID: self._device_id},
                options=_clean_device(user_input),
            )
        return self.async_show_form(
            step_id="confirm",
            data_schema=self.add_suggested_values_to_schema(
                _device_schema(), DEFAULT_DEVICE_OPTIONS
            ),
            description_placeholders={
                "name": self._name or "",
                "detected": _describe_detection(self.hass, self._device_id),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TrueBatteryLevelsOptionsFlow()


class TrueBatteryLevelsOptionsFlow(OptionsFlow):
    """Options for the main entry and for each device."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self.config_entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
            return await self.async_step_hub()
        return await self.async_step_device()

    async def async_step_hub(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean_hub(user_input))
        current = {**DEFAULT_HUB_OPTIONS, **self.config_entry.options}
        return self.async_show_form(
            step_id="hub",
            data_schema=self.add_suggested_values_to_schema(_hub_schema(), current),
        )

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean_device(user_input))
        current = {**DEFAULT_DEVICE_OPTIONS, **self.config_entry.options}
        return self.async_show_form(
            step_id="device",
            data_schema=self.add_suggested_values_to_schema(_device_schema(), current),
            description_placeholders={
                "detected": _describe_detection(
                    self.hass, self.config_entry.data[CONF_DEVICE_ID]
                )
            },
        )
