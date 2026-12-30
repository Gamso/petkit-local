"""A Bluetooth fountain's warnings as timeline events (`devices/ble/alerts.py`)."""
from __future__ import annotations

import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.devices.ble import BLEDevice, BLERegistry, record_alerts
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.events import codes
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app

ID = 700
#: Noon today, so that a pair of rows stays on one day whenever this runs.
_noon = time.localtime()
NOON = time.mktime((*_noon[:3], 12, 0, 0, 0, 0, -1))


@pytest.fixture
def ble() -> BLEDevice:
    return BLERegistry().register(ble_type="ctw3", petkit_id=ID, link_with=10,
                                  mac="AABBCCDDEE02", secret="00")


async def _rows(store) -> list[dict]:
    rows = await store.query_timeline(device_id=ID, limit=50)
    return sorted(rows, key=lambda r: r["ts"])


async def test_a_warning_is_one_row_when_it_begins_and_one_when_it_ends(ble, event_store):
    for step, raised in enumerate((0, 1, 1, 1, 0, 0)):
        await record_alerts(event_store, ble, {"lackWarning": raised}, now=NOON + step * 60)
    start, over = await _rows(event_store)
    assert (start["event_type"], over["event_type"]) == (codes.BLE_ALERT_START, codes.BLE_ALERT_OVER)
    assert (start["ts"], over["ts"]) == (NOON + 60, NOON + 240)
    assert start["related_event"] == over["related_event"]
    assert start["event_kind"] == over["event_kind"] == codes.KIND_ERROR
    assert ble.history["alerts"] == {}


async def test_a_restart_neither_repeats_nor_loses_a_warning(ble, event_store):
    await record_alerts(event_store, ble, {"lackWarning": 1}, now=NOON)
    again = BLEDevice.from_dict(json.loads(json.dumps(ble.to_dict())))
    assert await record_alerts(event_store, again, {"lackWarning": 1}, now=NOON + 60) == 0
    assert await record_alerts(event_store, again, {"lackWarning": 0}, now=NOON + 120) == 1
    assert len(await _rows(event_store)) == 2


async def test_a_reading_without_the_flag_says_nothing(ble, event_store):
    await record_alerts(event_store, ble, {"lackWarning": 1}, now=NOON)
    assert await record_alerts(event_store, ble, {"mode": 1}, now=NOON + 60) == 0
    assert await record_alerts(event_store, ble, None, now=NOON + 60) == 0
    assert "lackWarning" in ble.history["alerts"]


async def test_two_warnings_are_two_episodes_and_keep_the_drinks_cursor(ble, event_store):
    ble.history = {"cursor": 5.0}
    assert await record_alerts(event_store, ble, {"lackWarning": 1, "filterWarning": 1},
                               now=NOON) == 2
    assert len({r["related_event"] for r in await _rows(event_store)}) == 2
    assert ble.history["cursor"] == 5.0


async def test_a_store_that_fails_is_tried_again(ble, event_store, monkeypatch):
    with monkeypatch.context() as m:
        async def broken(row):
            raise OSError("disk full")
        m.setattr(event_store, "record_event", broken)
        assert await record_alerts(event_store, ble, {"lackWarning": 1}, now=NOON) == 0
    assert await record_alerts(event_store, ble, {"lackWarning": 1}, now=NOON + 60) == 1


async def test_the_panel_is_told_and_no_phone_is(ble, event_store):
    hub = EventHub()
    seen = []
    hub.publish = lambda *a, **k: seen.append((a, k))
    await record_alerts(event_store, ble, {"lackWarning": 1}, hub=hub, now=NOON)
    (_, _, text), kwargs = seen[0]
    assert text == "Water low: started" and kwargs["detail"]["is_new"] is False


async def test_the_timeline_shows_it_like_any_devices_error(event_store):
    registry = BLERegistry()
    fountain = registry.register(ble_type="ctw3", petkit_id=ID, link_with=10,
                                 mac="AABBCCDDEE02", secret="00")
    app = create_panel_app(DeviceRegistry(), registry, EventHub(), {}, event_store=event_store)
    async with TestClient(TestServer(app)) as client:
        async def day() -> dict:
            return await (await client.get("/api/timeline")).json()

        await record_alerts(event_store, fountain, {"lackWarning": 1}, now=NOON)
        body = await day()
        (card,) = body["sessions"]
        assert card["label"] == "Error - water low" and card["advice"] == "Refill the fountain."
        assert card["device_name"] == fountain.model_name
        assert body["counts"]["fault"] == 1

        await record_alerts(event_store, fountain, {"lackWarning": 0}, now=NOON + 600)
        card = next(c for c in (await day())["sessions"] if c["event_type"] == codes.BLE_ALERT_START)
        assert "Error cleared - water low" in json.dumps(card)
        assert card["advice"] == ""


@pytest.mark.parametrize("ble_type, states", [
    ("ctw3", {"lackWarning", "breakdownWarning", "filterWarning", "lowBattery"}),
    ("w5", {"warningWaterMissing", "warningBreakdown", "warningFilter"})])
def test_every_flag_is_one_its_parser_sends_and_has_words(ble_type, states):
    from petkit_local.devices.ble import _CTW3_BYTE_FIELDS, _W5_STATUS_STATE_OFFSETS
    sent = _CTW3_BYTE_FIELDS if ble_type == "ctw3" else _W5_STATUS_STATE_OFFSETS
    assert states <= set(sent) and states <= set(codes.BLE_FOUNTAIN_ALERT_FLAGS)
    for flag in states:
        assert codes.error_flag_label(flag, ble_type) != flag
        assert codes.fault_help(flag, ble_type).advice
