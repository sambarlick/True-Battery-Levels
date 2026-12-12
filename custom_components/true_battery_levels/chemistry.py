"""Battery chemistry curves, detection and battery-type resolution.

Curves are approximate resting voltages per cell, as typically reported by
low-power sensors. They are a starting point: real cells vary by brand,
temperature and load.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

# Cell classes (nominal voltage families)
CELL_1V5 = "1v5"
CELL_3V = "3v_lithium"
CELL_LI_ION = "li_ion"

# Chemistries
CHEM_ALKALINE = "alkaline"
CHEM_LITHIUM = "lithium"
CHEM_NIMH = "nimh"
CHEM_LI_MNO2 = "lithium_mno2"
CHEM_LI_ION = "li_ion"
CHEM_UNKNOWN = "unknown"

ALL_CHEMISTRIES = [
    CHEM_ALKALINE,
    CHEM_LITHIUM,
    CHEM_NIMH,
    CHEM_LI_MNO2,
    CHEM_LI_ION,
    CHEM_UNKNOWN,
]
# Chemistries a user can pick for 1.5 V cells
USER_CHEMISTRIES = [CHEM_ALKALINE, CHEM_LITHIUM, CHEM_NIMH]

BATTERY_TYPES: dict[str, str] = {
    "AAAA": CELL_1V5,
    "AAA": CELL_1V5,
    "AA": CELL_1V5,
    "C": CELL_1V5,
    "D": CELL_1V5,
    "N": CELL_1V5,
    "CR1632": CELL_3V,
    "CR2016": CELL_3V,
    "CR2025": CELL_3V,
    "CR2032": CELL_3V,
    "CR2430": CELL_3V,
    "CR2450": CELL_3V,
    "CR2477": CELL_3V,
    "CR123A": CELL_3V,
    "CR2": CELL_3V,
    "Li-ion": CELL_LI_ION,
}

# (volts per cell, percent), highest first
CURVES: dict[str, list[tuple[float, float]]] = {
    CHEM_ALKALINE: [
        (1.60, 100), (1.50, 90), (1.40, 75), (1.30, 55), (1.25, 40),
        (1.20, 25), (1.15, 15), (1.10, 8), (1.05, 3), (1.00, 0),
    ],
    CHEM_LITHIUM: [
        (1.80, 100), (1.70, 95), (1.60, 80), (1.50, 50), (1.45, 30),
        (1.40, 15), (1.30, 5), (1.20, 0),
    ],
    CHEM_NIMH: [
        (1.40, 100), (1.35, 95), (1.30, 85), (1.27, 70), (1.25, 55),
        (1.22, 40), (1.20, 25), (1.15, 12), (1.10, 5), (1.00, 0),
    ],
    CHEM_LI_MNO2: [
        (3.20, 100), (3.00, 90), (2.95, 80), (2.90, 65), (2.85, 50),
        (2.80, 35), (2.70, 20), (2.60, 10), (2.50, 5), (2.40, 0),
    ],
    CHEM_LI_ION: [
        (4.20, 100), (4.10, 90), (4.00, 80), (3.90, 65), (3.80, 50),
        (3.75, 40), (3.70, 30), (3.65, 20), (3.60, 10), (3.50, 5), (3.30, 0),
    ],
}

# Fresh-cell voltage thresholds for 1.5 V cells, checked in order
FRESH_THRESHOLDS = ((1.68, CHEM_LITHIUM), (1.48, CHEM_ALKALINE), (1.30, CHEM_NIMH))

# Minimum per-cell rise over recent readings that counts as a battery swap
VOLTAGE_JUMP = {CELL_1V5: 0.15, CELL_3V: 0.25, CELL_LI_ION: 0.3}
PERCENT_JUMP = 30


def _interpolate(points: list[tuple[float, float]], volts: float) -> float:
    if volts >= points[0][0]:
        return 100.0
    if volts <= points[-1][0]:
        return 0.0
    for (v_hi, p_hi), (v_lo, p_lo) in zip(points, points[1:]):
        if v_lo <= volts <= v_hi:
            return p_lo + (p_hi - p_lo) * (volts - v_lo) / (v_hi - v_lo)
    return 0.0


def curve_percent(
    chemistry: str, cell_voltage: float, cutoff: float | None = None
) -> float | None:
    """Return percent for a per-cell voltage, optionally rescaled to a cutoff."""
    points = CURVES.get(chemistry)
    if points is None:
        return None
    raw = _interpolate(points, cell_voltage)
    if cutoff is not None:
        floor = _interpolate(points, cutoff)
        if floor >= 100:
            return 0.0
        raw = max(0.0, (raw - floor) / (100 - floor) * 100)
    return round(raw, 1)


def detect_fresh(cell_voltage: float) -> str | None:
    """Classify a freshly inserted 1.5 V cell by its voltage."""
    for threshold, chemistry in FRESH_THRESHOLDS:
        if cell_voltage >= threshold:
            return chemistry
    return None


def estimate_in_use(cell_voltage: float) -> str | None:
    """Best guess for a 1.5 V cell of unknown age. None when ambiguous."""
    if cell_voltage >= 1.65:
        return CHEM_LITHIUM  # alkaline and NiMH don't sit this high once in use
    if cell_voltage >= 1.45:
        return CHEM_ALKALINE  # NiMH doesn't rest this high after settling
    return None  # used alkaline and NiMH overlap here


def parse_battery_type(text: str | None) -> str | None:
    """Pull a known battery type out of free text (e.g. '2x AAA', 'CR2032')."""
    if not text:
        return None
    upper = str(text).upper().strip()
    if re.search(r"LI[\s-]?ION", upper):
        return "Li-ion"
    for key in sorted(BATTERY_TYPES, key=len, reverse=True):
        if len(key) == 1:
            if upper == key:
                return key
            continue
        if re.search(rf"(?<![A-Z0-9]){re.escape(key.upper())}(?![A-Z0-9])", upper):
            return key
    return None


@dataclass
class Resolution:
    """Resolved battery type, quantity and cell class, with where each came from."""

    battery_type: str | None = None
    type_source: str | None = None
    quantity: int | None = None
    quantity_source: str | None = None
    cell: str | None = None


def _infer_cell(voltage: float, quantity: int | None) -> tuple[str | None, int | None]:
    if quantity:
        per_cell = voltage / quantity
        if 0.9 <= per_cell <= 1.9:
            return CELL_1V5, None
        if 2.3 <= per_cell <= 3.4:
            return CELL_3V, None
        return None, None
    if 0.9 <= voltage <= 1.9:
        return CELL_1V5, 1
    # 2.0-3.5 V could be 2x 1.5 V or 1x 3 V lithium: too ambiguous to guess
    return None, None


def resolve_battery(
    voltage: float | None,
    reported_type: str | None,
    reported_quantity: int | None,
    user_type: str | None,
    user_quantity: int | None,
) -> Resolution:
    """Resolve type and count: user, then device, then voltage inference."""
    res = Resolution()
    if user_type:
        res.battery_type, res.type_source = user_type, "user"
    elif reported_type:
        res.battery_type, res.type_source = reported_type, "device"

    if user_quantity:
        res.quantity, res.quantity_source = user_quantity, "user"
    elif reported_quantity:
        res.quantity, res.quantity_source = reported_quantity, "device"

    res.cell = BATTERY_TYPES.get(res.battery_type) if res.battery_type else None

    if res.cell is None and voltage is not None:
        cell, qty = _infer_cell(voltage, res.quantity)
        if cell:
            res.cell = cell
            res.type_source = res.type_source or "inferred"
        if res.quantity is None and qty:
            res.quantity, res.quantity_source = qty, "inferred"
    elif res.cell and res.quantity is None:
        if res.cell == CELL_1V5 and voltage:
            res.quantity = max(1, round(voltage / 1.35))
        else:
            res.quantity = 1
        res.quantity_source = "inferred"
    return res
