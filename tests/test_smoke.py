"""Tests for True Battery Levels (single entry owning all battery devices)."""

from datetime import timedelta

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

DOMAIN = "true_battery_levels"
HUB_OPTIONS = {
    "excluded_integrations": ["mobile_app"], "low_threshold": 15,
    "silence_factor": 1.5, "replacement_mode": "auto", "auto_add": False,
}
AUTO = {"battery_type": "auto", "battery_quantity": 0, "chemistry": "auto",
        "replacement_mode": "default", "low_threshold": 0}


def make_device(hass, ident, name, platform="zha", manufacturer=None, model=None,
                state="50", attrs=None, voltage_entity=None):
    src = next((e for e in hass.config_entries.async_entries(platform)), None)
    if src is None:
        src = MockConfigEntry(domain=platform)
        src.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id, identifiers={(platform, ident)}, name=name,
        manufacturer=manufacturer, model=model)
    er.async_get(hass).async_get_or_create(
        "sensor", platform, f"{ident}-battery", device_id=dev.id,
        original_device_class="battery", suggested_object_id=f"{ident}_src_battery")
    hass.states.async_set(f"sensor.{ident}_src_battery", state, {"device_class": "battery", **(attrs or {})})
    return dev


async def setup_hub(hass, devices=(), options=None):
    hub = MockConfigEntry(
        domain=DOMAIN, unique_id="hub", data={"entry_type": "hub"},
        options={**HUB_OPTIONS, **(options or {}),
                 "devices": {d.id: dict(AUTO) for d in devices}, "ignored": []})
    hub.add_to_hass(hass)
    assert await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    return hub


async def start(hass):
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    # New devices are picked up after a short debounce
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=20))
    await hass.async_block_till_done()


async def open_battery_settings(hass, hub, device):
    result = await hass.config_entries.options.async_init(hub.entry_id)
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "pick"})
    return await hass.config_entries.options.async_configure(result["flow_id"], {"device_id": device.id})


def device_ids(hub):
    return set(hub.options["devices"])


# ----------------------------------------------------------------------------- setup


async def test_first_run_checklist_adds_and_ignores(hass):
    a = make_device(hass, "a", "Door A")
    b = make_device(hass, "b", "Door B")
    phone = make_device(hass, "p", "Phone", platform="mobile_app")

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user" and result["description_placeholders"]["count"] == "2"
    labels = [o["label"] for o in result["data_schema"].schema["devices"].config["options"]]
    assert labels == ["Door A", "Door B"]  # phone excluded
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": [a.id]})
    assert result["type"] == "create_entry"
    hub = result["result"]
    await hass.async_block_till_done()

    assert device_ids(hub) == {a.id} and hub.options["ignored"] == [b.id]
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    battery = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, a.id)})
    assert battery.name == "Door A Battery" and battery.via_device_id == a.id
    assert hass.states.get("sensor.door_a_battery_true_level") is not None


async def test_single_card_then_add_and_restore_ignored(hass):
    a = make_device(hass, "a", "Door A")
    hub = await setup_hub(hass, [a])
    b = make_device(hass, "b", "Door B")
    c = make_device(hass, "c", "Door C")
    await start(hass)

    cards = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["title_placeholders"]["name"] for f in cards] == ["New battery devices found"]
    result = await hass.config_entries.flow.async_configure(cards[0]["flow_id"], {"devices": [b.id]})
    assert result["type"] == "abort" and result["reason"] == "devices_added"
    await hass.async_block_till_done()
    assert device_ids(hub) == {a.id, b.id} and hub.options["ignored"] == [c.id]

    # Add devices offers the ignored one, unticked; ticking it adds it
    result = await hass.config_entries.options.async_init(hub.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_devices"})
    labels = [o["label"] for o in result["data_schema"].schema["devices"].config["options"]]
    assert labels == ["Door C (ignored)"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"devices": [c.id]})
    await hass.async_block_till_done()
    assert device_ids(hub) == {a.id, b.id, c.id} and hub.options["ignored"] == []
    assert hass.states.get("sensor.door_c_battery_true_level") is not None


async def test_auto_add(hass):
    hub = await setup_hub(hass, options={"auto_add": True})
    new = make_device(hass, "n", "New Sensor")
    await start(hass)
    await hass.async_block_till_done()
    assert new.id in device_ids(hub)
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


# ----------------------------------------------------------------------------- settings


