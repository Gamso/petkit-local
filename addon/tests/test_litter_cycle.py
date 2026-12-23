"""A litter box's running cycle (`events/cycles.py`, issue #197).

The two traces are what a Pura Max 2 (T4 fw 1.652, MQTT) sent on 2026-12-23:
the events, their times, `work_process`, `safe_warn` and `result` are the
issue's. What carries them is rebuilt around those values: a whole report beside
each event, its work state still there after the end, and one `event_id` for a
whole cycle, as a T5 sends it. They go through the real bridge and event store,
on a clock the test holds.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.app_api import serializers
from petkit_local.devices.base import Device
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.events import codes, cycles
from petkit_local.http import appkeys as device_keys
from petkit_local.http.server import create_app
from petkit_local.mqtt.bridge import MQTTBridge
from tests.test_app_api import _Schemas
from tests.test_app_api_updates import _next, feed_env  # noqa: F401 - a fixture

#: 2026-12-23 00:00 for the server. The box is 3508 s behind.
MIDNIGHT = 1_797_984_000.0
BOX_BEHIND = 3508


def at(clock: str) -> float:
    h, m, s = (int(x) for x in clock.split(":"))
    return MIDNIGHT + h * 3600 + m * 60 + s


def report(mode: int | None = None, process: int = 10, warn: int = -1) -> dict[str, Any]:
    """The state a message carries: whole, with a work state while there is one."""
    body: dict[str, Any] = {"litter": {"percent": 60}, "err": {}}
    if mode is not None:
        body["work_state"] = {"work_mode": mode, "work_reason": 2, "work_process": process,
                              "stop_time": 600, "safe_warn": warn}
    return body


def episode(start: str) -> str:
    return f"1_{int(at(start)) - BOX_BEHIND}"


def span(start: str, over: str, result: int) -> dict[str, Any]:
    return {"start_time": int(at(start)) - BOX_BEHIND, "over_time": int(at(over)) - BOX_BEHIND,
            "result": result}


FIRST, SECOND = episode("09:46:47"), episode("09:53:41")
DUMP_TRACE = [
    ("09:46:47", "work_start", FIRST, {"action": 1}, report(1, 10)),
    ("09:52:55", "work_suspend", FIRST, {}, report(1, 21)),
    ("09:53:08", "work_continue", FIRST, {}, report(1, 11)),
    ("09:53:08", "work_suspend", FIRST, {}, report(1, 22, 32768)),
    ("09:53:13", "work_continue", FIRST, {}, report(1, 14)),
    ("09:53:13", "work_suspend", FIRST, {}, report(1, 21)),
    ("09:53:18", "work_continue", FIRST, {}, report(1, 11)),
    ("09:53:30", "dump_over", FIRST, span("09:46:47", "09:53:30", 0), report(1, 11)),
    ("09:53:41", "work_start", SECOND, {"action": 1}, report(1, 10)),
    ("09:59:18", "dump_over", SECOND, span("09:53:41", "09:59:18", 0), report(1, 10)),
    ("09:59:19", "error_start", "1_err", {"err": "full"}, report(1, 10)),
]
SESSION = episode("10:49:17")
MAINTENANCE_TRACE = [
    ("10:49:17", "work_start", SESSION, {"action": 9}, report(9, 10)),
    ("10:49:18", "work_suspend", SESSION, {}, report(9, 22, 524288)),
    ("10:49:43", "work_continue", SESSION, {}, report(9, 14)),
    ("10:51:24", "stop_start", SESSION, {}, report(9, 31)),
    ("10:52:02", "reset_over", SESSION, span("10:49:17", "10:52:02", 5), report(9, 31)),
]


class Box:
    """A T4 behind the real bridge, and a clock of its own."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, store: Any, path: Any) -> None:
        self.now = MIDNIGHT
        self.path = path
        self.store = store
        monkeypatch.setattr(cycles, "time", SimpleNamespace(time=lambda: self.now))
        self.registry = DeviceRegistry(path)
        self.registry.get_or_create(petkit_id=1, device_type="t4", serial_number="SN")
        self._bridge()

    def _bridge(self) -> None:
        self.device = self.registry.get(1)
        self.bridge = MQTTBridge(self.registry, None, event_store=self.store)

    def restart(self) -> None:
        self.registry.save()
        self.registry = DeviceRegistry(self.path)
        self._bridge()

    async def event(self, clock: str, name: str, event_id: str | None = None,
                    content: dict | None = None, state: dict | None = None) -> None:
        self.now = at(clock)
        params: dict[str, Any] = {"content": json.dumps(content or {})}
        if event_id:
            params["event_id"] = event_id
        if state is not None:
            params["state"] = json.dumps(state)
        await self.bridge._handle_event(self.device, name, {"params": params})

    async def post(self, clock: str, state: dict) -> None:
        self.now = at(clock)
        await self.bridge._handle_event(self.device, "property", {"params": state})

    @property
    def cycle(self) -> dict | None:
        return serializers.device_summary(self.device)["cycle"]

    @property
    def last(self) -> dict | None:
        return serializers.device_summary(self.device)["last_cycle"]


