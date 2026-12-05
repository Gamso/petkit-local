"""A CTW3's light and do-not-disturb schedules: cmd 215 and 216 (#148).

Read on every link-up, after the status and the settings, in the order PetKit's
app asks them (`CTW3DataConvertor.getCTW3NewSetting`). The bytes below are the
replies the owner's EverSweet Max 2 gave through a T4's relay on 2026-11-21
(#140, PR #142); the layout is the app's (`CTW3DataConvertor.parseBleMsgData`).
"""
from __future__ import annotations

import base64

import pytest

from petkit_local.devices.ble import (
    BLERegistry, decode_ctw3_schedule, parse_ctw3_ble_response,
)
from petkit_local.devices.ble.ctw3 import ctw3_schedule_text
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.events import codes
from petkit_local.ha.entities.ble import get_ble_entities
from petkit_local.mqtt.bridge import MQTTBridge
from tests.test_ble_accessories import (
    CTW3_CMD230, DND_SCHEDULE, LIGHT_SCHEDULE, RELAY, _FakeClient,
)
from tests.test_ctw3_history import _ble_frames, _connects, _content, _relay, _response


# --- the decoder -----------------------------------------------------------------

def test_the_captured_light_schedule_is_off_and_all_day():
    assert decode_ctw3_schedule(LIGHT_SCHEDULE) == (0, [(0, 1440)])


def test_the_captured_quiet_hours_run_past_midnight():
    assert decode_ctw3_schedule(DND_SCHEDULE) == (0, [(1320, 360)])


def test_windows_read_as_the_app_reads_them():
    """Window i at bytes 6+5i and 8+5i, whatever bytes 2-5 hold."""
    data = bytes([1, 2, 9, 9, 9, 9]) + bytes.fromhex("01e0") + bytes.fromhex("02d0") \
        + bytes([9]) + bytes.fromhex("04b0") + bytes.fromhex("0528")
    assert decode_ctw3_schedule(data) == (1, [(480, 720), (1200, 1320)])


def test_no_windows_is_a_switch_and_nothing_else():
    assert decode_ctw3_schedule(bytes([1, 0])) == (1, [])


@pytest.mark.parametrize("data", [
    b"",
    b"\x01",
    # Two windows announced, room for one.
    bytes.fromhex("000200000000000005a0ff"),
    # A time past the end of the day.
    bytes.fromhex("000100000000000005a1ff"),
], ids=["empty", "switch only", "short for its count", "outside the day"])
def test_a_broken_schedule_is_refused_whole(data):
    assert decode_ctw3_schedule(data) is None


def test_windows_are_shown_as_the_fountain_holds_them():
    assert ctw3_schedule_text([(0, 1440)]) == "00:00-24:00"
    assert ctw3_schedule_text([(1320, 360), (720, 765)]) == "22:00-06:00, 12:00-12:45"
    assert ctw3_schedule_text([]) == ""


def test_a_ble_response_fills_the_schedule_states():
    states = parse_ctw3_ble_response(_content((215, LIGHT_SCHEDULE),
                                              (216, DND_SCHEDULE)))["states"]
    assert states == {
        "lightScheduleSwitch": 0, "lightSchedule": "00:00-24:00",
        "disturbScheduleSwitch": 0, "disturbSchedule": "22:00-06:00",
    }


def test_a_broken_schedule_leaves_the_last_one_alone():
    """Nothing decodable is an empty result, which the caller merges as no news."""
    assert parse_ctw3_ble_response(_content((215, b"\x01"))) == {}


# --- what is asked, and when ---------------------------------------------------

def test_only_a_ctw3_is_asked_for_its_schedules():
    assert codes.ble_link_up_reads("ctw3") == (210, 211, 215, 216)
    assert codes.ble_link_up_reads("w5") == (210, 211)


async def test_a_w5_link_up_is_still_two_reads():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10").mqtt_connected = True
    ble = BLERegistry()
    ble.register(ble_type="w5", petkit_id=701, mac="A4C138AABBCC", secret="s",
                 interval=240, link_with=10)
    bridge = MQTTBridge(reg, None, ble)
    bridge._client = _FakeClient()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    assert [cmd for cmd, _ in _ble_frames(bridge)] == [210, 211]


async def test_the_schedules_land_on_the_accessory():
    bridge, reg, ble = _relay()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    await bridge._handle_event(reg.get(10), "ble_response",
                               _response((215, LIGHT_SCHEDULE), (216, DND_SCHEDULE)))
    states = ble.get(700).state["states"]
    assert states["lightSchedule"] == "00:00-24:00"
    assert states["disturbSchedule"] == "22:00-06:00"


async def test_a_status_push_does_not_hang_up_on_the_schedules():
    """A 230 answers the status and settings reads, not the schedules: hanging
    up on it would lose the 215 and 216 replies still on their way."""
    bridge, reg, _ = _relay()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    await bridge._handle_event(reg.get(10), "ble_response",
                               _response((230, base64.b64decode(CTW3_CMD230))))
    assert _connects(bridge) == [], "hung up before the schedules were answered"

    await bridge._handle_event(reg.get(10), "ble_response",
                               _response((215, LIGHT_SCHEDULE), (216, DND_SCHEDULE)))
    # No event store, so no history to ask for: every read is in, it hangs up.
    assert _connects(bridge) == [0]


# --- what Home Assistant and the app are shown ----------------------------------

def test_the_schedule_entities_read_what_the_decoder_writes():
    entities = {e.key: e for e in get_ble_entities("ctw3")}
    assert entities["ctw3_light_schedule"].component == "binary_sensor"
    assert entities["ctw3_light_schedule"].value_path == "states.lightScheduleSwitch"
    assert entities["ctw3_light_hours"].value_path == "states.lightSchedule"
    assert entities["ctw3_dnd_hours"].value_path == "states.disturbSchedule"
    # The W5 family has no such reads, so no such entities.
    assert not {"ctw3_light_hours", "ctw3_dnd_hours"} & {e.key for e in get_ble_entities("w5")}
