import json

import pytest

from petkit_local import ptz
from petkit_local.devices import defaults
from petkit_local.devices.base import Device
from petkit_local.patchers import common as patcher_common

from petkit_local.ha.categories import get_entities_for_device
from petkit_local.ha.commands import (
    ALL_ACTIONS,
    Refused,
    _coerce_number,
    _coerce_switch,
    handle_ha_command,
)


def _settable_index(device):
    return {e.unique_id_suffix: e for e in get_entities_for_device(device) if e.is_settable}


def _litter():
    d = Device(device_type="t5", petkit_id=1, serial_number="SN")
    d.config.setdefault("settings", defaults.default_settings(d))
    return d, _settable_index(d)


def test_switch_updates_settings_and_returns_mqtt():
    d, idx = _litter()
    res = handle_ha_command(d, idx["auto_work"], "OFF")
    assert res is not None
    suffix, payload = res
    assert suffix == "property/set"
    assert payload["params"] == {"autoWork": 0}
    assert d.config["settings"]["autoWork"] == 0

    handle_ha_command(d, idx["auto_work"], "ON")
    assert d.config["settings"]["autoWork"] == 1


def test_number_coercion():
    d, idx = _litter()
    _, payload = handle_ha_command(d, idx["volume"], "7")
    assert payload["params"] == {"volume": 7}
    assert d.config["settings"]["volume"] == 7


def test_coerce_switch_returns_int_not_bool():
    # The value is JSON-encoded straight into a property.set params dict and
    # the device's settings fields are integers — `true` is not the same wire
    # value as `1`.
    for on in ("ON", "on", "TRUE", "true", "1", 1, True):
        assert _coerce_switch(on) == 1
        assert type(_coerce_switch(on)) is int
    for off in ("OFF", "off", "FALSE", "0", 0, False, "garbage", "", None):
        assert _coerce_switch(off) == 0
        assert type(_coerce_switch(off)) is int


def test_coerce_number_stays_polymorphic():
    # An integral value must come back as int so the device sees {"volume": 7},
    # never {"volume": 7.0}; a fractional one keeps its float.
    assert _coerce_number("21.0") == 21 and type(_coerce_number("21.0")) is int
    assert _coerce_number("21") == 21 and type(_coerce_number("21")) is int
    assert _coerce_number("21.5") == 21.5 and type(_coerce_number("21.5")) is float
    assert _coerce_number(" -3 ") == -3 and type(_coerce_number(" -3 ")) is int
    assert _coerce_number("2e3") == 2000 and type(_coerce_number("2e3")) is int


def test_coerce_number_rejects_non_finite_setpoints():
    # Behaviour change vs. the bare float() this used to call: inf/NaN are no
    # longer accepted. json.dumps renders them as bare Infinity/NaN, which is
    # invalid JSON that the device cannot read back, and no device setpoint is
    # non-finite. The caller drops the command instead.
    for bad in ("nan", "NaN", "inf", "-inf", "Infinity", "1e400"):
        assert _coerce_number(bad) is None, bad


def test_coerce_number_rejects_underscore_digit_separators():
    assert _coerce_number("1_0") is None


def test_non_numeric_number_payload_is_dropped_not_written():
    d, idx = _litter()
    before = dict(d.config["settings"])
    for bad in ("nan", "not a number", ""):
        assert handle_ha_command(d, idx["volume"], bad) is None, bad
    assert d.config["settings"] == before


def test_number_maps_to_correct_field():
    d, idx = _litter()
    # HA key 'cleaning_delay' writes device field 'stillTime'
    _, payload = handle_ha_command(d, idx["cleaning_delay"], "120")
    assert payload["params"] == {"stillTime": 120}


def test_select_index_default():
    d, idx = _litter()
    _, payload = handle_ha_command(d, idx["sand_type"], "tofu")
    assert payload["params"] == {"sandType": 2}  # option_values [1,2,3]


def test_select_explicit_values():
    """`autoIntervalMin` is SECONDS, whatever its name says.

    PetKit's app was captured writing 300 for the UI's 5-minute minimum and
    7200 for its 2-hour maximum. This used to send the minute count the field
    name implies, so "1h" asked the box for a sixty-SECOND interval.
    """
    d, idx = _litter()
    _, payload = handle_ha_command(d, idx["cleaning_interval"], "1h")
    assert payload["params"] == {"autoIntervalMin": 3600}

    _, payload = handle_ha_command(d, idx["cleaning_interval"], "5min")
    assert payload["params"] == {"autoIntervalMin": 300}
    _, payload = handle_ha_command(d, idx["cleaning_interval"], "2h")
    assert payload["params"] == {"autoIntervalMin": 7200}