@pytest.fixture
def box(monkeypatch, event_store, tmp_path) -> Box:
    return Box(monkeypatch, event_store, tmp_path / "devices.json")


# --- the two traces ---------------------------------------------------------------

@pytest.mark.parametrize("one_id", [True, False])
async def test_the_paused_dump_is_followed_from_start_to_end(box: Box, one_id: bool):
    """Also if this model gave each message an id of its own, which is not known."""
    seen = []
    for i, (clock, name, event_id, content, state) in enumerate(DUMP_TRACE):
        await box.event(clock, name, event_id if one_id else f"1_{i}", content, state)
        seen.append((box.cycle["phase"], box.cycle["started_at"]) if box.cycle else None)
    first, second = at("09:46:47"), at("09:53:41")
    assert seen == [
        ("active", first), ("paused", first), ("active", first), ("paused", first),
        ("active", first), ("paused", first), ("active", first), None,
        ("active", second), None,
        None,  # the error's work state still says "dumping": it reopens nothing
    ]
    assert box.last == {"mode": "dumping", "result": "completed", "started_at": second,
                        "ended_at": at("09:59:18"), "duration_sec": 337}


async def test_a_dumps_usual_length_leaves_its_pauses_out(box: Box):
    for step in DUMP_TRACE[:8]:
        await box.event(*step)
    assert box.last["duration_sec"] == 403
    await box.event(*DUMP_TRACE[8])
    # Three pauses, 13 + 5 + 5 s, although they share one stored row.
    assert box.cycle == {"mode": "dumping", "phase": "active", "pause_reason": None,
                         "started_at": at("09:53:41"), "typical_duration_sec": 380}
    for step in DUMP_TRACE[9:]:
        await box.event(*step)
    await box.event("12:00:00", "work_start", "1_third", {"action": 1}, report(1))
    assert box.cycle["typical_duration_sec"] == 337


async def test_a_maintenance_session_is_followed_to_its_reported_end(box: Box):
    seen = []
    for step in MAINTENANCE_TRACE:
        await box.event(*step)
        seen.append(box.cycle)
    assert [c and c["phase"] for c in seen] == ["active", "paused", "active", "resetting", None]
    for c in seen[:-1]:
        assert c["mode"] == "maintenance" and c["started_at"] == at("10:49:17")
        assert c["pause_reason"] is None and c["typical_duration_sec"] is None
    assert box.last == {"mode": "maintenance", "result": "completed",
                        "started_at": at("10:49:17"), "ended_at": at("10:52:02"),
                        "duration_sec": 165}
    await box.event("11:00:00", "work_start", "1_again", {"action": 9}, report(9))
    assert box.cycle["typical_duration_sec"] is None


async def test_the_status_entity_is_left_as_it_was(box: Box):
    """`device_status` reads `state.workingState`, which nothing here writes."""
    await box.event(*DUMP_TRACE[0])
    await box.event(*DUMP_TRACE[1])
    assert box.device.state["workingState"] == 1
    await box.event(*DUMP_TRACE[7])
    await box.post("09:53:35", report())
    assert box.device.state["workingState"] == -1


# --- what must not close, or reopen, a cycle ----------------------------------------