async def test_battery_settings_threshold_and_model_memory(hass):
    a = make_device(hass, "a", "Hall Motion", manufacturer="Acme", model="Motion One", attrs={"battery_voltage": 2.5})
    b = make_device(hass, "b", "Study Motion", manufacturer="Acme", model="Motion One", attrs={"battery_voltage": 2.5})
    hub = await setup_hub(hass, [a, b])
    assert hass.states.get("sensor.study_motion_battery_type").state == "unknown"

    result = await open_battery_settings(hass, hub, a)
    assert result["step_id"] == "device"
    assert "apply_to_model" in result["data_schema"].schema
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "battery_type": "AAA", "battery_quantity": "2", "chemistry": "alkaline",
        "replacement_mode": "default", "low_threshold": 50, "apply_to_model": True})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()

    assert hub.options["devices"][a.id]["low_threshold"] == 50
    assert "apply_to_model" not in hub.options["devices"][a.id]
    # Device B uses the saved model, device A warns at 40%
    assert hass.states.get("sensor.study_motion_battery_type").state == "AAA"
    assert hass.states.get("sensor.study_motion_battery_quantity").attributes["source"] == "your saved model"
    level = float(hass.states.get("sensor.hall_motion_battery_true_level").state)
    assert 15 < level < 50  # 1.25 V alkaline: above the global 15%, below this device's 50%
    assert hass.states.get("binary_sensor.hall_motion_battery_low").state == "on"


async def test_global_settings_keep_devices(hass):
    a = make_device(hass, "a", "Door A")
    hub = await setup_hub(hass, [a])
    result = await hass.config_entries.options.async_init(hub.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "hub"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**HUB_OPTIONS, "low_threshold": 20})
    await hass.async_block_till_done()
    assert hub.options["low_threshold"] == 20 and device_ids(hub) == {a.id}


async def test_form_shows_auto_results(hass):
    fp = make_device(hass, "fp", "Presence", attrs={"battery_voltage": 3.05, "battery_quantity": 1}, state="100")
    hub = await setup_hub(hass, [fp])
    result = await open_battery_settings(hass, hub, fp)
    labels = {str(k): v.config["options"][0]["label"] for k, v in result["data_schema"].schema.items()
              if hasattr(v, "config") and "options" in v.config}
    assert labels["battery_type"] == "Auto: 3 V lithium, size unknown"
    assert labels["chemistry"] == "Auto: Lithium 3 V (set by cell type)"
    assert "True level now:** 92%" in result["description_placeholders"]["detected"]


# ----------------------------------------------------------------------------- behaviour


async def test_swap_detection_and_chemistry(hass, freezer):
    attrs = {"battery_voltage": 1.2, "battery_size": "AAA", "battery_quantity": 1}
    d = make_device(hass, "l", "Lounge Dimmer", state="49", attrs=attrs)
    await setup_hub(hass, [d])
    level = hass.states.get("sensor.lounge_dimmer_battery_true_level")
    assert level.attributes["method"] == "device" and float(level.state) == 49

    hass.states.async_set("sensor.l_src_battery", "100", {"device_class": "battery", **attrs, "battery_voltage": 1.6})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.lounge_dimmer_battery_last_replaced").state not in ("unknown", "unavailable")
    assert hass.states.get("sensor.lounge_dimmer_battery_true_level").attributes["chemistry_source"] == "provisional"

    freezer.tick(timedelta(hours=7))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    chem = hass.states.get("sensor.lounge_dimmer_battery_chemistry")
    assert chem.state == "alkaline" and chem.attributes["source"] == "detected"


async def test_ask_mode_repair(hass):
    attrs = {"battery_voltage": 1.25, "battery_size": "AAA", "battery_quantity": 1}
    d = make_device(hass, "l", "Lounge Dimmer", attrs=attrs)
    hub = await setup_hub(hass, [d], options={"replacement_mode": "ask"})
    hass.states.async_set("sensor.l_src_battery", "100", {"device_class": "battery", **attrs, "battery_voltage": 1.6})
    await hass.async_block_till_done()
    issues = [i for (dom, i) in ir.async_get(hass).issues if dom == DOMAIN and i.startswith("replaced_")]
    assert len(issues) == 1
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issues[0])
    assert issue.data == {"entry_id": hub.entry_id, "device_id": d.id}


