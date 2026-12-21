<img src="custom_components/true_battery_levels/brand/icon@2x.png" alt="" width="128">

# True Battery Levels

Accurate battery levels for Home Assistant, calculated from battery voltage instead of trusting each device's own percentage.

Most battery devices convert voltage to a percentage with a straight line, but real batteries don't discharge in a straight line. The result: weeks at 100%, then a device that goes dark with no warning. True Battery Levels uses chemistry-specific discharge curves, detects the chemistry itself, and flags devices that stop responding.

## Features

- **True battery level** from voltage, using curves for alkaline, lithium (1.5 V), NiMH, 3 V lithium coin/CR123A and Li-ion cells
- **Chemistry detection** from a fresh cell's voltage after each battery swap, with a manual override
- **Battery type and count** looked up automatically from the device itself or the bundled device library, with your own setting taking priority
- **Battery replacement detection**: Auto, Ask (raises a repair to confirm) or Off, set globally and per device
- **Not responding** detection that learns each device's normal check-in interval; no warnings for disabled devices
- **Discovery**: battery devices from any integration are offered in one checklist, from a single *New battery devices found* card under Discovered
- Each battery is its own device, connected via the device it powers

## Works with any integration

Any device with a battery sensor is offered, whatever the protocol: Zigbee (ZHA, Zigbee2MQTT, deCONZ), Matter, Z-Wave, ESPHome, Bluetooth and others. What it can do depends on what the integration exposes:

| The device exposes | You get |
|---|---|
| Battery voltage (a voltage sensor, or a `battery_voltage`/`voltage` attribute) | True level from the chemistry curve |
| Battery percentage only | The device's own percentage, plus replacement and not-responding detection |
| A `last_seen` timestamp sensor (e.g. Zigbee2MQTT, Z-Wave JS) | More reliable not-responding detection |

The `method` attribute on the level sensor shows whether voltage or the device's percentage was used.

Phones and tablets (`mobile_app`) are left out of discovery by default. You can change the exclusion list in the settings, or ignore any device under *Discovered*.

**Zigbee2MQTT:** turn on `last_seen` in Zigbee2MQTT's settings, and enable the voltage entity if it's disabled.

## Installation

1. Install **True Battery Levels** from the Marketplace (or HACS)
2. Settings → Devices & services → Add integration → **True Battery Levels**
3. A checklist of every battery device found appears, all ticked. Untick any you don't want and submit

Everything lives in one entry, with each battery listed under it as its own device.

## Settings

Open the integration's **⚙** for:

- **Add devices**: the checklist of new devices. Devices you left out earlier are listed as *(ignored)*; tick one to add it
- **Battery settings**: choose a battery to set its type, count, chemistry, replacement detection and its own low threshold
- **Global settings**: default low threshold, not-responding factor, default replacement detection, integrations left out of discovery, and automatic adding

New devices show up as a single *New battery devices found* card under Discovered, which opens the same checklist, or are added automatically if you turn that on.

## Removing

- **One battery:** open its device page and delete it. It's left out of discovery from then on; restore it from **Add devices**
- **Everything:** delete the True Battery Levels entry. That removes every battery device, its history and saved model settings

## Devices and entities

Each tracked battery gets its own device, named after the device it powers (for example *Lounge Dimmer Battery*), connected via that device and placed in the same area.

| Entity | Description |
|---|---|
| True level | Level from voltage and chemistry |
| Voltage | Total battery voltage (diagnostic) |
| Chemistry | Detected or set chemistry (diagnostic) |
| Type | Battery type, e.g. AAA or CR2450, or the cell class if the size is unknown (diagnostic) |
| Quantity | Number of batteries (diagnostic) |
| Last replaced | Timestamp (diagnostic) |
| Low | On at or below the low threshold |
| Not responding | On when the device has been quiet for longer than usual |
| Replaced | Button to record a replacement manually |

## How chemistry detection works

- **After a swap:** the voltage is read once it has settled (6 hours). Above about 1.68 V per cell it's lithium, above 1.48 V alkaline, above 1.30 V NiMH.
- **Unknown history:** a cell resting at 1.45 V or above can be estimated. Below that, used alkaline and NiMH overlap, so the chemistry stays unknown until the next swap or until you set it.
- Coin cells and CR123A are always treated as 3 V lithium.

## How the battery type is found

In order of priority:

1. Your own setting on the device
2. Your saved model settings: when you set a battery by hand, you can save it for every device of the same manufacturer and model (stored on your system only)
3. The device itself (Matter devices, and ZHA devices with a quirk that reports it)
4. Battery Notes' battery type entities, if you happen to have it installed (optional, never required)
5. The bundled device library, matched on manufacturer and model
6. Voltage, which tells the cell class (1.5 V or 3 V lithium) but not the exact size

If the count doesn't fit the voltage (two cells wired in parallel, for example), the series count is worked out from the voltage for the level calculation.

## Growing the device library

When a device's battery isn't in the bundled library, its settings page shows a **Suggest this device for the library** link. It opens a pre-filled GitHub issue with the manufacturer, model and battery. Nothing is sent automatically: you review it and submit it yourself.

## Limitations

- The curves are approximate resting voltages. Brand, temperature and load all shift them.
- Batteries with a flat discharge curve (lithium, NiMH, coin cells) give rougher levels than alkaline.
- Not-responding detection relies on the source integration updating its entities on each report.

## Roadmap

- Learned cutoff voltage per device
- Trend-based "time remaining" in plain words (days, weeks, months)
- Grow the device library