async def test_a_leveling_reported_during_a_paused_dump_does_not_close_it(box: Box):
    for step in DUMP_TRACE[:2]:
        await box.event(*step)
    before = box.cycle
    await box.event("09:52:58", "work_start", "1_level", {"action": 4}, report(1, 21))
    await box.event("09:53:00", "smooth_over", "1_level", {"result": 3}, report(1, 21))
    assert box.cycle == before and box.last is None
    # The same without a word of the dump in either message.
    await box.event("09:53:02", "work_start", "1_level2", {"action": 4})
    await box.event("09:53:04", "smooth_over", "1_level2", {"result": 3})
    assert box.cycle == before and box.last is None
    await box.event(*DUMP_TRACE[7])
    assert box.cycle is None
    assert (box.last["mode"], box.last["duration_sec"]) == ("dumping", 403)


async def test_a_leveling_the_box_really_does_takes_over(box: Box):
    await box.event("10:00:00", "work_start", "1_a", {"action": 1}, report(1))
    await box.event("10:01:00", "work_start", "1_b", {"action": 4}, report(4))
    assert box.cycle["mode"] == "dumping"  # it may still go back to it
    await box.post("10:02:01", report(4))
    assert (box.cycle["mode"], box.cycle["started_at"]) == ("leveling", at("10:01:00"))
    assert (box.last["mode"], box.last["result"]) == ("dumping", "unknown")


async def test_a_work_state_outliving_its_cycle_opens_nothing(box: Box):
    for step in DUMP_TRACE[8:]:
        await box.event(*step)
    for clock in ("09:59:20", "10:05:00", "10:30:00"):
        await box.post(clock, report(1, 10))
        assert box.cycle is None
    assert box.last["result"] == "completed"
    # Once it has been idle, a work state is news again.
    await box.post("10:31:00", report())
    await box.post("10:32:00", report(1, 10))
    assert box.cycle["mode"] == "dumping" and box.cycle["started_at"] is None


async def test_a_retried_event_changes_nothing(box: Box):
    await box.event(*DUMP_TRACE[8])
    await box.event("09:55:00", *DUMP_TRACE[8][1:])
    assert box.cycle["started_at"] == at("09:53:41")
    await box.event(*DUMP_TRACE[9])
    ended = box.last
    for step in (DUMP_TRACE[8], DUMP_TRACE[9]):
        await box.event("09:59:40", *step[1:])
        assert box.cycle is None and box.last == ended


async def test_a_light_switched_on_during_a_dump_is_not_a_cycle(box: Box):
    await box.event("10:00:00", "work_start", "1_light", {"action": 7})
    assert box.cycle is None
    await box.event(*DUMP_TRACE[8])
    await box.event("10:01:00", "work_start", "1_light2", {"action": 7})
    assert box.cycle["mode"] == "dumping"


# --- an end that never comes ------------------------------------------------------

async def test_a_cycle_that_goes_silent_is_given_up(box: Box):
    await box.event(*DUMP_TRACE[8])
    box.now = at("10:13:40")
    assert box.cycle is not None
    box.now = at("10:13:41")
    assert box.cycle is None
    assert box.last == {"mode": "dumping", "result": "unknown", "started_at": at("09:53:41"),
                        "ended_at": at("09:53:41"), "duration_sec": None}


async def test_a_cycle_given_up_too_soon_goes_on_and_ends_properly(box: Box):
    await box.event(*DUMP_TRACE[8])
    box.now = at("10:20:00")
    assert box.last["result"] == "unknown"
    await box.event("10:20:01", "work_continue", SECOND, {}, report(1, 11))
    assert box.cycle["started_at"] == at("09:53:41") and box.last is None
    box.now = at("11:00:00")
    assert box.last["result"] == "unknown"
    await box.event("11:00:01", "dump_over", SECOND, {"result": 0}, report(1, 11))
    assert box.cycle is None and box.last["result"] == "completed"


async def test_idle_reports_end_a_cycle_the_box_forgot_to_close(box: Box):
    await box.event(*DUMP_TRACE[8])
    await box.post("09:57:00", report())
    assert box.cycle is not None  # its completion may be a moment behind
    await box.post("09:57:30", report())
    box.now = at("09:58:00")
    assert box.cycle is None
    assert box.last["result"] == "unknown" and box.last["ended_at"] == at("09:57:00")
    # Late, but it knows better.
    await box.event("09:58:30", "dump_over", SECOND, span("09:53:41", "09:58:30", 0), report(1))
    assert box.last["result"] == "completed" and box.last["duration_sec"] == 289
    assert box.cycle is None


