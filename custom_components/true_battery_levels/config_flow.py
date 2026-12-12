"""Config flow: main entry, discovered devices and options."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_IMPORT,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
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
    NEW_DEVICES_UNIQUE_ID,
    MODE_ASK,
    MODE_AUTO,
    MODE_DEFAULT,
    MODE_OFF,
    EXCLUSION_SUGGESTIONS,
    REPLACEMENT_MODES,
)
from .hub import get_hub_entry, get_hub_options
from .source import candidate_devices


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


def _checklist_schema(candidates: dict[str, str]) -> vol.Schema:
    """Checklist of devices, all ticked."""
    ordered = sorted(candidates.items(), key=lambda item: item[1].lower())
    return vol.Schema(
        {
            vol.Optional(CONF_DEVICES, default=[d for d, _ in ordered]): SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value=d, label=n) for d, n in ordered],
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            )
        }
    )


def _import_devices(hass: HomeAssistant, selected: list[str], candidates: dict[str, str]) -> None:
    """Add ticked devices on Auto settings; put unticked ones on HA's Ignored list."""
    chosen = set(selected)
    for device_id, name in candidates.items():
        if device_id in chosen:
            flow = hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IMPORT},
                data={CONF_DEVICE_ID: device_id, CONF_NAME: name},
            )
        else:
            flow = hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IGNORE},
                data={"unique_id": device_id, "title": name},
            )
        hass.async_create_task(flow)


def _new_candidates(hass: HomeAssistant) -> dict[str, str]:
    """Battery devices not yet added or ignored: {device_id: name}."""
    excluded = get_hub_options(hass)[CONF_EXCLUDED_INTEGRATIONS]
    return {
        device_id: name
        for device_id, (name, _src) in candidate_devices(hass, excluded).items()
        if not hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, device_id)
    }


def _clean_device(user_input: dict[str, Any]) -> dict[str, Any]:
    qty = user_input[CONF_BATTERY_QUANTITY]
    cleaned = {k: v for k, v in user_input.items() if k != CONF_APPLY_TO_MODEL}
    return {**cleaned, CONF_BATTERY_QUANTITY: 0 if qty == AUTO else int(qty)}


def _clean_hub(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_EXCLUDED_INTEGRATIONS: [],
        **user_input,
        CONF_LOW_THRESHOLD: int(user_input[CONF_LOW_THRESHOLD]),
        CONF_SILENCE_FACTOR: float(user_input[CONF_SILENCE_FACTOR]),
    }


class TrueBatteryLevelsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._device_id: str | None = None
        self._name: str | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """First setup and the Add button both open the device checklist."""
        first_setup = get_hub_entry(self.hass) is None
        if first_setup:
            await self.async_set_unique_id(HUB_UNIQUE_ID)
            self._abort_if_unique_id_configured()
        candidates = _new_candidates(self.hass)

        if user_input is not None or not candidates:
            selected = (user_input or {}).get(CONF_DEVICES, [])
            _import_devices(self.hass, selected, candidates)
            if first_setup:
                return self.async_create_entry(
                    title="True Battery Levels",
                    data={CONF_ENTRY_TYPE: ENTRY_TYPE_HUB},
                    options=dict(DEFAULT_HUB_OPTIONS),
                )
            if not candidates:
                return self.async_abort(reason="no_devices")
            return self.async_abort(
                reason="devices_added", description_placeholders={"count": str(len(selected))}
            )

        return self.async_show_form(
            step_id="user",
            data_schema=_checklist_schema(candidates),
            description_placeholders={"count": str(len(candidates))},
        )

    async def async_step_integration_discovery(
        self, discovery_info: dict[str, Any]
    ) -> ConfigFlowResult:
        if CONF_DEVICE_ID not in discovery_info:
            # The single "New battery devices found" card
            await self.async_set_unique_id(NEW_DEVICES_UNIQUE_ID)
            self._abort_if_unique_id_configured()
            self.context["title_placeholders"] = {"name": "New battery devices found"}
            return await self.async_step_discovered()
        self._device_id = discovery_info[CONF_DEVICE_ID]
        self._name = discovery_info.get(CONF_NAME) or self._device_id
        await self.async_set_unique_id(self._device_id)
        self._abort_if_unique_id_configured()
        if get_hub_options(self.hass)[CONF_AUTO_ADD]:
            return self._create_device_entry(dict(DEFAULT_DEVICE_OPTIONS))
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_discovered(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        candidates = _new_candidates(self.hass)
        if not candidates:
            return self.async_abort(reason="no_devices")
        if user_input is not None:
            selected = user_input.get(CONF_DEVICES, [])
            _import_devices(self.hass, selected, candidates)
            return self.async_abort(
                reason="devices_added", description_placeholders={"count": str(len(selected))}
            )
        return self.async_show_form(
            step_id="discovered",
            data_schema=_checklist_schema(candidates),
            description_placeholders={"count": str(len(candidates))},
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Add a device on Auto settings without a form (bulk add)."""
        self._device_id = import_data[CONF_DEVICE_ID]
        self._name = import_data.get(CONF_NAME) or self._device_id
        # Take over from any open discovery flow for the same device
        await self.async_set_unique_id(self._device_id, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self._create_device_entry(dict(DEFAULT_DEVICE_OPTIONS))

    def _create_device_entry(self, options: dict[str, Any]) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._name or "Battery device",
            data={CONF_ENTRY_TYPE: ENTRY_TYPE_DEVICE, CONF_DEVICE_ID: self._device_id},
            options=options,
        )

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        det = await async_detect(self.hass, self._device_id)
        if user_input is not None:
            await _async_save_model(self.hass, det, user_input)
            return self._create_device_entry(_clean_device(user_input))
        global_mode = get_hub_options(self.hass)[CONF_REPLACEMENT_MODE]
        return self.async_show_form(
            step_id="confirm",
            data_schema=self.add_suggested_values_to_schema(
                _device_schema(det, global_mode), _form_values({})
            ),
            description_placeholders={"name": self._name or "", **_placeholders(det, {})},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return TrueBatteryLevelsOptionsFlow()


class TrueBatteryLevelsOptionsFlow(OptionsFlow):
    """Options for the main entry and for each device."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self.config_entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HUB:
            return self.async_show_menu(step_id="init", menu_options=["bulk_add", "hub"])
        return await self.async_step_device()

    async def async_step_bulk_add(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        candidates = _new_candidates(self.hass)
        if not candidates:
            return self.async_abort(reason="no_devices")
        if user_input is not None:
            _import_devices(self.hass, user_input.get(CONF_DEVICES, []), candidates)
            return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="bulk_add",
            data_schema=_checklist_schema(candidates),
            description_placeholders={"count": str(len(candidates))},
        )

    async def async_step_hub(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean_hub(user_input))
        current = {**DEFAULT_HUB_OPTIONS, **self.config_entry.options}
        return self.async_show_form(
            step_id="hub",
            data_schema=self.add_suggested_values_to_schema(_hub_schema(), current),
        )

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        tracker = getattr(self.config_entry, "runtime_data", None)
        stored = (
            (tracker.data.get("chemistry"), tracker.data.get("chemistry_source"))
            if tracker is not None and hasattr(tracker, "data")
            else (None, None)
        )
        det = await async_detect(self.hass, self.config_entry.data[CONF_DEVICE_ID], stored)
        if user_input is not None:
            await _async_save_model(self.hass, det, user_input)
            return self.async_create_entry(data=_clean_device(user_input))
        global_mode = get_hub_options(self.hass)[CONF_REPLACEMENT_MODE]
        return self.async_show_form(
            step_id="device",
            data_schema=self.add_suggested_values_to_schema(
                _device_schema(det, global_mode), _form_values(self.config_entry.options)
            ),
            description_placeholders=_placeholders(det, dict(self.config_entry.options)),
        )
