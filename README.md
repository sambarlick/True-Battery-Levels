<img src="custom_components/true_battery_levels/brand/icon@2x.png" alt="" width="128">

# True Battery Levels

Accurate battery levels for Home Assistant, calculated from battery voltage instead of trusting each device's own percentage.

Most battery devices convert voltage to a percentage with a straight line, but real batteries don't discharge in a straight line. The result: weeks at 100%, then a device that goes dark with no warning. True Battery Levels uses chemistry-specific discharge curves, detects the chemistry itself, and flags devices that stop responding.

## Features

- **True battery level** from voltage, using curves for alkaline, lithium (1.5 V), NiMH, 3 V lithium coin/CR123A and Li-ion cells
- **Chemistry detection** from a fresh cell's voltage after each battery swap, with a manual override
- **Battery type and count** from the device (Matter, ZHA quirks), voltage inference, or your own setting
- **Battery replacement detection**: Auto, Ask (raises a repair to confirm) or Off, set globally and per device
- **Not responding** detection that learns each device's normal check-in interval
- **Discovery**: new battery devices appear under *Discovered* on Settings → Devices & services
- Entities are added to the existing device, not a new one

## Supported sources

| Integration | Voltage | Notes |
|---|---|---|
| ZHA | `battery_voltage` attribute | 0.1 V resolution |
| Matter | Battery voltage sensor | mV resolution |
| Z-Wave JS | – | Percentage only: replacement and not-responding detection still work |
| Others | If a voltage sensor exists on the device | Add the integration in the settings |

Devices without voltage fall back to their own reported percentage. The `method` attribute shows which was used.

## Installation

1. HACS → three dots → Custom repositories → add this repository as an *Integration*
2. Install **True Battery Levels** and restart Home Assistant
3. Settings → Devices & services → Add integration → **True Battery Levels**
4. Battery devices then appear under *Discovered*. Select **Add** to confirm the detected battery, or **Ignore**

To add a device manually, add the integration again and pick it from the list.

## Entities (per device)

| Entity | Description |
|---|---|
| True battery level | Level from voltage and chemistry |
| Battery voltage | Total battery voltage (diagnostic) |
| Battery chemistry | Detected or set chemistry (diagnostic) |
| Battery last replaced | Timestamp (diagnostic) |
| Battery low | On at or below the low threshold |
| Not responding | On when the device has been quiet for longer than usual |
| Battery replaced | Button to record a replacement manually |

## How chemistry detection works

- **After a swap:** the voltage is read once it has settled (6 hours). Above about 1.68 V per cell it's lithium, above 1.48 V alkaline, above 1.30 V NiMH.
- **Unknown history:** a cell resting at 1.45 V or above can be estimated. Below that, used alkaline and NiMH overlap, so the chemistry stays unknown until the next swap or until you set it.
- Coin cells and CR123A are always treated as 3 V lithium.

## Limitations

- The curves are approximate resting voltages. Brand, temperature and load all shift them.
- Batteries with a flat discharge curve (lithium, NiMH, coin cells) give rougher levels than alkaline.
- Not-responding detection relies on the source integration updating its entities on each report.

## Roadmap

- Learned cutoff voltage per device
- Trend-based "time remaining" in plain words (days, weeks, months)
- Bundled battery library by manufacturer and model
- Import from Battery Notes