async def test_one_idle_report_is_not_an_end(box: Box):
    await box.event(*DUMP_TRACE[8])
    await box.post("09:57:00", report())
    await box.post("09:57:30", report(1, 10))
    box.now = at("09:59:00")
    assert box.cycle is not None


async def test_a_partial_report_is_not_an_idle_one(box: Box):
    await box.event(*DUMP_TRACE[8])
    await box.post("09:54:00", {"wifi": {"rsq": -50}})
    box.now = at("09:56:00")
    assert box.cycle is not None


async def test_maintenance_has_no_timeout(box: Box):
    await box.event(*MAINTENANCE_TRACE[0])
    box.now = at("10:49:17") + 3 * 86400
    assert box.cycle["mode"] == "maintenance" and box.cycle["started_at"] == at("10:49:17")


async def test_maintenance_left_while_out_of_reach_ends_on_the_idle_report(box: Box):
    await box.event(*MAINTENANCE_TRACE[0])
    await box.post("13:00:00", report())
    box.now = at("13:01:00")
    assert box.cycle is None
    assert (box.last["mode"], box.last["result"], box.last["ended_at"]) == (
        "maintenance", "unknown", at("13:00:00"))


# --- restarts, and starts nobody saw --------------------------------------------------

async def test_the_start_survives_a_restart(box: Box):
    await box.event(*MAINTENANCE_TRACE[0])
    box.now = at("12:00:00")
    box.restart()
    assert box.cycle["started_at"] == at("10:49:17")
    await box.event("12:00:05", "stop_start", SESSION, {}, report(9, 31))
    assert box.cycle["phase"] == "resetting" and box.cycle["started_at"] == at("10:49:17")
    await box.event("12:00:43", "reset_over", SESSION, {"result": 5}, report(9, 31))
    assert box.cycle is None and box.last["started_at"] == at("10:49:17")
    ended = box.last
    box.restart()
    assert box.last == ended and box.cycle is None


async def test_a_length_measured_across_a_restart_is_not_learned(box: Box):
    """A pause may have come and gone while nobody was listening."""
    for step in DUMP_TRACE[8:10]:
        await box.event(*step)
    await box.event("11:00:00", "work_start", "1_c", {"action": 1}, report(1))
    box.now = at("11:15:00")
    box.restart()
    box.now = at("11:25:00")
    assert box.cycle is not None  # the silence is counted from the restart
    await box.event("11:25:01", "dump_over", "1_c", {"result": 0}, report(1))
    assert box.last["duration_sec"] == 1501
    await box.event("12:00:00", "work_start", "1_d", {"action": 1}, report(1))
    assert box.cycle["typical_duration_sec"] == 337


async def test_a_server_started_mid_cycle_takes_it_without_inventing_a_start(box: Box):
    await box.post("09:55:00", report(1, 10))
    assert box.cycle == {"mode": "dumping", "phase": "active", "pause_reason": None,
                         "started_at": None, "typical_duration_sec": None}
    await box.event(*DUMP_TRACE[9])
    assert box.cycle is None
    # The box's own times are good for the difference, and only for it.
    assert box.last == {"mode": "dumping", "result": "completed", "started_at": None,
                        "ended_at": at("09:59:18"), "duration_sec": 337}


async def test_a_report_overtaking_its_start_does_not_hide_it(box: Box):
    await box.post("09:53:40", report(1, 10))
    await box.event(*DUMP_TRACE[8])
    assert box.cycle["started_at"] == at("09:53:41") and box.last is None


async def test_an_end_alone_is_still_recorded(box: Box):
    await box.event(*DUMP_TRACE[9])
    assert box.cycle is None
    assert box.last["started_at"] is None and box.last["duration_sec"] == 337


# --- values --------------------------------------------------------------------------

@pytest.mark.parametrize(("process", "warn", "expected"), [
    (22, 0, "pet_approaching"), (22, 1, "pet_entered"), (22, 3, "cover_opened"),
    (22, 32768, None), (22, 524288, None), (22, -1, None), (21, 0, None),
])
async def test_a_pause_says_why_only_when_that_is_known(box: Box, process, warn, expected):
    await box.event(*DUMP_TRACE[0])
    await box.event("09:50:00", "work_suspend", FIRST, {}, report(1, process, warn))
    assert (box.cycle["phase"], box.cycle["pause_reason"]) == ("paused", expected)
    await box.event("09:50:10", "work_continue", FIRST, {}, report(1, 11, warn))
    assert box.cycle["pause_reason"] is None


