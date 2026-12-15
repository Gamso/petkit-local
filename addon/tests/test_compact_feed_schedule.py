"""The `Feeding Schedule` text entity as `07:00=10, 18:30=10` (`ha/compact_feed.py`).

Home Assistant drops an MQTT text state over 255 characters, and a feeding
plan as JSON passes that at about four meals, so HA kept showing an old plan
and saving it back overwrote the real one (upstream alex-so-3/petkit-local#69).
"""
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.devices.base import Refused
from petkit_local.devices.ble import BLERegistry
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.ha import compact_feed
from petkit_local.ha.categories import get_entities_for_device
from petkit_local.ha.commands import SINGLE_HOPPER_AMOUNT, TEXT_MAX_LENGTH, handle_ha_command
from petkit_local.ha.compact_feed import (
    feed_schedule_text,
    format_compact_feed,
    parse_compact_feed,
)
from petkit_local.ha.publisher import HAPublisher
from petkit_local.ha.schedules import check_raw_schedule_text
from petkit_local.web.appkeys import HA_PUBLISHER
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app


def _single(meals, re_="1,2,3,4,5,6,7"):
    return {"v": 2, "schedule": [{"re": re_, "it": [
        {"id": f"n_{t}", "t": t, "a": a} for t, a in meals]}]}


def _dual(meals, re_="1,2,3,4,5,6,7"):
    return {"v": 2, "schedule": [{"re": re_, "it": [
        {"id": f"n_{t}", "t": t, "a1": a1, "a2": a2} for t, a1, a2 in meals]}]}


def _device(device_type, feed=None):
    d = DeviceRegistry().get_or_create(petkit_id=1, device_type=device_type,
                                       serial_number="SN1")
    if feed is not None:
        d.config["feed_schedule"] = feed
    return d


def _meals(device):
    return [{k: v for k, v in m.items() if k != "id"}
            for m in device.config["feed_schedule"]["schedule"][0]["it"]]


# --- the format -------------------------------------------------------------

def test_single_hopper_round_trip_in_the_devices_own_unit():
    text = format_compact_feed(_single([(43200, 20), (18000, 10), (84600, 10)]), dual=False)
    assert text == "05:00=10, 12:00=20, 23:30=10"
    groups = parse_compact_feed(text, dual=False)
    assert [(m["t"], m["a"]) for m in groups[0]["it"]] == [(18000, 10), (43200, 20), (84600, 10)]
    assert all(set(m) == {"id", "t", "a"} for m in groups[0]["it"])


def test_dual_hopper_round_trip_carries_both_hoppers():
    text = format_compact_feed(_dual([(25200, 1, 0), (66600, 0, 2)]), dual=True)
    assert text == "07:00=1+0, 18:30=0+2"
    groups = parse_compact_feed(text, dual=True)
    assert [(m["t"], m["a1"], m["a2"]) for m in groups[0]["it"]] == [(25200, 1, 0), (66600, 0, 2)]


def test_a_bare_time_is_the_panels_new_meal():
    assert parse_compact_feed("7:30", dual=False)[0]["it"][0]["a"] == SINGLE_HOPPER_AMOUNT
    assert compact_feed.NEW_SINGLE_MEAL == SINGLE_HOPPER_AMOUNT
    meal = parse_compact_feed("7:30, 8:00=2", dual=True)[0]["it"]
    assert [(m["a1"], m["a2"]) for m in meal] == [(1, 0), (2, 0)]


def test_none_is_a_plan_with_no_meals():
    assert parse_compact_feed("none", dual=False) == [{"re": "1,2,3,4,5,6,7", "it": []}]
    assert format_compact_feed({}, dual=False) == "none"
    # A new plan holds one empty group: still no meals.
    assert format_compact_feed({"schedule": [{"re": "1,2,3,4,5,6,7", "it": []}]},
                               dual=True) == "none"


def test_twenty_meals_fit_where_four_did_not():
    text = format_compact_feed(_dual([(h * 3600, 1, 1) for h in range(20)]), dual=True)
    assert len(text) <= TEXT_MAX_LENGTH
    four = _dual([(t, 1, 0) for t in (18000, 43200, 68400, 84600)])
    for g in four["schedule"]:
        g["itemJsonString"] = json.dumps(g["it"], separators=(",", ":"), sort_keys=True)
    assert len(json.dumps(four)) > TEXT_MAX_LENGTH


@pytest.mark.parametrize("text", ["", "   ", "25:00=10", "07:60", "07:00=0", "07:00=x",
                                  "seven", "07:00=256", "07:00=10+1"])
def test_malformed_single_hopper_saves_are_refused(text):
    assert parse_compact_feed(text, dual=False) is None


