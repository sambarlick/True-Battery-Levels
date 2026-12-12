"""What auto-detection found, in plain words, for the config and options forms."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, urlencode

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.loader import async_get_loaded_integration

from .chemistry import (
    CELL_1V5,
    CELL_3V,
    CELL_LI_ION,
    CHEM_LI_ION,
    CHEM_LI_MNO2,
    Resolution,
    curve_percent,
    estimate_in_use,
    resolve_battery,
)
from .library import async_load_library, type_sources
from .source import find_sources, read_percent, read_voltage

CELL_LABELS = {
    CELL_1V5: "1.5 V cell",
    CELL_3V: "3 V lithium cell",
    CELL_LI_ION: "Li-ion cell",
}
CHEMISTRY_LABELS = {
    "alkaline": "Alkaline",
    "lithium": "Lithium (1.5 V)",
    "nimh": "NiMH rechargeable",
    CHEM_LI_MNO2: "Lithium (3 V)",
    CHEM_LI_ION: "Li-ion",
}
SOURCE_LABELS = {
    "device": "reported by device",
    "inferred": "inferred from voltage",
    "user": "set by you",
    "estimated": "estimated from voltage",
    "detected": "detected at last battery swap",
    "provisional": "provisional, settling after a swap",
    "cell": "fixed by cell type",
    "battery_notes": "from Battery Notes",
    "library": "from the device library",
    "local": "from your saved model settings",
}


REPO_ISSUES = "https://github.com/sambarlick/True-Battery-Levels/issues/new"


@dataclass
class Detection:
    """Auto-detection result for one device, ignoring any user overrides."""

    integration: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    model_id: str | None = None
    voltage: float | None = None
    percent: float | None = None
    res: Resolution | None = None
    chemistry: str | None = None
    chemistry_source: str | None = None
    level: float | None = None

    # ----- labels for the "auto" choice in each dropdown -------------------

    @property
    def type_label(self) -> str:
        res = self.res
        if res and res.battery_type and res.type_source != "user":
            return f"Auto: {res.battery_type} ({SOURCE_LABELS[res.type_source]})"
        if res and res.cell and res.type_source == "inferred":
            return f"Auto: {CELL_LABELS[res.cell]} (inferred from voltage), exact type unknown"
        if res and res.cell:
            return f"Auto: {CELL_LABELS[res.cell]}, exact type unknown"
        return "Auto: not detected, please choose"

    @property
    def quantity_label(self) -> str:
        res = self.res
        if res and res.quantity and res.quantity_source != "user":
            return f"Auto: {res.quantity} ({SOURCE_LABELS[res.quantity_source]})"
        return "Auto: not detected, please choose"

    @property
    def chemistry_label(self) -> str:
        if self.chemistry:
            return f"Auto: {CHEMISTRY_LABELS[self.chemistry]} ({SOURCE_LABELS[self.chemistry_source]})"
        if self.res and self.res.cell == CELL_1V5:
            return "Auto: unknown until the next battery swap"
        return "Auto: not detected"

    def suggest_link(self, battery_type: str | None, quantity: int | None) -> str:
        """Markdown link to a pre-filled GitHub issue suggesting this device for the library."""
        if not (self.manufacturer and self.model and battery_type):
            return ""
        lines = [
            f"Manufacturer: {self.manufacturer}",
            f"Model: {self.model}",
            f"Model ID: {self.model_id or '-'}",
            f"Battery type: {battery_type}",
            f"Battery quantity: {quantity or '-'}",
            f"Integration: {self.integration or '-'}",
        ]
        query = urlencode(
            {"title": f"Library: {self.manufacturer} {self.model}", "body": "\n".join(lines)},
            quote_via=quote,
        )
        return f"[Suggest this device for the library]({REPO_ISSUES}?{query}) (opens GitHub; you review it before submitting)"

    # ----- summary shown above the form ------------------------------------

    def summary(self) -> str:
        lines = []
        if self.integration is None:
            return "No battery sensor found for this device yet."
        lines.append(f"- **Integration:** {self.integration}")
        res = self.res
        if res and res.battery_type:
            qty = f"{res.quantity} × " if res.quantity else ""
            note = f" ({SOURCE_LABELS[res.type_source]})"
            if not res.supported:
                note += ". Not modelled, so the device's own percentage is used"
            elif res.series and res.quantity and res.series != res.quantity:
                note += f". Wired in parallel, so read as {res.series} cell" + ("s" if res.series > 1 else "")
            lines.append(f"- **Battery:** {qty}{res.battery_type}{note}")
        elif res and res.cell:
            qty = f"{res.quantity} × " if res.quantity else ""
            lines.append(f"- **Battery:** {qty}{CELL_LABELS[res.cell]} (exact type unknown)")
        else:
            lines.append("- **Battery:** not detected")
        lines.append(
            f"- **Voltage:** {self.voltage:.2f} V" if self.voltage is not None
            else "- **Voltage:** not reported, so the device's own percentage will be used"
        )
        if self.level is not None:
            device = f"{self.percent:.0f}%" if self.percent is not None else "nothing"
            lines.append(f"- **True level now:** {self.level:.0f}% (device reports {device})")
        elif self.percent is not None:
            lines.append(f"- **Device reports:** {self.percent:.0f}%")
        if res and res.cell == CELL_3V:
            lines.append("\nFor 3 V lithium cells the exact type (CR2032, CR2450, CR123A…) doesn't change the level.")
        return "\n".join(lines)


async def async_detect(
    hass: HomeAssistant,
    device_id: str,
    stored_chemistry: tuple[str | None, str | None] = (None, None),
) -> Detection:
    """Load the library if needed, then run auto-detection."""
    await async_load_library(hass)
    return detect(hass, device_id, stored_chemistry)


def detect(
    hass: HomeAssistant,
    device_id: str,
    stored_chemistry: tuple[str | None, str | None] = (None, None),
) -> Detection:
    """Run auto-detection for a device. stored_chemistry comes from a running tracker."""
    det = Detection()
    src = find_sources(hass, device_id)
    if src is None:
        return det
    try:
        det.integration = async_get_loaded_integration(hass, src.platform).name
    except Exception:  # noqa: BLE001 - name is cosmetic
        det.integration = src.platform
    if device := dr.async_get(hass).async_get(device_id):
        det.manufacturer, det.model, det.model_id = device.manufacturer, device.model, device.model_id
    det.voltage = read_voltage(hass, src)
    det.percent = read_percent(hass, src)
    det.res = resolve_battery(det.voltage, type_sources(hass, src))

    cell = det.res.cell
    cell_voltage = det.voltage / det.res.series if det.voltage and det.res.series else None
    if cell == CELL_3V:
        det.chemistry, det.chemistry_source = CHEM_LI_MNO2, "cell"
    elif cell == CELL_LI_ION:
        det.chemistry, det.chemistry_source = CHEM_LI_ION, "cell"
    elif cell == CELL_1V5:
        if stored_chemistry[0]:
            det.chemistry, det.chemistry_source = stored_chemistry
        elif cell_voltage is not None and (est := estimate_in_use(cell_voltage)):
            det.chemistry, det.chemistry_source = est, "estimated"

    if det.chemistry and cell_voltage is not None:
        det.level = curve_percent(det.chemistry, cell_voltage)
    return det
