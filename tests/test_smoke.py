from datetime import timedelta

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

DOMAIN = "true_battery_levels"


async def _make_device(hass):
    src_entry = MockConfigEntry(domain="zha")
    src_entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=src_entry.entry_id,
        identifiers={("zha", "00:11")},
        name="Lounge Dimmer",
    )
    er.async_get(hass).async_get_or_create(
        "sensor", "zha", "00:11-battery", device_id=dev.id,
        original_device_class="battery", suggested_object_id="lounge_dimmer_battery",
    )
    hass.states.async_set(
        "sensor.lounge_dimmer_battery", "49",
        {"device_class": "battery", "battery_voltage": 1.2, "battery_size": "AAA", "battery_quantity": 1},
    )
    return dev


async def test_full_flow(hass, freezer):
    dev = await _make_device(hass)

    # First setup: checklist with the device ticked
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": [dev.id]})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()

    level = hass.states.get("sensor.lounge_dimmer_battery_true_level")
    print("level:", level.state, dict(level.attributes))
    # 1.2 V single AAA: ambiguous chemistry -> falls back to device %
    assert level.attributes["method"] == "device"
    assert float(level.state) == 49

    # Battery swap: fresh alkaline
    hass.states.async_set(
        "sensor.lounge_dimmer_battery", "100",
        {"device_class": "battery", "battery_voltage": 1.6, "battery_size": "AAA", "battery_quantity": 1},
    )
    await hass.async_block_till_done()
    # Second reading needed? first reading established 'recent' only if it was processed
    replaced = hass.states.get("sensor.lounge_dimmer_battery_last_replaced")
    level = hass.states.get("sensor.lounge_dimmer_battery_true_level")
    print("replaced:", replaced.state, "level:", level.state, dict(level.attributes))
    assert replaced.state not in ("unknown", "unavailable")
    assert level.attributes["chemistry_source"] == "provisional"
    assert level.attributes["method"] == "voltage"

    # After settle period, chemistry is detected
    freezer.tick(timedelta(hours=7))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    chem = hass.states.get("sensor.lounge_dimmer_battery_chemistry")
    print("chem:", chem.state, dict(chem.attributes))
    assert chem.state == "alkaline"
    assert chem.attributes["source"] == "detected"

    # Button
    await hass.services.async_call("button", "press", {"entity_id": "button.lounge_dimmer_battery_replaced"}, blocking=True)
    nr = hass.states.get("binary_sensor.lounge_dimmer_battery_not_responding")
    low = hass.states.get("binary_sensor.lounge_dimmer_battery_low")
    print("not_responding:", nr.state, dict(nr.attributes), "low:", low.state)

    # Options flow for device
    entry = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "device")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "device"
    print("detected:", result["description_placeholders"])
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"battery_type": "AAA", "battery_quantity": "1", "chemistry": "nimh", "replacement_mode": "ask"},
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    chem = hass.states.get("sensor.lounge_dimmer_battery_chemistry")
    assert chem.state == "nimh"