async def test_silence_learning(hass, freezer):
    attrs = {"battery_voltage": 1.2, "battery_size": "AAA", "battery_quantity": 1}
    d = make_device(hass, "l", "Lounge Dimmer", attrs=attrs)
    await setup_hub(hass, [d])
    for _ in range(75):  # past the 3-day learning period
        freezer.tick(timedelta(hours=1))
        hass.states.async_set("sensor.l_src_battery", "49", {"device_class": "battery", **attrs})
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    nr = hass.states.get("binary_sensor.lounge_dimmer_battery_not_responding")
    assert nr.state == "off" and nr.attributes["threshold_hours"] == 2.0
    freezer.tick(timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.lounge_dimmer_battery_not_responding").state == "on"
    assert f"silent_{d.id}" in [i for (dom, i) in ir.async_get(hass).issues if dom == DOMAIN]


async def test_z2m_style_device(hass):
    d = make_device(hass, "z", "Hall Sensor", platform="mqtt", state="100")
    reg = er.async_get(hass)
    reg.async_get_or_create("sensor", "mqtt", "z_voltage", device_id=d.id, original_device_class="voltage", suggested_object_id="z_voltage")
    hass.states.async_set("sensor.z_voltage", "2950", {"device_class": "voltage", "unit_of_measurement": "mV"})
    hub = await setup_hub(hass, [d])
    hub_options = {**hub.options, "devices": {d.id: {**AUTO, "battery_type": "CR2450", "battery_quantity": 1}}}
    hass.config_entries.async_update_entry(hub, options=hub_options)
    await hass.async_block_till_done()
    level = hass.states.get("sensor.hall_sensor_battery_true_level")
    assert level.attributes["method"] == "voltage" and level.attributes["cell_voltage"] == 2.95
    assert float(level.state) < 100


async def test_library_and_battery_notes(hass):
    from custom_components.true_battery_levels.detection import async_detect
    from custom_components.true_battery_levels.library import DATA_LIBRARY, Library
    hass.data[DATA_LIBRARY] = Library([
        {"manufacturer": "Aqara", "model": "Presence Multi-Sensor FP300", "battery_type": "CR2450", "battery_quantity": 2},
    ])
    fp = make_device(hass, "fp", "Presence", manufacturer="Aqara", model="Presence Multi-Sensor FP300",
                     attrs={"battery_voltage": 3.05}, state="100")
    det = await async_detect(hass, fp.id)
    assert det.res.battery_type == "CR2450" and det.res.quantity == 2 and det.res.series == 1
    assert 80 < det.level < 100

    unknown = make_device(hass, "u", "Mystery", attrs={"battery_voltage": 2.9})
    notes = MockConfigEntry(domain="battery_notes"); notes.add_to_hass(hass)
    er.async_get(hass).async_get_or_create("sensor", "battery_notes", "u-type", device_id=unknown.id, suggested_object_id="mystery_battery_type_notes")
    hass.states.async_set("sensor.mystery_battery_type_notes", "2× AAA", {})
    det = await async_detect(hass, unknown.id)
    assert det.res.battery_type == "AAA" and det.res.quantity == 2 and det.res.type_source == "battery_notes"


async def test_device_and_area(hass):
    area = ar.async_get(hass).async_create("Lounge")
    d = make_device(hass, "l", "Lounge Dimmer", attrs={"battery_voltage": 1.3, "battery_size": "AAA", "battery_quantity": 1})
    dr.async_get(hass).async_update_device(d.id, area_id=area.id)
    await setup_hub(hass, [d])
    battery = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, d.id)})
    assert battery.area_id == area.id and battery.via_device_id == d.id
    ids = {e.entity_id for e in er.async_entries_for_device(er.async_get(hass), battery.id)}
    assert {"sensor.lounge_dimmer_battery_true_level", "sensor.lounge_dimmer_battery_type",
            "sensor.lounge_dimmer_battery_quantity", "button.lounge_dimmer_battery_replaced"} <= ids


# ----------------------------------------------------------------------------- removal and migration


async def test_delete_device_from_device_page(hass, hass_ws_client):
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "config", {})
    a = make_device(hass, "a", "Door A")
    b = make_device(hass, "b", "Door B")
    hub = await setup_hub(hass, [a, b])
    battery = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, a.id)})
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "config/device_registry/remove_config_entry",
                            "config_entry_id": hub.entry_id, "device_id": battery.id})
    response = await client.receive_json()
    assert response["success"], response
    await hass.async_block_till_done()
    assert device_ids(hub) == {b.id} and hub.options["ignored"] == [a.id]


