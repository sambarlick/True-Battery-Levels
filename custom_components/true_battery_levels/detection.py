"""What auto-detection found, in plain words, for the config and options forms."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.core import HomeAssistant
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
from .source import find_sources, read_percent, read_reported, read_voltage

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
}


@dataclass
class Detection:
    """Auto-detection result for one device, ignoring any user overrides."""

    integration: str | None = None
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

    # ----- summary shown above the form ------------------------------------

    def summary(self) -> str:
        lines = []
        if self.integration is None:
            return "No battery sensor found for this device yet."
        lines.append(f"- **Integration:** {self.integration}")
        res = self.res
        if res and res.battery_type:
            qty = f"{res.quantity} × " if res.quantity else ""
            lines.append(f"- **Battery:** {qty}{res.battery_type}")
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
    det.voltage = read_voltage(hass, src)
    det.percent = read_percent(hass, src)
    reported_type, reported_qty = read_reported(hass, src)
    det.res = resolve_battery(det.voltage, reported_type, reported_qty, None, None)

    cell = det.res.cell
    cell_voltage = det.voltage / det.res.quantity if det.voltage and det.res.quantity else None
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
