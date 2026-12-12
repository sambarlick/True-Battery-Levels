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
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .chemistry import BATTERY_TYPES, USER_CHEMISTRIES
from .detection import CHEMISTRY_LABELS, Detection, async_detect
from .library import get_local_library
from .const import (
    AUTO,
    CONF_AUTO_ADD,
    CONF_BATTERY_QUANTITY,
    CONF_DEVICES,
    CONF_BATTERY_TYPE,
    CONF_CHEMISTRY,
    CONF_DEVICE_ID,
    CONF_ENTRY_TYPE,
    CONF_LOW_THRESHOLD,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_REPLACEMENT_MODE,
    CONF_SILENCE_FACTOR,
    DEFAULT_DEVICE_OPTIONS,
    DEFAULT_HUB_OPTIONS,
    DOMAIN,
    ENTRY_TYPE_HUB,
    HUB_UNIQUE_ID,
    NEW_DEVICES_UNIQUE_ID,
    MODE_ASK,
    MODE_AUTO,
    MODE_DEFAULT,
    MODE_OFF,
    EXCLUSION_SUGGESTIONS,
    REPLACEMENT_MODES,
)
from .hub import (
    device_candidates,
    get_hub_entry,
    get_hub_options,
    options_with_devices,
)


MODE_LABELS = {
    MODE_AUTO: "Auto: record it",
    MODE_ASK: "Ask: raise a repair to confirm",
    MODE_OFF: "Off: button only",
}


def _select(options: list[SelectOptionDict]) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))


CONF_APPLY_TO_MODEL = "apply_to_model"


def _device_schema(det: Detection, global_mode: str) -> vol.Schema:
    """Device form; each Auto choice shows what auto-detection found."""
    schema = vol.Schema(
        {
            vol.Required(CONF_BATTERY_TYPE): _select(
                [SelectOptionDict(value=AUTO, label=det.type_label)]
                + [SelectOptionDict(value=t, label=t) for t in BATTERY_TYPES]
            ),
            vol.Required(CONF_BATTERY_QUANTITY): _select(
                [SelectOptionDict(value=AUTO, label=det.quantity_label)]
                + [SelectOptionDict(value=str(n), label=str(n)) for n in range(1, 7)]
            ),
            vol.Required(CONF_CHEMISTRY): _select(
                [SelectOptionDict(value=AUTO, label=det.chemistry_label)]
                + [SelectOptionDict(value=c, label=CHEMISTRY_LABELS[c]) for c in USER_CHEMISTRIES]
            ),
            vol.Required(CONF_REPLACEMENT_MODE): _select(
                [SelectOptionDict(value=MODE_DEFAULT, label=f"Use global default ({MODE_LABELS[global_mode]})")]
                + [SelectOptionDict(value=m, label=MODE_LABELS[m]) for m in REPLACEMENT_MODES]
            ),
        }
    )
    schema = schema.extend(
        {
            vol.Required(CONF_LOW_THRESHOLD): NumberSelector(
                NumberSelectorConfig(min=0, max=50, step=1, unit_of_measurement="%")
            )
        }
    )
    if det.manufacturer and det.model:
        schema = schema.extend({vol.Optional(CONF_APPLY_TO_MODEL, default=True): BooleanSelector()})
    return schema


async def _async_save_model(hass: HomeAssistant, det: Detection, user_input: dict[str, Any]) -> None:
    """Remember a hand-set battery for every device of the same model (local only)."""
    if not user_input.get(CONF_APPLY_TO_MODEL) or not (det.manufacturer and det.model):
        return
    btype = user_input.get(CONF_BATTERY_TYPE)
    qty = user_input.get(CONF_BATTERY_QUANTITY)
    btype = None if btype in (None, AUTO) else btype
    qty = None if qty in (None, AUTO) else int(qty)
    if btype is None and qty is None:
        return
    if btype is None and det.res:
        btype = det.res.battery_type  # keep the detected type alongside a hand-set count
    if local := get_local_library(hass):
        await local.async_save_model(det.manufacturer, det.model, btype, qty)