async def test_delete_entry_removes_everything(hass):
    a = make_device(hass, "a", "Door A")
    hub = await setup_hub(hass, [a])
    await hass.config_entries.async_remove(hub.entry_id)
    await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN, include_ignore=True) == []
    assert dr.async_get(hass).async_get_device(identifiers={(DOMAIN, a.id)}) is None


async def test_migrates_old_per_device_entries(hass):
    a = make_device(hass, "a", "Door A")
    b = make_device(hass, "b", "Door B")
    old_a = MockConfigEntry(domain=DOMAIN, unique_id=a.id, title="Door A",
                            data={"entry_type": "device", "device_id": a.id},
                            options={**AUTO, "chemistry": "nimh"})
    old_a.add_to_hass(hass)
    ignored_b = MockConfigEntry(domain=DOMAIN, unique_id=b.id, title="Door B", source="ignore", data={})
    ignored_b.add_to_hass(hass)
    hub = MockConfigEntry(domain=DOMAIN, unique_id="hub", data={"entry_type": "hub"}, options=dict(HUB_OPTIONS))
    hub.add_to_hass(hass)
    assert await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()

    entries = hass.config_entries.async_entries(DOMAIN, include_ignore=True)
    assert [e.entry_id for e in entries] == [hub.entry_id]
    assert hub.options["devices"][a.id]["chemistry"] == "nimh"
    assert hub.options["ignored"] == [b.id]
    assert hass.states.get("sensor.door_a_battery_true_level") is not None


# ----------------------------------------------------------------------------- disabled devices