async def test_ask_mode_and_silence(hass, freezer):
    from homeassistant.helpers import issue_registry as ir
    dev = await _make_device(hass)
    hub = MockConfigEntry(domain=DOMAIN, unique_id="hub", data={"entry_type": "hub"},
                          options={"excluded_integrations": ["mobile_app"], "low_threshold": 15, "silence_factor": 1.5, "replacement_mode": "ask"})
    hub.add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, unique_id=dev.id, data={"entry_type": "device", "device_id": dev.id},
                            options={"battery_type": "auto", "battery_quantity": 0, "chemistry": "alkaline", "replacement_mode": "default"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()

    hass.states.async_set("sensor.lounge_dimmer_battery", "49",
        {"device_class": "battery", "battery_voltage": 1.25, "battery_size": "AAA", "battery_quantity": 1})
    await hass.async_block_till_done()
    hass.states.async_set("sensor.lounge_dimmer_battery", "100",
        {"device_class": "battery", "battery_voltage": 1.6, "battery_size": "AAA", "battery_quantity": 1})
    await hass.async_block_till_done()
    issues = [i for (d, i) in ir.async_get(hass).issues if d == DOMAIN]
    print("issues:", issues)
    assert any(i.startswith("replaced_") for i in issues)

    # Silence: never seen -> default 24 h
    freezer.tick(timedelta(hours=25))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    nr = hass.states.get("binary_sensor.lounge_dimmer_battery_not_responding")
    print("nr:", nr.state)
    assert nr.state == "on"
    issues = [i for (d, i) in ir.async_get(hass).issues if d == DOMAIN]
    assert f"silent_{dev.id}" in issues


async def test_learns_checkin_interval(hass, freezer):
    dev = await _make_device(hass)
    hub = MockConfigEntry(domain=DOMAIN, unique_id="hub", data={"entry_type": "hub"},
                          options={"excluded_integrations": ["mobile_app"], "low_threshold": 15, "silence_factor": 1.5, "replacement_mode": "auto"})
    hub.add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, unique_id=dev.id, data={"entry_type": "device", "device_id": dev.id},
                            options={"battery_type": "auto", "battery_quantity": 0, "chemistry": "auto", "replacement_mode": "default"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    attrs = {"device_class": "battery", "battery_voltage": 1.2, "battery_size": "AAA", "battery_quantity": 1}

    # Device checks in hourly (same value: only last_reported changes)
    for _ in range(6):
        freezer.tick(timedelta(hours=1))
        hass.states.async_set("sensor.lounge_dimmer_battery", "49", attrs)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    nr = hass.states.get("binary_sensor.lounge_dimmer_battery_not_responding")
    print("learned:", dict(nr.attributes))
    assert nr.attributes["learned_gaps"] >= 3
    assert nr.attributes["threshold_hours"] == 2.0  # max(2 h floor, 1 h x 1.5)
    assert nr.state == "off"

    # Goes quiet for 3 h -> flagged
    freezer.tick(timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.lounge_dimmer_battery_not_responding").state == "on"

    # Reports again -> cleared
    freezer.tick(timedelta(minutes=1))
    hass.states.async_set("sensor.lounge_dimmer_battery", "49", attrs)
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.lounge_dimmer_battery_not_responding").state == "off"


async def test_any_integration_z2m_style(hass, freezer):
    """MQTT device with a mV voltage sensor and a last_seen sensor, plus an excluded phone."""
    mqtt_entry = MockConfigEntry(domain="mqtt"); mqtt_entry.add_to_hass(hass)
    reg, dreg = er.async_get(hass), dr.async_get(hass)
    dev = dreg.async_get_or_create(config_entry_id=mqtt_entry.entry_id, identifiers={("mqtt", "z2m_0xabc")}, name="Hall Sensor")
    reg.async_get_or_create("sensor", "mqtt", "0xabc_battery", device_id=dev.id, original_device_class="battery", suggested_object_id="hall_sensor_battery")
    reg.async_get_or_create("sensor", "mqtt", "0xabc_voltage", device_id=dev.id, original_device_class="voltage", suggested_object_id="hall_sensor_voltage")
    reg.async_get_or_create("sensor", "mqtt", "0xabc_last_seen", device_id=dev.id, original_device_class="timestamp", suggested_object_id="hall_sensor_last_seen")
    hass.states.async_set("sensor.hall_sensor_battery", "100", {"device_class": "battery"})
    hass.states.async_set("sensor.hall_sensor_voltage", "2950", {"device_class": "voltage", "unit_of_measurement": "mV"})
    hass.states.async_set("sensor.hall_sensor_last_seen", dt_util.utcnow().isoformat(), {"device_class": "timestamp"})

    phone_entry = MockConfigEntry(domain="mobile_app"); phone_entry.add_to_hass(hass)
    phone = dreg.async_get_or_create(config_entry_id=phone_entry.entry_id, identifiers={("mobile_app", "p1")}, name="Phone")
    reg.async_get_or_create("sensor", "mobile_app", "p1_battery", device_id=phone.id, original_device_class="battery", suggested_object_id="phone_battery")
    hass.states.async_set("sensor.phone_battery", "80", {"device_class": "battery"})

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    offered = [o["label"] for o in result["data_schema"].schema["devices"].config["options"]]
    print("discovered:", offered)
    assert offered == ["Hall Sensor"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": [dev.id]})
    await hass.async_block_till_done()
    entry = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.unique_id == dev.id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"],
        {"battery_type": "CR2450", "battery_quantity": "1", "chemistry": "auto", "replacement_mode": "default"})
    await hass.async_block_till_done()
    level = hass.states.get("sensor.hall_sensor_battery_true_level")
    print("z2m level:", level.state, level.attributes["method"], level.attributes["cell_voltage"])
    assert level.attributes["method"] == "voltage"
    assert level.attributes["cell_voltage"] == 2.95
    assert float(level.state) < 100  # device claims 100%

    # last_seen keeps it responsive even when nothing else changes
    for _ in range(5):
        freezer.tick(timedelta(hours=3))
        hass.states.async_set("sensor.hall_sensor_last_seen", dt_util.utcnow().isoformat(), {"device_class": "timestamp"})
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    nr = hass.states.get("binary_sensor.hall_sensor_battery_not_responding")
    print("z2m nr:", nr.state, dict(nr.attributes))
    assert nr.state == "off" and nr.attributes["learned_gaps"] >= 3


async def test_form_shows_auto_results(hass):
    """FP300-style device: 3 V lithium inferred from voltage, no type reported."""
    src_entry = MockConfigEntry(domain="zha"); src_entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", "fp")}, name="Presence")
    er.async_get(hass).async_get_or_create("sensor", "zha", "fp-battery", device_id=dev.id, original_device_class="battery", suggested_object_id="presence_battery")
    hass.states.async_set("sensor.presence_battery", "100", {"device_class": "battery", "battery_voltage": 3.05, "battery_quantity": 1})
    hub = MockConfigEntry(domain=DOMAIN, unique_id="hub", data={"entry_type": "hub"}, options={})
    hub.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "integration_discovery"},
                                                       data={"device_id": dev.id, "name": "Presence"})
    print("\n" + result["description_placeholders"]["detected"])
    for key, sel in result["data_schema"].schema.items():
        cfg = sel.config
        print(f"{key}: {cfg['options'][0]['label']}")
    assert "True level now" in result["description_placeholders"]["detected"]


async def test_bulk_add_and_auto_add(hass):
    src_entry = MockConfigEntry(domain="zha"); src_entry.add_to_hass(hass)
    reg, dreg = er.async_get(hass), dr.async_get(hass)
    ids = []
    for i, name in enumerate(["Kitchen Door", "Bedroom Door", "Garage Door"]):
        dev = dreg.async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", f"d{i}")}, name=name)
        reg.async_get_or_create("sensor", "zha", f"d{i}-battery", device_id=dev.id, original_device_class="battery", suggested_object_id=f"door{i}_battery")
        hass.states.async_set(f"sensor.door{i}_battery", "50", {"device_class": "battery", "battery_voltage": 1.3, "battery_size": "AAA", "battery_quantity": 1})
        ids.append(dev.id)

    hub = MockConfigEntry(domain=DOMAIN, unique_id="hub", data={"entry_type": "hub"}, options={})
    hub.add_to_hass(hass)
    assert await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    cards = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    print("cards:", [c["context"]["title_placeholders"]["name"] for c in cards])
    assert len(cards) == 1 and cards[0]["context"]["title_placeholders"]["name"] == "New battery devices found"

    # Bulk add two of the three
    result = await hass.config_entries.options.async_init(hub.entry_id)
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "bulk_add"})
    assert result["step_id"] == "bulk_add"
    print("bulk:", result["description_placeholders"])
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"devices": ids[:2]})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    devices = [e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "device"]
    ignored = [e.title for e in hass.config_entries.async_entries(DOMAIN, include_ignore=True) if e.source == "ignore"]
    print("added:", sorted(e.title for e in devices), "ignored:", ignored)
    assert len(devices) == 2 and ignored == ["Garage Door"]

    # Turn on auto-add, then a new device appears
    result = await hass.config_entries.options.async_init(hub.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "hub"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "excluded_integrations": ["mobile_app"], "low_threshold": 15, "silence_factor": 1.5,
        "replacement_mode": "auto", "auto_add": True})
    await hass.async_block_till_done()
    dev = dreg.async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", "new")}, name="New Sensor")
    reg.async_get_or_create("sensor", "zha", "new-battery", device_id=dev.id, original_device_class="battery", suggested_object_id="new_battery")
    hass.states.async_set("sensor.new_battery", "50", {"device_class": "battery"})
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await hass.async_block_till_done()
    titles = sorted(e.title for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "device")
    print("after auto-add:", titles)
    assert "New Sensor" in titles