def _placeholders(det: Detection, options: dict[str, Any]) -> dict[str, str]:
    """Summary plus a suggestion link when a type is known that isn't in the bundled library."""
    res = det.res
    btype = options.get(CONF_BATTERY_TYPE)
    btype = btype if btype and btype != AUTO else (res.battery_type if res else None)
    qty = int(options.get(CONF_BATTERY_QUANTITY) or 0) or (res.quantity if res else None)
    in_library = res is not None and res.type_source == "library"
    link = "" if in_library else det.suggest_link(btype, qty)
    return {"detected": det.summary(), "suggest": f"\n\n{link}" if link else ""}


def _form_values(options: dict[str, Any]) -> dict[str, Any]:
    """Stored options -> form values (quantity is stored as int, 0 = auto)."""
    values = {**DEFAULT_DEVICE_OPTIONS, **options}
    qty = int(values[CONF_BATTERY_QUANTITY] or 0)
    values[CONF_BATTERY_QUANTITY] = str(qty) if qty else AUTO
    return values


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
            vol.Required(CONF_AUTO_ADD): BooleanSelector(),
        }
    )


def _clean_device(user_input: dict[str, Any]) -> dict[str, Any]:
    qty = user_input[CONF_BATTERY_QUANTITY]
    cleaned = {k: v for k, v in user_input.items() if k != CONF_APPLY_TO_MODEL}
    return {
        **cleaned,
        CONF_BATTERY_QUANTITY: 0 if qty == AUTO else int(qty),
        CONF_LOW_THRESHOLD: int(user_input.get(CONF_LOW_THRESHOLD) or 0),
    }


def _clean_hub(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_EXCLUDED_INTEGRATIONS: [],
        **user_input,
        CONF_LOW_THRESHOLD: int(user_input[CONF_LOW_THRESHOLD]),
        CONF_SILENCE_FACTOR: float(user_input[CONF_SILENCE_FACTOR]),
    }


def _checklist_schema(new: dict[str, str], ignored: dict[str, str] | None = None) -> vol.Schema:
    """Checklist: new devices ticked, previously ignored ones unticked."""
    ignored = ignored or {}
    ordered_new = sorted(new.items(), key=lambda item: item[1].lower())
    ordered_ignored = sorted(ignored.items(), key=lambda item: item[1].lower())
    options = [SelectOptionDict(value=d, label=n) for d, n in ordered_new] + [
        SelectOptionDict(value=d, label=f"{n} (ignored)") for d, n in ordered_ignored
    ]
    return vol.Schema(
        {
            vol.Optional(CONF_DEVICES, default=[d for d, _ in ordered_new]): SelectSelector(
                SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST)
            )
        }
    )


def _split(user_input: dict[str, Any], offered: list[str]) -> tuple[list[str], list[str]]:
    """Ticked and unticked device ids."""
    ticked = [d for d in user_input.get(CONF_DEVICES, []) if d in offered]
    return ticked, [d for d in offered if d not in ticked]


def _device_name(hass: HomeAssistant, device_id: str) -> str:
    device = dr.async_get(hass).async_get(device_id)
    return (device.name_by_user or device.name or device_id) if device else device_id


class TrueBatteryLevelsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Setup, the Add button and the new-devices card all open the device checklist."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        hub = get_hub_entry(self.hass)
        if hub is None:
            await self.async_set_unique_id(HUB_UNIQUE_ID)
            self._abort_if_unique_id_configured()
        new, ignored = device_candidates(self.hass)
        offered = [*new, *ignored]

        if user_input is not None or not offered:
            ticked, unticked = _split(user_input or {}, offered)
            if hub is None:
                return self.async_create_entry(
                    title="True Battery Levels",
                    data={CONF_ENTRY_TYPE: ENTRY_TYPE_HUB},
                    options=options_with_devices(dict(DEFAULT_HUB_OPTIONS), ticked, unticked),
                )
            if not offered:
                return self.async_abort(reason="no_devices")
            return self._apply(hub, ticked, unticked)

        return self.async_show_form(
            step_id="user",
            data_schema=_checklist_schema(new, ignored),
            description_placeholders={"count": str(len(new))},
        )

    async def async_step_integration_discovery(
        self, discovery_info: dict[str, Any]
    ) -> ConfigFlowResult:
        """The single "New battery devices found" card."""
        await self.async_set_unique_id(NEW_DEVICES_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        if get_hub_entry(self.hass) is None:
            return self.async_abort(reason="no_devices")
        self.context["title_placeholders"] = {"name": "New battery devices found"}
        return await self.async_step_discovered()

    async def async_step_discovered(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        hub = get_hub_entry(self.hass)
        new, _ignored = device_candidates(self.hass)
        if hub is None or not new:
            return self.async_abort(reason="no_devices")
        if user_input is not None:
            ticked, unticked = _split(user_input, list(new))
            return self._apply(hub, ticked, unticked)
        return self.async_show_form(
            step_id="discovered",
            data_schema=_checklist_schema(new),
            description_placeholders={"count": str(len(new))},
        )

    def _apply(self, hub: ConfigEntry, ticked: list[str], unticked: list[str]) -> ConfigFlowResult:
        self.hass.config_entries.async_update_entry(
            hub, options=options_with_devices(dict(hub.options), ticked, unticked)
        )
        return self.async_abort(
            reason="devices_added", description_placeholders={"count": str(len(ticked))}
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TrueBatteryLevelsOptionsFlow()


class TrueBatteryLevelsOptionsFlow(OptionsFlow):
    """The ⚙ menu: add devices, battery settings, global settings."""

    def __init__(self) -> None:
        self._device_id: str | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["add_devices", "pick", "hub"])

    async def async_step_add_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        new, ignored = device_candidates(self.hass)
        offered = [*new, *ignored]
        if not offered:
            return self.async_abort(reason="no_devices")
        if user_input is not None:
            ticked, unticked = _split(user_input, offered)
            return self.async_create_entry(
                data=options_with_devices(dict(self.config_entry.options), ticked, unticked)
            )
        return self.async_show_form(
            step_id="add_devices",
            data_schema=_checklist_schema(new, ignored),
            description_placeholders={"count": str(len(new))},
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        devices = self.config_entry.options.get(CONF_DEVICES, {})
        if not devices:
            return self.async_abort(reason="no_batteries")
        if user_input is not None:
            self._device_id = user_input[CONF_DEVICE_ID]
            return await self.async_step_device()
        names = {device_id: _device_name(self.hass, device_id) for device_id in devices}
        options = [
            SelectOptionDict(value=d, label=n)
            for d, n in sorted(names.items(), key=lambda item: item[1].lower())
        ]
        return self.async_show_form(
            step_id="pick",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEVICE_ID): SelectSelector(SelectSelectorConfig(options=options))}
            ),
        )

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        device_id = self._device_id
        manager = getattr(self.config_entry, "runtime_data", None)
        tracker = manager.trackers.get(device_id) if manager else None
        stored = (
            (tracker.data.get("chemistry"), tracker.data.get("chemistry_source"))
            if tracker is not None
            else (None, None)
        )
        det = await async_detect(self.hass, device_id, stored)
        options = dict(self.config_entry.options)
        current = options.get(CONF_DEVICES, {}).get(device_id, {})

        if user_input is not None:
            await _async_save_model(self.hass, det, user_input)
            devices = {k: dict(v) for k, v in options.get(CONF_DEVICES, {}).items()}
            devices[device_id] = _clean_device(user_input)
            return self.async_create_entry(data={**options, CONF_DEVICES: devices})

        hub_options = get_hub_options(self.hass)
        return self.async_show_form(
            step_id="device",
            data_schema=self.add_suggested_values_to_schema(
                _device_schema(det, hub_options[CONF_REPLACEMENT_MODE]), _form_values(current)
            ),
            description_placeholders={
                **_placeholders(det, current),
                "name": _device_name(self.hass, device_id),
                "global_low": str(hub_options[CONF_LOW_THRESHOLD]),
            },
        )

    async def async_step_hub(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = dict(self.config_entry.options)
        if user_input is not None:
            return self.async_create_entry(data={**options, **_clean_hub(user_input)})
        return self.async_show_form(
            step_id="hub",
            data_schema=self.add_suggested_values_to_schema(_hub_schema(), get_hub_options(self.hass)),
        )
