"""Constants for True Battery Levels."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "true_battery_levels"
STORAGE_VERSION = 1

# Config entry types
CONF_ENTRY_TYPE = "entry_type"
ENTRY_TYPE_HUB = "hub"
ENTRY_TYPE_DEVICE = "device"
HUB_UNIQUE_ID = "hub"
NEW_DEVICES_UNIQUE_ID = "new_devices"

CONF_DEVICE_ID = "device_id"
CONF_NAME = "name"

# Device options
CONF_BATTERY_TYPE = "battery_type"
CONF_BATTERY_QUANTITY = "battery_quantity"
CONF_CHEMISTRY = "chemistry"
CONF_REPLACEMENT_MODE = "replacement_mode"

# Hub options
CONF_EXCLUDED_INTEGRATIONS = "excluded_integrations"
CONF_LOW_THRESHOLD = "low_threshold"
CONF_SILENCE_FACTOR = "silence_factor"
CONF_AUTO_ADD = "auto_add"
CONF_DEVICES = "devices"  # options: {device_id: settings}; forms: list of device ids
CONF_IGNORED = "ignored"  # options: device ids left out of discovery

AUTO = "auto"

MODE_DEFAULT = "default"
MODE_AUTO = "auto"
MODE_ASK = "ask"
MODE_OFF = "off"
REPLACEMENT_MODES = [MODE_AUTO, MODE_ASK, MODE_OFF]

# Integrations not offered under Discovered by default (phones, tablets, watches)
DEFAULT_EXCLUDED_INTEGRATIONS = ["mobile_app"]
EXCLUSION_SUGGESTIONS = ["mobile_app", "system_bridge", "hass_agent", "roborock", "reolink"]

DEFAULT_HUB_OPTIONS = {
    CONF_EXCLUDED_INTEGRATIONS: DEFAULT_EXCLUDED_INTEGRATIONS,
    CONF_LOW_THRESHOLD: 15,
    CONF_SILENCE_FACTOR: 1.5,
    CONF_REPLACEMENT_MODE: MODE_AUTO,
    CONF_AUTO_ADD: False,
}

DEFAULT_DEVICE_OPTIONS = {
    CONF_BATTERY_TYPE: AUTO,
    CONF_BATTERY_QUANTITY: 0,
    CONF_CHEMISTRY: AUTO,
    CONF_REPLACEMENT_MODE: MODE_DEFAULT,
    CONF_LOW_THRESHOLD: 0,  # 0 = use the global threshold
}

# Never treat these integrations' entities as a battery source
EXCLUDED_PLATFORMS = {DOMAIN, "battery_notes"}

# Timing
POLL_INTERVAL = timedelta(minutes=5)
STARTUP_GRACE = timedelta(minutes=2)
CHEMISTRY_SETTLE = timedelta(hours=6)
GAP_WINDOW = timedelta(days=14)
MAX_GAPS = 300
MIN_GAPS = 3
MIN_GAP_SECONDS = 60
MIN_SILENT = timedelta(hours=2)
DEFAULT_SILENT = timedelta(hours=24)
LEARNING_PERIOD = timedelta(days=3)  # use the default until this much check-in history is seen
MAX_LEARNED_GAP = timedelta(hours=48)  # longer quiet spells count as outages, not check-ins
RECENT_READINGS = 5
SCAN_DEBOUNCE = 15  # seconds

# Bus events that prove a device is alive (they carry device_id)
SEEN_EVENTS = ("zha_event", "zwave_js_value_notification", "zwave_js_notification")

DATA_MIGRATING = f"{DOMAIN}_migrating"