async def test_library_and_battery_notes(hass):
    from custom_components.true_battery_levels.detection import async_detect
    from custom_components.true_battery_levels.library import DATA_LIBRARY, Library
    hass.data[DATA_LIBRARY] = Library([
        {"manufacturer": "Signify Netherlands B.V.", "model": "Hue motion sensor (SML001)", "battery_type": "AAA", "battery_quantity": 2},
        {"manufacturer": "Aqara", "model": "Presence Multi-Sensor FP300", "battery_type": "CR2450", "battery_quantity": 2},
    ])
    src_entry = MockConfigEntry(domain="zha"); src_entry.add_to_hass(hass)
    reg, dreg = er.async_get(hass), dr.async_get(hass)

    def add(ident, name, manufacturer, model, volts):
        dev = dreg.async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", ident)},
                                       name=name, manufacturer=manufacturer, model=model)
        reg.async_get_or_create("sensor", "zha", f"{ident}-battery", device_id=dev.id,
                                original_device_class="battery", suggested_object_id=f"{ident}_battery")
        hass.states.async_set(f"sensor.{ident}_battery", "100", {"device_class": "battery", "battery_voltage": volts})
        return dev

    hue = add("hue", "Kitchen Motion", "Signify Netherlands B.V.", "Hue motion sensor (SML001)", 2.5)
    fp = add("fp", "Presence", "Aqara", "Presence Multi-Sensor FP300", 3.05)
    unknown = add("unk", "Mystery", "Nobody", "Thing", 2.9)

    det = await async_detect(hass, hue.id)
    print("\nHUE:", det.type_label, "|", det.quantity_label, "|", det.chemistry_label); print(det.summary())
    assert det.res.battery_type == "AAA" and det.res.quantity == 2 and det.res.type_source == "library"

    det = await async_detect(hass, fp.id)
    print("\nFP300:", det.type_label, "|", det.quantity_label); print(det.summary())
    assert det.res.battery_type == "CR2450" and det.res.quantity == 2 and det.res.series == 1
    assert det.level is not None and 80 < det.level < 100

    det = await async_detect(hass, unknown.id)
    print("\nUNKNOWN:", det.type_label); assert det.res.battery_type is None

    # Battery Notes entity wins over the library
    notes_entry = MockConfigEntry(domain="battery_notes"); notes_entry.add_to_hass(hass)
    reg.async_get_or_create("sensor", "battery_notes", "unk-type", device_id=unknown.id, suggested_object_id="mystery_battery_type")
    hass.states.async_set("sensor.mystery_battery_type", "2× AAA", {})
    det = await async_detect(hass, unknown.id)
    print("NOTES:", det.type_label, "|", det.quantity_label)
    assert det.res.battery_type == "AAA" and det.res.quantity == 2 and det.res.type_source == "battery_notes"