def test_every_known_warning_has_a_key():
    assert codes.SAFE_WARN_KEYS.keys() == codes.SAFE_WARN.keys()


async def test_a_step_without_a_work_state_still_sets_the_phase(box: Box):
    await box.event("10:00:00", "work_start", "1_a", {"action": 0})
    for name, phase in (("work_suspend", "paused"), ("work_continue", "active"),
                        ("stop_start", "resetting")):
        await box.event("10:00:10", name, "1_a")
        assert box.cycle["phase"] == phase


@pytest.mark.parametrize(("event", "action", "result", "expected"), [
    ("clean_over", 0, 0, "completed"), ("clean_over", 0, 1, "canceled"),
    ("clean_over", 0, 2, "failed"), ("clean_over", 0, 3, "canceled"),
    ("clean_over", 0, 4, "failed"), ("clean_over", 0, 77, "unknown"),
    ("clean_over", 0, None, "unknown"), ("dump_over", 1, 3, "canceled"),
    ("smooth_over", 4, 3, "canceled"), ("reset_over", 9, 2, "unknown"),
    ("reset_over", 3, 0, "completed"),
])
async def test_how_a_cycle_ended(box: Box, event, action, result, expected):
    await box.event("10:00:00", "work_start", "1_a", {"action": action}, report(action))
    await box.event("10:01:00", event, "1_a", {"result": result}, report(action))
    assert box.cycle is None and box.last["result"] == expected


async def test_only_a_completed_cycle_teaches_a_length(box: Box):
    await box.event("10:00:00", "work_start", "1_a", {"action": 0}, report(0))
    await box.event("10:01:00", "clean_over", "1_a", {"result": 3}, report(0))
    await box.event("10:02:00", "work_start", "1_b", {"action": 0}, report(0))
    assert box.cycle["typical_duration_sec"] is None


async def test_a_clock_set_right_during_a_cycle_teaches_nothing(box: Box):
    """The box's own difference then holds the correction: 337 s read as 3845."""
    await box.event(*DUMP_TRACE[8])
    content = span("09:53:41", "09:59:18", 0)
    content["over_time"] += BOX_BEHIND
    await box.event("09:59:18", "dump_over", SECOND, content, report(1))
    assert box.last["result"] == "completed" and box.last["duration_sec"] is None
    await box.event("12:00:00", "work_start", "1_c", {"action": 1}, report(1))
    assert box.cycle["typical_duration_sec"] is None


async def test_junk_never_raises(box: Box):
    for state in ({"work_state": "x", "litter": {}}, {"work_state": {"work_mode": "x"}},
                  {"work_state": {"work_mode": 1, "work_process": None}},
                  {"work_state": {"work_mode": 99, "work_process": 10}}):
        await box.post("10:00:00", state)
        await box.event("10:00:00", "work_start", "1_j", {"action": "?"}, state)
        assert box.cycle is None
    await box.event("10:00:01", "dump_over", "1_k", {"start_time": "x", "over_time": [], "result": {}})
    assert box.last["result"] == "unknown" and box.last["duration_sec"] is None


@pytest.mark.parametrize("raw", [
    None, [], "x", {"cycle": 1, "last": [], "typical": "x"},
    {"cycle": {"mode": "x", "phase": "active", "seen_at": 1}},
    {"cycle": {"mode": 1, "phase": "flying", "seen_at": 1}},
    {"cycle": {"mode": 1, "phase": "active"}, "last": {"mode": 1}, "typical": {"1": "x"}},
])
def test_an_unreadable_record_is_dropped(raw):
    device = Device.from_dict({"device_type": "t4", "petkit_id": 1, "litter_cycle": raw})
    assert device.litter_cycle.get("cycle") is None
    summary = serializers.device_summary(device)
    assert summary["cycle"] is None and summary["last_cycle"] is None


def test_other_devices_have_no_cycle():
    feeder = Device(device_type="d4sh", petkit_id=2)
    cycles.observe(feeder, "work_start", {"action": 1}, report(1))
    assert feeder.litter_cycle == {}
    fountain = Device(device_type="w7h", petkit_id=3)
    cycles.observe(fountain, "work_start", {"action": 4}, report(4))
    assert serializers.device_summary(fountain)["cycle"] is None