@pytest.mark.parametrize("text", ["", "07:00=0+0", "07:00=1+256", "07:00=+1"])
def test_malformed_dual_hopper_saves_are_refused(text):
    assert parse_compact_feed(text, dual=True) is None


def test_weekday_groups_stay_json():
    assert format_compact_feed(_single([(18000, 10)], re_="1,2,3,4,5"), dual=False) is None
    two = _single([(18000, 10)])
    two["schedule"].append({"re": "1", "it": [{"id": "n_1", "t": 60, "a": 10}]})
    assert format_compact_feed(two, dual=False) is None


# --- what Home Assistant is shown -------------------------------------------

def test_published_value_is_compact_or_json():
    assert feed_schedule_text(_device("d4", _single([(18000, 10)]))) == "05:00=10"
    assert feed_schedule_text(_device("d4sh", _dual([(18000, 1, 1)]))) == "05:00=1+1"
    weekdays = _dual([(18000, 1, 1)], re_="2,3,4,5,6")
    assert json.loads(feed_schedule_text(_device("d4sh", weekdays))) == weekdays


def test_the_ha_state_document_carries_it():
    pub = HAPublisher.__new__(HAPublisher)
    pub.go2rtc = None
    d = _device("d4h", _single([(18000, 20)]))
    assert HAPublisher._build_state(pub, d)["feed_schedule"] == "05:00=20"


# --- what a save from Home Assistant (or the app) does ----------------------

def _text_entity(device):
    entity = next(e for e in get_entities_for_device(device) if e.key == "feeding_schedule")
    assert entity.name == "Feeding Schedule"
    return entity


def test_a_compact_save_replaces_the_meals_and_keeps_the_one_off_feeds():
    deferred = [{"id": "d_20261215_61200", "a": 10, "fire_at": 1_900_000_000}]
    d = _device("d4", {**_single([(18000, 10)]), "deferred": deferred})
    command = handle_ha_command(d, _text_entity(d), "06:00=10, 18:00=20")
    assert command is not None
    assert _meals(d) == [{"t": 21600, "a": 10}, {"t": 64800, "a": 20}]
    plan = d.config["feed_schedule"]
    assert plan["deferred"] == deferred and plan["v"] == 2
    group = plan["schedule"][0]
    assert json.loads(group["itemJsonString"]) == group["it"]


def test_a_dual_hopper_compact_save():
    d = _device("d4sh")
    handle_ha_command(d, _text_entity(d), "07:00=1+0, 18:30=0+1")
    assert _meals(d) == [{"t": 25200, "a1": 1, "a2": 0}, {"t": 66600, "a1": 0, "a2": 1}]


@pytest.mark.parametrize("text", ["", "07:00=lots"])
def test_a_bad_save_is_refused_and_keeps_the_plan(text):
    feed = _single([(18000, 10)])
    d = _device("d4", json.loads(json.dumps(feed)))
    with pytest.raises(Refused):
        handle_ha_command(d, _text_entity(d), text)
    assert d.config["feed_schedule"] == feed


def test_a_json_save_still_works():
    d = _device("d4")
    handle_ha_command(d, _text_entity(d), json.dumps(_single([(18000, 30)])))
    assert _meals(d) == [{"t": 18000, "a": 30}]


def test_the_app_accepts_the_compact_form_and_refuses_a_bad_one():
    d = _device("d4sh")
    check_raw_schedule_text(d, "feed_schedule", "07:00=1+1")
    with pytest.raises(Refused):
        check_raw_schedule_text(d, "feed_schedule", "07:00=1+1+1")


# --- a panel save is shown in Home Assistant at once ------------------------

class _Bridge:
    _client = object()

    async def publish_to_device(self, device, suffix, payload):
        pass


class _Publisher:
    def __init__(self):
        self.published = []

    async def publish_state(self, device):
        self.published.append(feed_schedule_text(device))


async def test_a_panel_save_republishes_the_ha_state():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=1, device_type="d4sh", serial_number="SN").mqtt_connected = True
    app = create_panel_app(reg, BLERegistry(), EventHub(),
                           {"api_url": "http://x/6/", "mqtt_tls": True, "mqtt_tls_port": 443,
                            "capture": False, "capture_dir": "/nope"}, _Bridge())
    publisher = _Publisher()
    app[HA_PUBLISHER] = publisher
    async with TestClient(TestServer(app)) as c:
        r = await c.post("/api/devices/1/schedule",
                         json={"target": "feed_schedule", "value": _dual([(25200, 1, 1)])})
        assert r.status == 200
    assert publisher.published == ["07:00=1+1"]