def _feeder():
    d = Device(device_type="d4sh", petkit_id=1, serial_number="SN")
    d.config.setdefault("settings", defaults.default_settings(d))
    return d, _settable_index(d)


def test_surplus_level_writes_the_pair():
    """`surplusControl` alone carries on/off + level (0/30/60/80); the level
    is mirrored into `surplusStandard` too, per a live D4SH capture."""
    d, idx = _feeder()
    _, payload = handle_ha_command(d, idx["surplus_level"], "moderate")
    assert payload["params"] == {"surplusControl": 60, "surplusStandard": 2}
    assert d.config["settings"]["surplusControl"] == 60
    assert d.config["settings"]["surplusStandard"] == 2


def test_surplus_level_disabled_leaves_standard_untouched():
    d, idx = _feeder()
    d.config["settings"]["surplusStandard"] = 3
    _, payload = handle_ha_command(d, idx["surplus_level"], "disabled")
    assert payload["params"] == {"surplusControl": 0}
    assert d.config["settings"]["surplusStandard"] == 3


def test_button_returns_mqtt_service_envelope():
    d, idx = _litter()
    suffix, env = handle_ha_command(d, idx["cleaning_start"], "")
    assert suffix == "start"
    assert env["method"] == "thing.service.start"
    assert env["params"] == {"start_action": 0}


def test_litter_action_codes_match_reference():
    d, idx = _litter()
    expected = {
        "cleaning_start": ("start", "start_action", 0),
        "dump_litter": ("start", "start_action", 1),
        "deodorize": ("start", "start_action", 2),
        "maintenance_start": ("start", "start_action", 9),
        "maintenance_stop": ("end", "end_action", 9),
        "level_litter": ("start", "start_action", 4),
        "reset_n60": ("start", "start_action", 10),
    }
    for key, (suffix, akey, code) in expected.items():
        s, env = handle_ha_command(d, idx[key], "")
        assert s == suffix, key
        assert env["params"] == {akey: code}, key