async def test_local_model_memory_and_suggest_link(hass):
    src_entry = MockConfigEntry(domain="zha"); src_entry.add_to_hass(hass)
    reg, dreg = er.async_get(hass), dr.async_get(hass)

    def add(ident, name):
        dev = dreg.async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", ident)},
                                       name=name, manufacturer="Acme", model="Motion One")
        reg.async_get_or_create("sensor", "zha", f"{ident}-battery", device_id=dev.id,
                                original_device_class="battery", suggested_object_id=f"{ident}_battery")
        hass.states.async_set(f"sensor.{ident}_battery", "100", {"device_class": "battery", "battery_voltage": 2.6})
        return dev

    a, b = add("a", "Hall Motion"), add("b", "Study Motion")
    hub = MockConfigEntry(domain=DOMAIN, unique_id="hub", data={"entry_type": "hub"}, options={})
    hub.add_to_hass(hass)
    assert await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()

    for dev in (a, b):
        await hass.config_entries.flow.async_init(DOMAIN, context={"source": "import"}, data={"device_id": dev.id, "name": dev.name})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.study_motion_battery_true_level").attributes["battery_type"] is None

    entry_a = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.unique_id == a.id)
    result = await hass.config_entries.options.async_init(entry_a.entry_id)
    assert "apply_to_model" in result["data_schema"].schema
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "battery_type": "AAA", "battery_quantity": "2", "chemistry": "alkaline",
        "replacement_mode": "default", "apply_to_model": True})
    assert result["type"] == "create_entry" and "apply_to_model" not in result["data"]
    await hass.async_block_till_done()

    # Device B picks it up straight away, from local memory
    attrs = hass.states.get("sensor.study_motion_battery_true_level").attributes
    print("B now:", attrs["battery_type"], attrs["battery_quantity"], attrs["battery_type_source"])
    assert attrs["battery_type"] == "AAA" and attrs["battery_quantity"] == 2 and attrs["battery_type_source"] == "local"

    # Options form for A shows the suggestion link with the saved type
    entry = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.unique_id == a.id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    link = result["description_placeholders"]["suggest"]
    print("link:", link[:160])
    assert "issues/new?title=Library%3A%20Acme%20Motion%20One" in link and "AAA" in link