# --- HTTP ---------------------------------------------------------------------------

async def test_a_box_on_http_is_followed_by_its_numeric_codes(event_store):
    """Codes 3, 14 and 7 are the `work_start`, `stop_start` and `reset_over` of a
    box that reports over HTTP, with the same state beside them."""
    registry = DeviceRegistry()
    device = registry.get_or_create(petkit_id=1, device_type="t5", serial_number="SN")
    app = create_app(registry, {"capture": False, "api_url": "http://localhost/6/"})
    app[device_keys.EVENT_STORE] = event_store
    client = TestClient(TestServer(app))
    await client.start_server()

    async def send(code: str, content: dict, state: dict) -> dict:
        r = await client.post("/6/t5/dev_event_report", data={
            "eventType": code, "event_id": "1_5", "content": json.dumps(content),
            "state": json.dumps(state)}, headers={"X-Device": "id=1&type=T5"})
        assert r.status == 200
        return serializers.device_summary(device)

    camel = {"litter": {}, "workState": {"workMode": 9, "workProcess": 22, "safeWarn": 3}}
    try:
        summary = await send("3", {"action": 9}, report(9))
        assert summary["cycle"]["mode"] == "maintenance" and summary["cycle"]["started_at"]
        r = await client.post("/6/t5/dev_state_report", data={"state": json.dumps(camel)},
                              headers={"X-Device": "id=1&type=T5"})
        assert r.status == 200
        assert serializers.device_summary(device)["cycle"]["pause_reason"] == "cover_opened"
        assert (await send("14", {"action": 9}, report(9, 31)))["cycle"]["phase"] == "resetting"
        summary = await send("7", {"result": 5}, report(9, 31))
        assert summary["cycle"] is None and summary["last_cycle"]["result"] == "completed"
    finally:
        await client.close()


def test_a_t4_calibration_uses_its_own_name_and_results():
    device = Device(device_type="t4", petkit_id=1)
    cycles.observe(device, "3", {"action": 6}, report(6), now=100.0)
    assert cycles.current(device, 101.0)["mode"] == "litter calibration"
    cycles.observe(device, "18", {"result": 1}, report(6), now=102.0)
    assert cycles.current(device, 103.0) is None
    assert cycles.last(device, 103.0)["result"] == "completed"
    other = Device(device_type="t5", petkit_id=2)
    cycles.observe(other, "3", {"action": 6}, report(6), now=100.0)
    assert cycles.current(other, 101.0) is None


# --- /ws ----------------------------------------------------------------------------

async def test_each_change_reaches_the_app_as_a_device_message(feed_env):  # noqa: F811
    registry = feed_env.registry
    registry.get_or_create(petkit_id=1, device_type="t4", serial_number="SN1")
    bridge = MQTTBridge(registry, None, event_store=feed_env.store, hub=feed_env.hub)
    device = registry.get(1)
    schemas = _Schemas()
    ws = await feed_env.connect()
    hello = await _next(ws, "hello")
    schemas.check(hello, "UpdateHello")
    assert all(d["cycle"] is None and d["last_cycle"] is None for d in hello["devices"])

    async def send(name: str, content: dict, state: dict) -> dict:
        await bridge._handle_event(device, name, {"params": {
            "event_id": "1_9", "content": json.dumps(content), "state": json.dumps(state)}})
        while True:
            message = await _next(ws, "device")
            schemas.check(message, "UpdateDevice")
            if message["device"]["id"] == 1:
                return message["device"]

    started = (await send("work_start", {"action": 1}, report(1)))["cycle"]
    assert (started["mode"], started["phase"]) == ("dumping", "active")
    assert (await send("work_suspend", {}, report(1, 22, 1)))["cycle"]["pause_reason"] == "pet_entered"
    resumed = (await send("work_continue", {}, report(1, 11)))["cycle"]
    assert resumed == started
    ended = await send("dump_over", {"result": 0}, report(1, 11))
    assert ended["cycle"] is None and ended["last_cycle"]["result"] == "completed"
    r = await feed_env.get("/devices/1", feed_env.token)
    detail = (await r.json())["device"]
    schemas.check(detail, "DeviceDetail")
    assert detail["last_cycle"] == ended["last_cycle"]
    await ws.close()