async def _go_silent(hass, freezer, d):
    attrs = {"battery_voltage": 1.2, "battery_size": "AAA", "battery_quantity": 1}
    for _ in range(75):  # past the 3-day learning period
        freezer.tick(timedelta(hours=1))
        hass.states.async_set("sensor.l_src_battery", "49", {"device_class": "battery", **attrs})
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    freezer.tick(timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is not None


async def test_disabled_device_clears_not_responding(hass, freezer):
    d = make_device(hass, "l", "Lounge Dimmer", attrs={"battery_voltage": 1.2})
    await setup_hub(hass, [d])
    await _go_silent(hass, freezer, d)
    dr.async_get(hass).async_update_device(d.id, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is None
    # Stays cleared on later checks
    freezer.tick(timedelta(hours=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is None


async def test_disabled_battery_monitor_clears_not_responding(hass, freezer):
    d = make_device(hass, "l", "Lounge Dimmer", attrs={"battery_voltage": 1.2})
    await setup_hub(hass, [d])
    await _go_silent(hass, freezer, d)
    monitor = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, d.id)})
    dr.async_get(hass).async_update_device(monitor.id, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is None


async def test_old_repair_cleared_at_start_for_disabled_device(hass):
    d = make_device(hass, "l", "Lounge Dimmer")
    dr.async_get(hass).async_update_device(d.id, disabled_by=dr.DeviceEntryDisabler.USER)
    ir.async_create_issue(hass, DOMAIN, f"silent_{d.id}", is_fixable=False,
                          severity=ir.IssueSeverity.WARNING, translation_key="device_silent",
                          translation_placeholders={"name": "Lounge Dimmer"})
    await setup_hub(hass, [d])
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is None


async def test_removed_device_repairs_cleared(hass):
    a = make_device(hass, "a", "Door A")
    for issue_id in ("silent_gone123", "replaced_gone123_1700000000"):
        ir.async_create_issue(hass, DOMAIN, issue_id, is_fixable=False,
                              severity=ir.IssueSeverity.WARNING, translation_key="device_silent",
                              translation_placeholders={"name": "Gone"})
    await setup_hub(hass, [a])
    ours = [i for (dom, i) in ir.async_get(hass).issues if dom == DOMAIN]
    assert "silent_gone123" not in ours and "replaced_gone123_1700000000" not in ours


# ----------------------------------------------------------------------------- sleepy devices


def _zwave_window(hass, ident="w", name="Dining Window"):
    d = make_device(hass, ident, name, platform="zwave_js")
    er.async_get(hass).async_get_or_create(
        "sensor", "zwave_js", f"{ident}-last-seen", device_id=d.id,
        original_device_class="timestamp", translation_key="last_seen",
        suggested_object_id=f"{ident}_last_seen")
    return d


def _seen(hass, ident="w"):
    hass.states.async_set(f"sensor.{ident}_last_seen", dt_util.utcnow().isoformat(), {"device_class": "timestamp"})


async def _tick(hass, freezer, delta):
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_sleepy_device_not_flagged_after_a_few_quick_reports(hass, freezer):
    d = _zwave_window(hass)
    _seen(hass)
    await setup_hub(hass, [d])
    await _tick(hass, freezer, timedelta(minutes=5))
    # Opened and closed a few times, minutes apart
    for _ in range(4):
        _seen(hass)
        await _tick(hass, freezer, timedelta(minutes=10))
    # Then a normal quiet night and day
    await _tick(hass, freezer, timedelta(hours=13))
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is None


async def test_long_normal_gap_is_learned(hass, freezer):
    d = _zwave_window(hass)
    _seen(hass)
    await setup_hub(hass, [d])
    # Four days of check-ins every 13 hours, with quick bursts in between
    for _ in range(8):
        await _tick(hass, freezer, timedelta(hours=13))
        _seen(hass)
        await _tick(hass, freezer, timedelta(minutes=5))
        _seen(hass)
        await _tick(hass, freezer, timedelta(minutes=5))
    nr = hass.states.get("binary_sensor.dining_window_battery_not_responding")
    assert nr.state == "off" and nr.attributes["threshold_hours"] >= 19
    # A really dead device is still flagged
    await _tick(hass, freezer, timedelta(hours=30))
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is not None


async def test_last_seen_sensor_wins_over_reloaded_states(hass, freezer):
    d = _zwave_window(hass)
    old = (dt_util.utcnow() - timedelta(days=5)).isoformat()
    hass.states.async_set("sensor.w_last_seen", old, {"device_class": "timestamp"})
    await setup_hub(hass, [d])
    await _tick(hass, freezer, timedelta(minutes=5))
    # A reload rewrites the battery state, but the device itself said nothing
    hass.states.async_set("sensor.w_src_battery", "50", {"device_class": "battery"}, force_update=True)
    await _tick(hass, freezer, timedelta(minutes=5))
    nr = hass.states.get("binary_sensor.dining_window_battery_not_responding")
    assert nr.attributes["last_seen"] == old and nr.state == "on"


async def test_never_seen_device_flagged_across_restarts(hass, freezer):
    d = make_device(hass, "p", "Patio Door", state="unavailable")
    hub = await setup_hub(hass, [d])
    await _tick(hass, freezer, timedelta(hours=20))
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is None
    # A reload used to restart the 24-hour clock for a device that never reported
    assert await hass.config_entries.async_reload(hub.entry_id)
    await hass.async_block_till_done()
    await _tick(hass, freezer, timedelta(hours=5))
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}") is not None


async def test_not_responding_repair_links_both_devices(hass, freezer):
    d = make_device(hass, "l", "Lounge Dimmer", attrs={"battery_voltage": 1.2})
    await setup_hub(hass, [d])
    await _go_silent(hass, freezer, d)
    monitor = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, d.id)})
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"silent_{d.id}")
    assert issue.translation_placeholders == {
        "name": "Lounge Dimmer",
        "device_url": f"/config/devices/device/{d.id}",
        "monitor_name": "Lounge Dimmer Battery",
        "monitor_url": f"/config/devices/device/{monitor.id}",
    }


async def test_not_responding_repair_menu(hass, freezer):
    from homeassistant.components.repairs import repairs_flow_manager
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "repairs", {})
    d = make_device(hass, "l", "Lounge Dimmer", attrs={"battery_voltage": 1.2})
    await setup_hub(hass, [d])
    await _go_silent(hass, freezer, d)
    monitor = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, d.id)})
    manager = repairs_flow_manager(hass)
    issue_id = f"silent_{d.id}"

    flow = await manager.async_init(DOMAIN, data={"issue_id": issue_id})
    assert flow["type"] == "menu" and list(flow["menu_options"]) == ["open_monitor", "open_device", "ignore"]
    assert flow["description_placeholders"]["monitor_name"] == "Lounge Dimmer Battery"

    result = await manager.async_configure(flow["flow_id"], {"next_step_id": "open_monitor"})
    assert result["type"] == "abort" and result["reason"] == "open_monitor"
    assert result["description_placeholders"]["monitor_url"] == f"/config/devices/device/{monitor.id}"
    # Opening a device leaves the repair in place
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and not issue.dismissed_version

    flow = await manager.async_init(DOMAIN, data={"issue_id": issue_id})
    result = await manager.async_configure(flow["flow_id"], {"next_step_id": "ignore"})
    assert result["reason"] == "ignored"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id).dismissed_version