def test_feed_uses_feed_realtime_topic():
    d = Device(device_type="d4h", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    suffix, env = handle_ha_command(d, idx["feed"], "")
    assert suffix == "feed_realtime"
    assert env["method"] == "thing.service.feed_realtime"
    assert env["params"]["amount"] == 10
    assert env["params"]["id"].startswith("r_")


def test_the_feed_id_carries_its_number_twice():
    """`r_20260802_882_882-1` and `r_20260802_4057_4057-1`, both captured off
    PetKit's cloud talking to a D4 (PR #10). This was written from localkit's
    `FeedRealtime`, which has the number once; two captures agreeing settles it
    against a reimplementation. Two independent random numbers would match by
    chance about once in eighty million times."""
    import re

    d = Device(device_type="d4h", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    for _ in range(5):
        _, env = handle_ha_command(d, idx["feed"], "")
        m = re.fullmatch(r"r_(\d{8})_(\d+)_(\d+)-1", env["params"]["id"])
        assert m, env["params"]["id"]
        assert m.group(2) == m.group(3)


def test_the_feed_id_counts_seconds_since_local_midnight():
    """`r_20260801_72849_72849-1` was logged at 8:14:09 PM and 72849 s is
    20:14:09; `r_20260801_72906_72906-1` at 8:15:06 PM against 72906 s (issue
    #2). It is the same clock the device puts in its own `feed_over` content as
    `time`, beside a local `day`, so a UTC count would disagree with the
    device's own reading of the feed it just ran."""
    import time

    from petkit_local.utils.timeutil import local_day_start

    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    before = int(time.time() - local_day_start())
    _, env = handle_ha_command(d, idx["feed"], "")
    after = int(time.time() - local_day_start())

    seconds = int(env["params"]["id"].split("_")[2])
    assert before <= seconds <= after
    assert env["params"]["id"].startswith(time.strftime("r_%Y%m%d_"))


# --- dual hopper (issue #2) --------------------------------------------------

def test_a_dual_hopper_is_asked_per_hopper_and_never_with_plain_amount():
    """The bug in issue #2. A D4SH's firmware compares its own model string
    against "D4SH" and that branch reads ONLY `amount1`/`amount2`; the plain
    `amount` we sent is not looked at, so the device ran a feed cycle and
    dispensed nothing."""
    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    suffix, env = handle_ha_command(d, idx["feed"], "")

    assert suffix == "feed_realtime"
    assert "amount" not in env["params"], "the field a Dual-Hopper ignores"
    # 1 and 1 is what PetKit's app sends for its own default manual feed.
    assert env["params"]["amount1"] == 1
    assert env["params"]["amount2"] == 1


def test_gemini_dual_controls_use_portions_without_seeding_device_settings():
    """D4S is a dual hopper, but does not run the D4SH's Linux firmware."""
    d = Device(device_type="d4s", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    assert {"feed_hopper_1", "feed_hopper_2", "hopper1_portions",
            "hopper2_portions"} <= idx.keys()

    assert handle_ha_command(d, idx["hopper1_portions"], "2") is None
    assert handle_ha_command(d, idx["hopper2_portions"], "3") is None
    suffix, env = handle_ha_command(d, idx["feed"], "")
    assert suffix == "feed_realtime"
    assert {"amount1": 2, "amount2": 3}.items() <= env["params"].items()
    assert "amount" not in env["params"]
    assert "feedAmount1" not in d.config.get("settings", {})
    assert defaults.schedule_targets(d)[-1]["dual"] is True


def test_a_single_hopper_feeder_is_unchanged():
    """The other half of the same fix, and the one with a live blast radius.

    A D4H DIVIDES `amount` by a constant from its own configuration, so 10 is
    not ten portions and the number is not ours to reinterpret. Nothing in
    issue #2 speaks to it — the reporter has a Dual-Hopper, which never reads
    this field. Changing it would silently resize the meal on working
    hardware."""
    for codename in ("d4h", "d4", "d3", "feedermini"):
        d = Device(device_type=codename, petkit_id=2, serial_number="F")
        idx = _settable_index(d)
        _, env = handle_ha_command(d, idx["feed"], "")
        assert env["params"]["amount"] == 10, codename
        assert "amount1" not in env["params"], codename


def test_the_portion_numbers_drive_the_feed_and_are_never_sent_as_settings():
    """They are our intent, not a device setting. `to_device_info` serves
    `config["settings"]` straight back to the device, so a value parked there
    would be pushed to the feeder as a setting it never had."""
    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    idx = _settable_index(d)

    assert handle_ha_command(d, idx["hopper1_portions"], "3") is None
    assert handle_ha_command(d, idx["hopper2_portions"], "2") is None
    assert d.config["local"] == {"feedAmount1": 3, "feedAmount2": 2}
    assert "feedAmount1" not in d.config.get("settings", {})

    _, env = handle_ha_command(d, idx["feed"], "")
    assert (env["params"]["amount1"], env["params"]["amount2"]) == (3, 2)


def test_feeding_one_hopper_asks_the_other_for_zero():
    """What PetKit's app does, and through the same service rather than a
    different one: its single-hopper feed was captured as
    `{"amount1": 0, "amount2": 1}` (issue #2)."""
    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    handle_ha_command(d, idx["hopper1_portions"], "4")
    handle_ha_command(d, idx["hopper2_portions"], "5")

    _, one = handle_ha_command(d, idx["feed_hopper_1"], "")
    assert (one["params"]["amount1"], one["params"]["amount2"]) == (4, 0)

    _, two = handle_ha_command(d, idx["feed_hopper_2"], "")
    assert (two["params"]["amount1"], two["params"]["amount2"]) == (0, 5)


def _press_replenished(device, **state):
    device.state.update(state)
    entity = next(e for e in get_entities_for_device(device) if e.key == "food_replenished")
    suffix, env = handle_ha_command(device, entity, "")
    return suffix, env["params"]


@pytest.mark.parametrize("food1, food2, amounts", [
    (0, 2, (1, 0)), (2, 0, (0, 1)), (0, 0, (1, 1)), ("0", 2, (1, 0))])
def test_food_replenished_serves_one_portion_from_each_empty_hopper(food1, food2, amounts):
    """Issue #215: a refilled D4SH goes on beeping until a feed from the
    hopper puts out all it was asked for. One portion, whatever the owner's own
    portion counts are."""
    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    d.config["local"] = {"feedAmount1": 5, "feedAmount2": 5}
    suffix, params = _press_replenished(d, food1=food1, food2=food2)
    assert suffix == "feed_realtime"
    assert (params["amount1"], params["amount2"]) == amounts


@pytest.mark.parametrize("model, state", [
    ("d4sh", {"food1": 2, "food2": 2}),     # nothing is empty
    ("d4sh", {"food1": 1, "food2": 2}),     # a value nobody has seen is not empty
    ("d4sh", {}),                           # not reported yet
    ("d4sh", {"food1": None, "food2": "x"}),
    ("d4s", {}),                            # a hopper pair with no flag of its own
    ("d4h", {"food": 0}),                   # portion unit unknown
    ("d4", {"food": 0}),
])
def test_food_replenished_serves_nothing_unless_a_hopper_says_empty(model, state):
    d = Device(device_type=model, petkit_id=2, serial_number="F")
    assert _press_replenished(d, **state) == ("property/set", {"food": 1})


def test_food_replenished_pressed_again_at_once_does_not_serve_twice(monkeypatch):
    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    now = 1_800_000_000.0
    monkeypatch.setattr("petkit_local.ha.commands.time.time", lambda: now)
    assert _press_replenished(d, food1=0, food2=2)[0] == "feed_realtime"
    now += 59
    assert _press_replenished(d)[0] == "property/set"
    now += 2                                 # still empty a minute later: try again
    assert _press_replenished(d)[0] == "feed_realtime"
    now -= 86400                             # a clock set back must not block it
    assert _press_replenished(d)[0] == "feed_realtime"


def test_a_portion_count_above_the_byte_the_device_stores_is_refused():
    """The firmware stores the amount with `sb`, a single byte, so 256 would
    wrap to 0 on the device — a feed that asks for a lot and delivers
    nothing."""
    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    with pytest.raises(Refused):
        handle_ha_command(d, idx["hopper1_portions"], "300")
    assert d.config.get("local", {}).get("feedAmount1") is None


def test_cancel_uses_the_service_the_firmware_has_for_it():
    """`feed_realtime_cancel` is its own service in the same dispatch, reading
    `id`/`amount1`/`amount2` with no model check. We used to send
    `feed_realtime` with `amount: 0`, which on a Dual-Hopper lands in a field
    the device does not read at all."""
    d = Device(device_type="d4sh", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    _, fed = handle_ha_command(d, idx["feed"], "")

    suffix, env = handle_ha_command(d, idx["cancel_manual_feed"], "")
    assert suffix == "feed_realtime_cancel"
    assert env["method"] == "thing.service.feed_realtime_cancel"
    # The feed it is cancelling, which nothing else knows: the device echoes
    # the id back, but a cancel is wanted before either echo has arrived.
    assert env["params"]["id"] == fed["params"]["id"]


def test_cancel_on_an_esp32_feeder_is_left_alone():
    """That service was read out of the embedded-Linux `ctrl`. The D4, D3 and
    Feeder Mini run different firmware entirely, so for them this stays
    localkit's zero-amount cancel — the only evidence covering them."""
    d = Device(device_type="d4", petkit_id=2, serial_number="F")
    idx = _settable_index(d)
    suffix, env = handle_ha_command(d, idx["cancel_manual_feed"], "")
    assert suffix == "feed_realtime"
    assert env["params"]["amount"] == 0


def test_every_button_maps_to_an_action():
    # Coherence: every button entity across all device types must resolve to a
    # known action, else pressing it silently does nothing.
    for dtype in ("t5", "t6", "t4", "d4h", "d4", "w7h", "w5"):
        d = Device(device_type=dtype, petkit_id=99, serial_number="X")
        for e in get_entities_for_device(d):
            if e.component == "button":
                assert e.key in ALL_ACTIONS, f"{dtype}: button '{e.key}' has no action"


def test_capability_switch_writes_config_not_settings_and_pushes_nothing():
    d, idx = _litter()
    res = handle_ha_command(d, idx["capability_full_video"], "OFF")
    assert res is None  # no MQTT/heartbeat push — STS is the control point
    assert d.config["capabilities"]["fullVideo"] is False
    assert "fullVideo" not in d.config.get("settings", {})

    handle_ha_command(d, idx["capability_full_video"], "ON")
    assert d.config["capabilities"]["fullVideo"] is True


def test_every_settable_control_has_settings_path():
    # Coherence: every switch/number/select must write to settings.<field>,
    # EXCEPT capability toggles — those write to config["capabilities"] and
    # are never pushed to the device (the STS response is the control point,
    # see ha/commands.py::CAPABILITY_VALUE_PREFIX), so they're exempt. So is
    # facial recognition (`ai.`), told through `dev_discern_pic`.
    for dtype in ("t5", "t4", "d4h", "d4sh", "d4", "w7h", "w5", "k3"):
        d = Device(device_type=dtype, petkit_id=99, serial_number="X")
        for e in get_entities_for_device(d):
            if e.component in ("switch", "number", "select"):
                # `local.` is the same kind of exemption for the same kind of
                # reason: the per-hopper portion counts are our intent, not a
                # device setting, and nothing pushes them anywhere.
                if e.value_path.startswith(("capabilities.", "local.", "ai.")):
                    continue
                assert e.value_path.startswith("settings."), \
                    f"{dtype}: {e.component} '{e.key}' value_path={e.value_path!r}"
                assert e.setting_field, f"{dtype}: {e.key} has empty setting_field"


def test_a_command_id_stays_within_signed_int32():
    """`id` must stay < 2**31. Every id observed from the real cloud is signed-
    int32 (47214543..2144539517, never the 2**31..2**32-1 half), and a raw ms
    timestamp overflows it — so the envelope wraps into the signed range so a
    firmware signed-atoi never reads it negative."""
    from petkit_local.ha.commands import ALL_ACTIONS
    device = Device(device_type="d4sh", petkit_id=1, serial_number="F")
    for name, make in ALL_ACTIONS.items():
        if name.startswith("ptz_"):
            # T6-only, and the envelope is a run_cmd string rather than an `id`
            # command; those actions are covered by the PTZ tests below.
            continue
        target = device
        if name == "finish_litter_calibration":
            target = Device(device_type="t4", petkit_id=2, online=True)
            target.state = {"workingState": -1, "petInTime": 0}
        result = make(target)
        if result is None:
            continue
        _suffix, envelope = result
        if not isinstance(envelope, dict) or "id" not in envelope:
            continue
        assert envelope["id"].isdigit(), name
        assert int(envelope["id"]) < 2**31, f"{name} id out of signed-int32 range"


def test_a_number_outside_its_range_is_refused_not_clamped():
    """`min_value`/`max_value` bound Home Assistant's control and the panel's
    spinner; neither binds a raw API call. And the value does not merely render:
    it lands in `config["settings"]`, which `to_device_info` serves back to the
    device, so an out-of-range number would be pushed to hardware.

    Refused rather than clamped, because writing a number nobody asked for is
    the failure this project avoids everywhere else.
    """
    from petkit_local.devices.base import Device
    from petkit_local.ha.categories import get_entities_for_device

    dev = Device(device_type="t5", petkit_id=1, serial_number="SN")
    volume = next(e for e in get_entities_for_device(dev) if e.key == "volume")
    before = dict(dev.config.get("settings", {}))

    from petkit_local.ha.commands import Refused

    # `Refused`, not None: None already means "applied, nothing to send to the
    # device", so returning it here made the panel answer {"ok": true} to a
    # value it had just thrown away.
    for bad in (volume.max_value + 1, volume.min_value - 1):
        with pytest.raises(Refused):
            handle_ha_command(dev, volume, str(bad))
    assert dev.config.get("settings", {}) == before, "a refused write must change nothing"

    # The bounds themselves are valid, and a value inside them still works.
    assert handle_ha_command(dev, volume, str(volume.max_value)) is not None
    assert dev.config["settings"][volume.setting_field] == volume.max_value


def _t6():
    d = Device(device_type="t6", petkit_id=2, serial_number="SN6")
    d.config.setdefault("settings", defaults.default_settings(d))
    return d, _settable_index(d)


def _t6_ready():
    d, idx = _t6()
    d.firmware = "951"
    d.online = True
    d.state["workingState"] = -1
    return d, idx


def test_a_purobot_ultra_has_no_n50_button_and_a_pack_one_instead():
    """`start_action: 8` is the value pypetkitapi calls RESET_N50_DEODOR and
    the value a controlled tap on this box's **Pack** produced. This model has
    no N50 cartridge, so the reset button cannot be right here — and it is not
    merely inert: it moves the mechanism. The code stays reachable under the
    name the tap gives it, on this model alone."""
    _, t6 = _t6()
    assert "reset_n50" not in t6
    assert "reset_n60" in t6, "only the N50 button is excluded"
    assert "pack_waste" in t6
    assert "open_sealed_door" in t6
    assert "reset_bagbox" in t6

    _, t5 = _litter()
    assert "reset_n50" in t5, "other boxes keep the button they have always had"
    assert "pack_waste" not in t5, "one capture, one model"
    assert "open_sealed_door" not in t5


@pytest.mark.parametrize("key,code", [
    ("pack_waste", 8),
    ("open_sealed_door", 11),
])
def test_the_t6_buttons_send_the_action_the_app_sent(key, code):
    d, idx = _t6()
    suffix, env = handle_ha_command(d, idx[key], "")
    assert suffix == "start"
    assert env["method"] == "thing.service.start"
    assert env["params"] == {"start_action": code}


def test_the_t6_bag_reset_uses_its_native_service():
    """Both 929 and 951 responded to this service with the bag count reset."""
    d, idx = _t6()
    suffix, env = handle_ha_command(d, idx["reset_bagbox"], "")
    assert suffix == "reset_bagbox"
    assert env["method"] == "thing.service.reset_bagbox"
    assert env["params"] == {}
    assert env["id"].isdigit() and int(env["id"]) < 2**31


def test_light_is_a_start_action_on_a_camera_box_only():
    d, idx = _litter()
    suffix, env = handle_ha_command(d, idx["light"], "")
    assert suffix == "start"
    assert env["params"] == {"start_action": 7}

    plain = Device(device_type="t4", petkit_id=3, serial_number="SN4")
    assert "light" not in _settable_index(plain), "the illuminator is camera hardware"


def test_power_is_its_own_service_not_a_settings_write():
    """The removed `pause_fountain`/`resume_fountain` wrote `{"power": 0|1}`
    through `property.set`, to a field no firmware has a set handler for — so
    they were delivered and dropped. `power` IS a service, on its own code
    path, and that is the difference this test pins.

    The W7H no longer gets the buttons at all: no screen of the official app
    offers power (capture 2026-10-04)."""
    w7h = Device(device_type="w7h", petkit_id=5, serial_number="SN")
    assert not {"power_off", "power_on"} & set(_settable_index(w7h))

    for device_type in ("t5",):
        dev = Device(device_type=device_type, petkit_id=4, serial_number="SN")
        dev.config.setdefault("settings", defaults.default_settings(dev))
        idx = _settable_index(dev)

        suffix, env = handle_ha_command(dev, idx["power_off"], "")
        assert suffix == "power", device_type
        assert env["method"] == "thing.service.power"
        assert env["params"] == {"power_action": 0}

        suffix, env = handle_ha_command(dev, idx["power_on"], "")
        assert env["params"] == {"power_action": 1}

        assert "power" not in dev.config.get("settings", {}), (
            "a power press must not write a setting the device never reads")


@pytest.mark.parametrize("device_type", ["t5", "t6", "t7", "d4h", "d4sh", "w7h"])
def test_every_embedded_linux_model_can_be_restarted(device_type):
    """The restart is `ctrl`'s own shell command, which every embedded-Linux
    model runs; the envelope is the patchers' own, so MQTT and the heartbeat
    queue both carry it. Confirmed on a D4SH (fw 916, 2026-12-10)."""
    dev = Device(device_type=device_type, petkit_id=6, serial_number="SN")
    dev.config.setdefault("settings", defaults.default_settings(dev))
    idx = _settable_index(dev)
    assert "reboot" in idx
    suffix, envelope = handle_ha_command(dev, idx["reboot"], "")
    assert suffix == "user/get"
    assert envelope == json.loads(patcher_common.build_run_cmd("reboot"))


def test_a_queued_restart_reaches_the_heartbeat_as_the_patchers_envelope():
    """With no MQTT session the restart waits for the heartbeat, which sends a
    `msgType` frame as it is: without the queue's own markers."""
    from petkit_local.http.handlers.heartbeat import _to_heartbeat_content

    dev = Device(device_type="d4sh", petkit_id=9, serial_number="SN")
    suffix, envelope = ALL_ACTIONS["reboot"](dev)
    dev.queue_command(envelope, suffix)
    content = json.loads(_to_heartbeat_content(dev.command_queue[0]))
    assert content.pop("timestamp")
    assert content == {"msgType": 0, "user_cmd": {"run_cmd": "reboot"}}


@pytest.mark.parametrize("device_type", ["t3", "t4", "d4", "d4s", "w5", "ctw3"])
def test_an_esp32_model_has_no_restart(device_type):
    """No shell there to run it: the button would be delivered and ignored."""
    dev = Device(device_type=device_type, petkit_id=7, serial_number="SN")
    assert "reboot" not in {e.key for e in get_entities_for_device(dev)}


def test_the_restart_comes_after_everything_already_published():
    """Appended last, after the AI switches, so it moves no entity an install
    already has in Home Assistant."""
    dev = Device(device_type="d4sh", petkit_id=8, serial_number="SN")
    dev.config["ai_observed"] = True
    assert dev.supports_ai, "the AI switches are published"
    keys = [e.key for e in get_entities_for_device(dev)]
    assert keys[-1] == "reboot"


def test_the_litter_type_seed_is_gone():
    """`sandType` was seeded as 0, which is not one of its three values, and
    `to_device_info` serves seeded settings back as the litter the box is
    filled with. It now stays absent until the device names one."""
    dev = Device(device_type="t5", petkit_id=5, serial_number="SN")
    assert "sandType" not in defaults.default_settings(dev)

    dev.config.setdefault("settings", defaults.default_settings(dev))
    idx = _settable_index(dev)
    _, payload = handle_ha_command(dev, idx["sand_type"], "mixed")
    assert payload["params"] == {"sandType": 3}


def test_ptz_buttons_exist_on_the_t6():
    _, idx = _t6()
    assert {"ptz_left", "ptz_right", "ptz_flip"} <= set(idx)


@pytest.mark.parametrize("key,kind", [
    ("ptz_left", "left"),
    ("ptz_right", "right"),
    ("ptz_flip", "flip"),
])
def test_ptz_buttons_stage_the_matching_helper(key, kind, tmp_path, monkeypatch):
    d, idx = _t6_ready()
    monkeypatch.setattr(patcher_common, "STAGE_DIR", str(tmp_path))
    monkeypatch.setattr(ptz, "release_later", lambda *a, **k: None)
    ptz.configure("http://192.0.2.10:18080/6/")

    suffix, payload = handle_ha_command(d, idx[key], "")
    assert suffix == "user/get"
    env = json.loads(payload)
    cmd = env["user_cmd"]["run_cmd"]
    assert f"/patcher/download/2/ptz_{kind}" in cmd
    assert "wget -q -O /tmp/ptz.bin" in cmd
    assert "/tmp/ptz.bin" in cmd
    if kind == "flip":
        assert "for i in" not in cmd, "a flip is one shot, not five flips"
    else:
        assert "for i in 1 2 3 4 5; do /tmp/ptz.bin; usleep 200000; done" in cmd

    staged = tmp_path / "2" / f"ptz_{kind}"
    assert staged.is_file()
    assert staged.read_bytes() == (ptz._HELPER_DIR / f"ptz_{kind}").read_bytes()


def test_ptz_refuses_a_busy_device(monkeypatch, tmp_path):
    d, idx = _t6_ready()
    d.state["workingState"] = 0
    monkeypatch.setattr(patcher_common, "STAGE_DIR", str(tmp_path))
    ptz.configure("http://192.0.2.10:18080/6/")
    with pytest.raises(Refused):
        handle_ha_command(d, idx["ptz_left"], "")


def test_ptz_refuses_when_privacy_mode_locks_the_camera(monkeypatch, tmp_path):
    d, idx = _t6_ready()
    d.config["settings"]["homeMode"] = 1
    d.config["settings"]["cameraInward"] = 1
    monkeypatch.setattr(patcher_common, "STAGE_DIR", str(tmp_path))
    ptz.configure("http://192.0.2.10:18080/6/")
    with pytest.raises(Refused):
        handle_ha_command(d, idx["ptz_flip"], "")


def test_ptz_refuses_an_unverified_firmware(monkeypatch, tmp_path):
    d, idx = _t6_ready()
    d.firmware = "999"
    monkeypatch.setattr(patcher_common, "STAGE_DIR", str(tmp_path))
    ptz.configure("http://192.0.2.10:18080/6/")
    with pytest.raises(Refused):
        handle_ha_command(d, idx["ptz_left"], "")