async def test_setup_and_add_button_show_checklist(hass):
    src_entry = MockConfigEntry(domain="zha"); src_entry.add_to_hass(hass)
    reg, dreg = er.async_get(hass), dr.async_get(hass)
    ids = []
    for i, name in enumerate(["Door A", "Door B", "Door C"]):
        dev = dreg.async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", f"c{i}")}, name=name)
        reg.async_get_or_create("sensor", "zha", f"c{i}-battery", device_id=dev.id, original_device_class="battery", suggested_object_id=f"c{i}_battery")
        hass.states.async_set(f"sensor.c{i}_battery", "50", {"device_class": "battery"})
        ids.append(dev.id)

    # First setup: checklist straight away, all ticked by default
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user" and result["description_placeholders"]["count"] == "3"
    default = next(k for k in result["data_schema"].schema if k == "devices").default()
    assert sorted(default) == sorted(ids)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": ids[:2]})
    assert result["type"] == "create_entry" and result["result"].data["entry_type"] == "hub"
    await hass.async_block_till_done()
    devices = sorted(e.title for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "device")
    print("\nafter setup:", devices)
    assert devices == ["Door A", "Door B"]

    # Unticked Door C went to the Ignored list, so the Add button has nothing left
    ignored = [e.title for e in hass.config_entries.async_entries(DOMAIN, include_ignore=True) if e.source == "ignore"]
    assert ignored == ["Door C"]

    # Un-ignore Door C, then the Add button offers it
    ignore_entry = next(e for e in hass.config_entries.async_entries(DOMAIN, include_ignore=True) if e.source == "ignore")
    await hass.config_entries.async_remove(ignore_entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user" and result["description_placeholders"]["count"] == "1"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": [ids[2]]})
    assert result["type"] == "abort" and result["reason"] == "devices_added"
    await hass.async_block_till_done()
    assert len([e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("entry_type") == "device"]) == 3

    # Nothing left
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["reason"] == "no_devices"



async def test_deleting_main_entry_removes_everything(hass):
    src_entry = MockConfigEntry(domain="zha"); src_entry.add_to_hass(hass)
    reg, dreg = er.async_get(hass), dr.async_get(hass)
    ids = []
    for i in range(3):
        dev = dreg.async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", f"r{i}")}, name=f"Dev {i}")
        reg.async_get_or_create("sensor", "zha", f"r{i}-battery", device_id=dev.id, original_device_class="battery", suggested_object_id=f"r{i}_battery")
        hass.states.async_set(f"sensor.r{i}_battery", "50", {"device_class": "battery"})
        ids.append(dev.id)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": ids[:2]})
    hub = result["result"]
    await hass.async_block_till_done()
    assert len(hass.config_entries.async_entries(DOMAIN, include_ignore=True)) == 4  # hub, 2 devices, 1 ignored

    await hass.config_entries.async_remove(hub.entry_id)
    await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN, include_ignore=True) == []

    # Fresh first run shows the full checklist again
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user" and result["description_placeholders"]["count"] == "3"


async def test_battery_is_its_own_device_linked_to_parent(hass):
    from homeassistant.helpers import area_registry as ar
    src_entry = MockConfigEntry(domain="zha"); src_entry.add_to_hass(hass)
    dreg = dr.async_get(hass)
    area = ar.async_get(hass).async_create("Lounge")
    parent = dreg.async_get_or_create(config_entry_id=src_entry.entry_id, identifiers={("zha", "p")}, name="Lounge Dimmer")
    dreg.async_update_device(parent.id, area_id=area.id)
    er.async_get(hass).async_get_or_create("sensor", "zha", "p-battery", device_id=parent.id, original_device_class="battery", suggested_object_id="lounge_dimmer_battery_src")
    hass.states.async_set("sensor.lounge_dimmer_battery_src", "50", {"device_class": "battery", "battery_voltage": 1.3, "battery_size": "AAA", "battery_quantity": 1})

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    await hass.config_entries.flow.async_configure(result["flow_id"], {"devices": [parent.id]})
    await hass.async_block_till_done()

    battery = dreg.async_get_device(identifiers={(DOMAIN, parent.id)})
    print("\ndevice:", battery.name, "| via:", dreg.async_get(battery.via_device_id).name, "| area:", battery.area_id)
    assert battery.name == "Lounge Dimmer Battery"
    assert battery.via_device_id == parent.id
    assert battery.area_id == area.id
    entity_ids = sorted(e.entity_id for e in er.async_entries_for_device(er.async_get(hass), battery.id))
    print("entities:", entity_ids)
    assert "sensor.lounge_dimmer_battery_true_level" in entity_ids
    t = hass.states.get("sensor.lounge_dimmer_battery_type")
    q = hass.states.get("sensor.lounge_dimmer_battery_quantity")
    print("type:", t.state, dict(t.attributes), "| quantity:", q.state, dict(q.attributes))
    assert t.state == "AAA" and q.state == "1"
    # Our entry is not attached to the parent device
    entry = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.unique_id == parent.id)
    assert entry.entry_id not in dreg.async_get(parent.id).config_entries
