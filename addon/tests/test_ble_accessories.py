"""Pairing a BLE accessory, and the chain it unlocks.

A K3 purifier or W5 fountain has no network identity: a mains-powered
neighbour relays for it. The device does NOT discover accessories — it pulls a
list from the cloud and scans for exactly those MACs, and no firmware has any
way to report a newly-found one upward. Pairing happens in PetKit's app, i.e.
in the cloud, so with the app gone the cloud is us and the pairing has to be
entered here.

Everything downstream of that already existed and was completely untested,
which is how it stayed unreachable for so long.
"""
import asyncio
import base64
import json
import logging
import tempfile
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.devices import payloads
from petkit_local.devices.ble import BLEDevice, BLERegistry, normalize_mac
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.http import appkeys as device_keys
from petkit_local.http.server import create_app
from petkit_local.mqtt.bridge import MQTTBridge
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app

HDR = {"X-Device": "id=10&sn=SN10"}
DEVICE_CONFIG = {"api_url": "http://x/6/", "mqtt_port": 1883, "proxy_mode": False,
                 "proxy_upstream": "", "proxy_block_run_cmd": True, "capture": False}


def _panel(reg=None, ble=None):
    reg = reg or DeviceRegistry()
    ble = ble or BLERegistry()
    cfg = {"api_url": "http://x/6/", "capture": False, "capture_dir": "/nope"}
    return create_panel_app(reg, ble, EventHub(), cfg, None), reg, ble


async def _client(app):
    c = TestClient(TestServer(app))
    await c.start_server()
    return c


async def _pair(c, **over):
    body = {"ble_type": "w5", "petkit_id": 700, "mac": "AA:BB:CC:DD:EE:FF",
            "secret": "s3cret", "link_with": 10}
    body.update(over)
    return await c.post("/api/ble", json=body)


# --- MAC handling -----------------------------------------------------------

@pytest.mark.parametrize("written, seen", [
    ("AA:BB:CC:DD:EE:FF", "aa:bb:cc:dd:ee:ff"),
    ("aa-bb-cc-dd-ee-ff", "AABBCCDDEEFF"),
    ("aabbccddeeff", "AA:BB:CC:DD:EE:FF"),
])
def test_a_mac_matches_however_either_side_spelled_it(written, seen):
    """The MAC arrives from two directions that do not agree on formatting —
    typed by a person, and read out of a relayed frame — and a mismatch is
    invisible: the frame is dropped by a debug log with nothing to show."""
    reg = BLERegistry()
    reg.register(ble_type="w5", petkit_id=700, mac=normalize_mac(written), link_with=10)
    assert reg.get_by_mac(seen) is not None


@pytest.mark.parametrize("bad", ["", "not-a-mac", "AA:BB:CC", "AA:BB:CC:DD:EE:GG", "1234567890123"])
def test_an_unusable_mac_is_rejected_rather_than_stored(bad):
    assert normalize_mac(bad) == ""


# --- pairing ----------------------------------------------------------------

async def test_pairing_makes_the_accessory_appear_everywhere_at_once():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        body = await (await _pair(c)).json()
        assert [a["petkit_id"] for a in body["accessories"]] == [700]

        dev = ble.get(700)
        assert dev.ble_type == "w5" and dev.link_with == 10
        # Stored canonical, so a frame in any spelling still matches.
        assert dev.mac == "AABBCCDDEEFF"
    finally:
        await c.close()


async def test_the_wire_entry_is_exactly_the_five_keys_the_firmware_parses():
    """`ble_relay_network.c` logs `dev[%d],id/mac/secret/interval/type` — those
    five names ARE the protocol, so the form is not a UI convenience."""
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        body = await (await _pair(c)).json()
        entry = body["accessories"][0]["wire_entry"]
        assert set(entry) == {"id", "mac", "secret", "interval", "type"}
        assert entry["id"] == 700 and entry["type"] == 14  # 14 = W5, per localkit
    finally:
        await c.close()


async def test_the_forms_pace_is_stored_and_pairing_again_without_one_keeps_it():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)

    async def paces(**over):
        row = (await (await _pair(c, **over)).json())["accessories"][0]
        return row["poll_every"], row["wire_entry"]["interval"]

    try:
        assert await paces() == (1800, 240)
        assert await paces(poll_seconds=14400) == (14400, 240)
        assert await paces(poll_seconds=0) == (14400, 240)
        assert await paces(poll_seconds="junk", interval=60) == (14400, 240)
    finally:
        await c.close()


async def test_an_id_that_is_already_a_real_device_is_refused():
    """An accessory shares the `petkit_{id}` HA identity and the
    `petkit-local/{id}/state` topic with real devices, so a collision makes two
    devices fight over one entity set."""
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        r = await _pair(c, petkit_id=10)
        assert r.status == 409
        assert ble.get(10) is None
    finally:
        await c.close()


async def test_one_mac_cannot_be_paired_twice():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        assert (await _pair(c)).status == 200
        # Same MAC, different spelling, different id.
        assert (await _pair(c, petkit_id=701, mac="aabbccddeeff")).status == 409
    finally:
        await c.close()


@pytest.mark.parametrize("over, status", [
    ({"ble_type": "zz"}, 400),          # no entities would ever be published
    ({"ble_type": ""}, 400),
    ({"mac": "nope"}, 400),
    ({"petkit_id": -1}, 400),
    ({"link_with": 999}, 400),          # parent does not exist
])
async def test_bad_input_is_refused_with_a_reason(over, status):
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        r = await _pair(c, **over)
        assert r.status == status
        assert (await r.json())["error"]
    finally:
        await c.close()


async def test_unpairing_removes_it_and_says_what_it_did_not_do():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        await _pair(c)
        body = await (await c.delete("/api/ble/700")).json()
        assert body["ok"] is True and body["accessories"] == []
        assert ble.get(700) is None
        # HA keeps the entities — nothing publishes an empty discovery payload.
        assert "Home Assistant" in body["note"]
        assert (await c.delete("/api/ble/700")).status == 404
    finally:
        await c.close()


# --- what pairing unlocks: the relay list -----------------------------------

async def test_the_device_is_told_to_scan_for_a_paired_accessory():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    ble = BLERegistry()
    ble.register(ble_type="w5", petkit_id=700, mac="AABBCCDDEEFF",
                 secret="s3cret", interval=240, link_with=10)
    app = create_app(reg, dict(DEVICE_CONFIG))
    app[device_keys.BLE_REGISTRY] = ble
    c = await _client(app)
    try:
        body = await (await c.get("/6/t5/dev_ble_device", headers=HDR)).json()
        assert body["result"]["nextTick"] == 3600
        # Lowercase on the wire: stored uppercase for comparison, sent in the
        # shape every captured cloud `dev_ble_device` uses.
        assert body["result"]["list"] == [
            {"id": 700, "mac": "aabbccddeeff", "secret": "s3cret",
             "interval": 240, "type": 14}]
    finally:
        await c.close()


async def test_nothing_paired_omits_the_list_key_entirely():
    """No accessories means NO `list` key — not `list: []`.

    1.8.1 sent the empty array, because PetKit's own cloud does (captured 234
    times in one session). Owners then reported it crashing devices, so 1.8.2
    put the omission back; the analogy lost to the field. See
    `http/handlers/ble_device.py` for what those reports do and do not pin down.

    `nextTick` is sent either way and is not implicated: with no `list` there
    used to be no `nextTick` either, which left a parent with nothing paired
    holding neither a list nor a time to ask again.

    Over MQTT the same answer is no answer at all: wrapped in the envelope
    the real cloud uses for `user/get` it would be long enough to be parsed."""
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app = create_app(reg, dict(DEVICE_CONFIG))
    app[device_keys.BLE_REGISTRY] = BLERegistry()
    c = await _client(app)
    try:
        http_body = await (await c.get("/6/t5/dev_ble_device", headers=HDR)).json()
        assert "list" not in http_body["result"]
        assert http_body["result"]["nextTick"] == 3600
    finally:
        await c.close()

    bridge = MQTTBridge(reg, None, BLERegistry())
    assert bridge._user_get_payload(reg.get(10), "dev_ble_device") is None


async def test_both_transports_list_the_same_accessories():
    """They have drifted apart once already. Over MQTT the list is carried in
    the `user/get` envelope, but what is in it is the HTTP `result`."""
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    ble = BLERegistry()
    ble.register(ble_type="w5", petkit_id=700, mac="AABBCCDDEEFF",
                 secret="s3cret", interval=240, link_with=10)
    app = create_app(reg, dict(DEVICE_CONFIG))
    app[device_keys.BLE_REGISTRY] = ble
    c = await _client(app)
    try:
        http_body = await (await c.get("/6/t5/dev_ble_device", headers=HDR)).json()
    finally:
        await c.close()

    frame = MQTTBridge(reg, None, ble)._user_get_payload(reg.get(10), "dev_ble_device")
    payload = dict(frame["payload"])
    assert payload.pop("dataType") == "dev_ble_device"
    assert payload == http_body["result"]


async def test_a_k3_is_never_put_in_the_relay_list():
    """It is attached by naming it on the parent instead; listing it as well
    makes the firmware treat it as a second, unpaired device.

    A W5 is paired to the same parent so the exclusion is proven by what the
    list CONTAINS, not only by its being absent — with the K3 alone, an answer
    that wrongly listed it and an answer that correctly omitted the key would
    both have to be told apart by the key's presence, and only one of those two
    bugs is the one this test is for."""
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    ble = BLERegistry()
    ble.register(ble_type="k3", petkit_id=555, mac="AABBCCDDEE01", link_with=10)
    app = create_app(reg, dict(DEVICE_CONFIG))
    app[device_keys.BLE_REGISTRY] = ble
    c = await _client(app)
    try:
        body = await (await c.get("/6/t5/dev_ble_device", headers=HDR)).json()
        assert "list" not in body["result"], "the K3 was listed"

        ble.register(ble_type="w5", petkit_id=700, mac="AABBCCDDEEFF",
                     secret="s3cret", interval=240, link_with=10)
        body = await (await c.get("/6/t5/dev_ble_device", headers=HDR)).json()
        assert [e["id"] for e in body["result"]["list"]] == [700]
    finally:
        await c.close()


# --- editing what is already paired (issue #217) ----------------------------

async def _edit_env(ble_type="w5"):
    """Two parents on MQTT and one accessory on the first, behind the panel."""
    bridge, reg, ble = _bridge_with("t4", ble_type=ble_type, interval=240)
    other = reg.get_or_create(petkit_id=11, device_type="t4", serial_number="SN11")
    other.mqtt_connected = True
    ble.register(petkit_id=700, serial_number="Kitchen", scan_type=14, poll_seconds=600)
    app = create_panel_app(reg, ble, EventHub(), {"capture": False}, bridge)
    return await _client(app), bridge, ble


def _told(bridge):
    """`(parent, service)` for each publish: which parent heard what."""
    return [(topic.split("/")[3], topic.rsplit("/", 1)[1]) for topic, _ in bridge._client.sent]


async def test_editing_changes_only_what_was_sent():
    c, bridge, ble = await _edit_env()
    try:
        r = await c.post("/api/ble/700", json={"poll_seconds": 14400, "secret": ""})
        row = (await r.json())["accessories"][0]
        assert (row["poll_seconds"], row["poll_every"]) == (14400, 14400)
        dev = ble.get(700)
        assert (dev.secret, dev.serial_number, dev.scan_type, dev.link_with) == (
            "s", "Kitchen", 14, 10)
        # The pace is ours alone: no parent has anything to refetch.
        assert _told(bridge) == []
    finally:
        await c.close()


async def test_editing_can_give_a_value_back_to_its_default():
    """What pairing again could not do: there, an empty value means "keep"."""
    c, _, ble = await _edit_env()
    try:
        await c.post("/api/ble/700", json={"poll_seconds": 0, "scan_type": 0,
                                           "serial_number": ""})
        dev = ble.get(700)
        assert (dev.poll_every, dev.scan_type, dev.serial_number) == (1800, 0, "")
    finally:
        await c.close()


async def test_moving_an_accessory_tells_both_parents():
    c, bridge, ble = await _edit_env()
    try:
        assert (await c.post("/api/ble/700", json={"link_with": 11})).status == 200
        assert ble.get(700).link_with == 11
        told = _told(bridge)
        assert len({parent for parent, _ in told}) == 2
        assert {service for _, service in told} == {"ble_relay_update"}
    finally:
        await c.close()


async def test_moving_a_k3_unlinks_it_from_the_parent_it_leaves():
    c, bridge, _ = await _edit_env("k3")
    try:
        await c.post("/api/ble/700", json={"link_with": 11})
        links = [json.loads(payload)["params"]["k3Id"] for _, payload in bridge._client.sent]
        assert links == [0, 700]
    finally:
        await c.close()


@pytest.mark.parametrize("bad", [
    {"mac": "nope"}, {"mac": ""}, {"mac": "11:22:33:44:55:66"},    # the last is taken
    {"link_with": 999}, {"link_with": 0}, {"poll_seconds": None}, {"poll_seconds": -5},
    {"scan_type": "x"}, [1]])
async def test_a_bad_edit_changes_nothing(bad):
    c, bridge, ble = await _edit_env()
    ble.register(ble_type="w5", petkit_id=701, mac="112233445566", link_with=10)
    before = ble.get(700).to_dict()
    try:
        body = {"serial_number": "New", **bad} if isinstance(bad, dict) else bad
        r = await c.post("/api/ble/700", json=body)
        assert r.status == 400 and (await r.json())["error"]
        assert ble.get(700).to_dict() == before
        assert _told(bridge) == []
        assert (await c.post("/api/ble/799", json={})).status == 404
    finally:
        await c.close()


async def test_an_edit_survives_a_restart(tmp_path):
    path = tmp_path / "ble_devices.json"
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10")
    ble = BLERegistry(path)
    ble.register(ble_type="w5", petkit_id=700, mac="AABBCCDDEEFF", link_with=10)
    c = await _client(create_panel_app(reg, ble, EventHub(), {"capture": False}, None))
    try:
        await c.post("/api/ble/700", json={"poll_seconds": 3600})
    finally:
        await c.close()
    assert BLERegistry(path).get(700).poll_every == 3600


# --- what pairing unlocks: a relayed frame reaching HA ----------------------

class _FakePublisher:
    def __init__(self):
        self.states = []

    async def publish_ble_discovery(self, dev):
        pass

    async def publish_ble_state(self, dev):
        self.states.append(dev.petkit_id)

    async def publish_state(self, device):
        pass

    async def publish_availability(self, device):
        pass


async def test_a_relayed_w5_frame_reaches_home_assistant():
    """The whole chain, which had no test: a paired accessory, a frame arriving
    under its MAC, decoded into the state the entity value_paths read."""
    import base64

    reg = DeviceRegistry()
    parent = reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    ble = BLERegistry()
    ble.register(ble_type="w5", petkit_id=700, mac="AABBCCDDEEFF", link_with=10)
    pub = _FakePublisher()
    bridge = MQTTBridge(reg, pub, ble)

    # cmd 230 status frame: powerStatus=1, mode=2, runningStatus=1, filter=65%.
    data = bytes([1, 2, 0, 0, 1, 0, 0, 0, 0, 0, 65, 1])
    await bridge._handle_event(parent, "ble_response", {"params": {"content": json.dumps({
        "device": {"mac": "aa:bb:cc:dd:ee:ff"},   # a different spelling on purpose
        "payload": [{"cmd": 230, "data": base64.b64encode(data).decode()}],
    })}})

    dev = ble.get(700)
    assert dev.state["states"]["powerStatus"] == 1
    assert dev.state["consumables"]["filterPercentage"] == 65
    assert 700 in pub.states


async def test_k3_consumables_ride_in_on_the_parents_own_report():
    reg = DeviceRegistry()
    parent = reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    ble = BLERegistry()
    ble.register(ble_type="k3", petkit_id=555, mac="AABBCCDDEE01", link_with=10)
    pub = _FakePublisher()
    bridge = MQTTBridge(reg, pub, ble)

    await bridge._handle_event(parent, "property", {"params": {"battery": 88, "liquid": 60}})
    k3 = ble.get(555)
    assert k3.state["consumables"] == {"battery": 88, "liquid": 60}
    assert 555 in pub.states


# --- what pairing unlocks: the K3 block in device_info ----------------------

def test_a_linked_k3_is_named_in_the_parents_device_info():
    reg = DeviceRegistry()
    parent = reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    ble = BLERegistry()
    ble.register(ble_type="k3", petkit_id=555, mac="AABBCCDDEE01",
                 serial_number="K3SN", secret="k3s", link_with=10)

    info = payloads.to_device_info(parent, ble)["result"]
    assert info["withK3"] == 1 and info["k3Id"] == 555
    assert info["k3Device"]["mac"] == "AABBCCDDEE01"
    assert info["k3Device"]["sn"] == "K3SN"


def test_no_k3_says_so_explicitly():
    reg = DeviceRegistry()
    parent = reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    assert payloads.to_device_info(parent, BLERegistry())["result"]["withK3"] == 0


# --- pairing a K3 tells the parent about it ---------------------------------

async def test_pairing_a_k3_writes_k3id_on_the_parent():
    """A K3 is not in the relay list, so this property is the only thing that
    links it. Queued for the heartbeat when the parent is not on MQTT."""
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        await _pair(c, ble_type="k3", petkit_id=555, mac="AABBCCDDEE01")
        queued = [json.loads(x) if isinstance(x, str) else x
                  for x in reg.get(10).command_queue]
        assert any(q.get("params", {}).get("k3Id") == 555 for q in queued)
    finally:
        await c.close()


async def test_unpairing_a_k3_clears_it_on_the_parent():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        await _pair(c, ble_type="k3", petkit_id=555, mac="AABBCCDDEE01")
        reg.get(10).command_queue.clear()
        await c.delete("/api/ble/555")
        queued = [json.loads(x) if isinstance(x, str) else x
                  for x in reg.get(10).command_queue]
        assert any(q.get("params", {}).get("k3Id") == 0 for q in queued)
    finally:
        await c.close()


# --- persistence ------------------------------------------------------------

def test_a_pairing_survives_a_restart():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ble_devices.json"
        reg = BLERegistry(persist_path=path)
        reg.register(ble_type="w5", petkit_id=700, mac="AABBCCDDEEFF",
                     secret="s3cret", link_with=10)
        reg.save()

        fresh = BLERegistry(persist_path=path)
        dev = fresh.get(700)
        assert dev is not None and dev.secret == "s3cret" and dev.link_with == 10


def test_removal_survives_a_restart():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ble_devices.json"
        reg = BLERegistry(persist_path=path)
        reg.register(ble_type="w5", petkit_id=700, mac="AABBCCDDEEFF", link_with=10)
        reg.remove(700)
        assert BLERegistry(persist_path=path).get(700) is None


# --- the id is ours to choose -----------------------------------------------

async def test_an_omitted_id_is_allocated_rather_than_demanded():
    """The id is a handle for our side — it becomes the Home Assistant device
    id — and the firmware reports accessories back by MAC only, never by id.
    So there is nothing for a user to go and look up, and the form should not
    ask."""
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        body = await (await _pair(c, petkit_id=0)).json()
        allocated = body["accessories"][0]["petkit_id"]
        assert allocated >= 900001
        assert ble.get(allocated) is not None
    finally:
        await c.close()


async def test_allocated_ids_do_not_collide_with_each_other_or_a_device():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t5", serial_number="SN10")
    reg.get_or_create(petkit_id=900001, device_type="t5", serial_number="ODD")
    app, reg, ble = _panel(reg=reg)
    c = await _client(app)
    try:
        first = (await (await _pair(c, petkit_id=0)).json())["accessories"][0]["petkit_id"]
        await _pair(c, petkit_id=0, mac="AABBCCDDEE02")
        ids = sorted(a["petkit_id"] for a in
                     (await (await c.get("/api/ble")).json())["accessories"])
        assert len(set(ids)) == 2
        # 900001 is taken by a (contrived) real device, so it was skipped.
        assert 900001 not in ids and first >= 900002
    finally:
        await c.close()


# --- which models have no network at all ------------------------------------

def test_the_fountains_without_wifi_are_marked_as_such():
    """Only the W7H has a radio that can reach us.

    W4, W5 and CTW2 are one BLE accessory family — `phldgmn/ha-petkit-ble`
    serves all three from one GATT profile and one parser, and it is a
    cloud-less integration. The CT-W3 manual is explicit that remote access
    needs a PetKit feeder or litter box within ~8 m acting as the WiFi master.
    They were listed as network devices only because PetKit's cloud API models
    them that way, and the account-side view is the same either way.
    """
    from petkit_local.devices.base import Device

    for codename in ("w4", "w5", "ctw2", "ctw3", "k2", "k3"):
        assert Device(device_type=codename, petkit_id=1).is_ble_only, codename
    for codename in ("w7h", "t5", "d4sh", "t3"):
        assert not Device(device_type=codename, petkit_id=1).is_ble_only, codename


def test_a_ble_only_model_registering_over_the_network_says_so(caplog):
    """It cannot happen, and if it does the table above is wrong about that
    model — so the log has to name it rather than let a wrong entity set be the
    first symptom. Registered anyway: a device is never told no."""
    import logging

    reg = DeviceRegistry()
    with caplog.at_level(logging.WARNING):
        device = reg.get_or_create(petkit_id=42, device_type="ctw2")
    assert device.device_type == "ctw2"          # never refused
    assert "BLE-only" in caplog.text
    assert "ctw2" in caplog.text


def test_a_normal_model_registers_quietly(caplog):
    import logging

    reg = DeviceRegistry()
    with caplog.at_level(logging.WARNING):
        reg.get_or_create(petkit_id=43, device_type="t5")
    assert "BLE-only" not in caplog.text


def test_the_w5_frame_decoder_covers_its_whole_family():
    """One protocol, one entity set. The `w5` string was hardcoded in three
    places, so a paired W4 or CTW2 would have decoded to nothing."""
    from petkit_local.devices.ble import W5_PROTOCOL, parser_for
    from petkit_local.ha.entities.ble import get_ble_entities

    assert W5_PROTOCOL == {"w4", "w5", "ctw2"}
    for codename in W5_PROTOCOL:
        assert get_ble_entities(codename), codename
        assert parser_for(codename).__name__ == "parse_w5_ble_response", codename


def test_the_ctw3_is_not_read_with_the_w5_offsets():
    """Different block length, different layout, big-endian integers. Reading
    one with the other's offsets does not fail — it produces confident
    nonsense, which is worse."""
    from petkit_local.devices.ble import W5_PROTOCOL, parser_for
    from petkit_local.ha.entities.ble import get_ble_entities

    assert "ctw3" not in W5_PROTOCOL
    assert parser_for("ctw3").__name__ == "parse_ctw3_ble_response"
    assert get_ble_entities("ctw3")


def test_the_captured_scan_types_are_the_captured_ones():
    """`dev_ble_device` hands the parent a `type` int to scan for. 14 was read
    off a real W5 pairing and 24 off a real CTW3 one (issue #4). The remaining
    two reuse the number of their own product line, which is an assumption and
    is marked as one."""
    from petkit_local.devices.ble import BLE_TYPE_CONFIRMED, BLE_TYPE_MAP, BLE_TYPES

    assert set(BLE_TYPES) == {"w5", "k3", "w4", "ctw2", "ctw3"}
    assert BLE_TYPE_MAP["w5"] == 14
    assert BLE_TYPE_MAP["ctw3"] == 24
    assert BLE_TYPE_CONFIRMED == {"w5", "ctw3"}
    # The guesses follow the product line, not the other line: a CTW2 sits with
    # the CTW3 rather than with the W5 it shares a BLE protocol with.
    assert BLE_TYPE_MAP["ctw2"] == BLE_TYPE_MAP["ctw3"]
    assert BLE_TYPE_MAP["w4"] == BLE_TYPE_MAP["w5"]


def test_a_guessed_scan_type_says_it_is_guessed():
    """A wrong `type` fails silently at both ends, so the panel has to be able
    to show which accessories are running on an invented number."""
    assert BLEDevice(ble_type="ctw2", petkit_id=1).scan_type_is_guessed
    assert BLEDevice(ble_type="w4", petkit_id=1).scan_type_is_guessed
    assert not BLEDevice(ble_type="w5", petkit_id=1).scan_type_is_guessed
    assert not BLEDevice(ble_type="ctw3", petkit_id=1).scan_type_is_guessed
    # K3 is never in the scan list at all; its 0 is a placeholder, not a guess.
    assert not BLEDevice(ble_type="k3", petkit_id=1).scan_type_is_guessed


def test_the_owner_of_the_hardware_can_correct_the_guess():
    """The one person who can find out which value works is the one holding the
    fountain. An override beats waiting for a capture that may never come."""
    default = BLEDevice(ble_type="ctw2", petkit_id=1, mac="AABBCCDDEEFF")
    assert default.to_ble_list_entry()["type"] == 24

    corrected = BLEDevice(ble_type="ctw2", petkit_id=1, mac="AABBCCDDEEFF",
                          scan_type=17)
    assert corrected.to_ble_list_entry()["type"] == 17
    assert not corrected.scan_type_is_guessed
    # And it survives a restart, or the correction is lost on every reload.
    assert BLEDevice.from_dict(corrected.to_dict()).scan_type == 17
    # And this is how 24 arrived: a CTW3 owner reported the value their own
    # parent was handed, and it came back into the table as evidence.


# --- CTW3 (EverSweet Max Cordless) ------------------------------------------
#
# The protocol map and this frame both come from issue #4, captured off a real
# CTW3 relayed by a D4SH. Everything below is checked against those bytes
# rather than against the prose, so a mis-typed offset fails here.

#: One `payload[].data` from a live `ble_response`, cmd 230.
CTW3_CMD230 = "AQEBAgAAAAAAABAgdzsBAAFGBAAUwBBvZABgCU8JAwMBLASwAQMAAAAA"


def _ctw3(data=CTW3_CMD230, cmd=230):
    from petkit_local.devices.ble import parse_ctw3_ble_response
    # `device.type` is deliberately the WRONG value here: the reporter had 14
    # in their relay list and the parent echoed it back. Matching is by MAC.
    return parse_ctw3_ble_response(
        {"device": {"type": 14, "mac": "a4c138aabbcc"}, "payload": [{"cmd": cmd, "data": data}]})


def _ctw3_schedules():
    """The 215 and 216 replies the owner's CTW3 gave through a T4 (#140)."""
    from petkit_local.devices.ble import parse_ctw3_ble_response
    return parse_ctw3_ble_response({"device": {"mac": "a4c138aabbcc"}, "payload": [
        {"cmd": 215, "data": base64.b64encode(LIGHT_SCHEDULE).decode()},
        {"cmd": 216, "data": base64.b64encode(DND_SCHEDULE).decode()},
    ]})


#: The schedule replies the owner's CTW3 gave through a T4 (#140, PR #142).
LIGHT_SCHEDULE = bytes.fromhex("000100000000000005a0ff")
DND_SCHEDULE = bytes.fromhex("00010000000005280168ff")


def _schedules_frame(mac):
    """A `ble_response` content answering both schedule reads."""
    return json.dumps({"device": {"mac": mac}, "payload": [
        {"cmd": 215, "data": base64.b64encode(LIGHT_SCHEDULE).decode()},
        {"cmd": 216, "data": base64.b64encode(DND_SCHEDULE).decode()},
    ]})


def test_a_real_ctw3_status_frame_decodes_field_for_field():
    st = _ctw3()["states"]
    assert st["powerStatus"] == 1
    assert st["suspendStatus"] == 1        # 1 is WORKING, not paused
    assert st["mode"] == 1                 # continuous
    assert st["electricStatus"] == 2       # not a boolean; 2 is the AC path
    assert st["runStatus"] == 1
    assert st["detectStatus"] == 0
    assert st["batteryPercent"] == 100
    assert _ctw3()["consumables"]["filterPercent"] == 59


def test_the_multi_byte_fields_are_big_endian():
    """Read the other way round these are astronomically wrong rather than
    slightly wrong, which is the one saving grace of getting it backwards."""
    st = _ctw3()["states"]
    assert st["waterPumpRunTime"] == 1056887
    assert st["todayPumpRunTime"] == 83460
    assert st["supplyVoltage"] == 5312     # mV, mains
    assert st["batteryVoltage"] == 4207    # mV, matches the cloud's 4223 sample


def test_the_config_tail_of_a_long_frame_is_decoded():
    """cmd 230 carries 12 more bytes than cmd 210, in the same layout a cmd-221
    write uses — which is what makes changing one setting possible without
    inventing the others."""
    st = _ctw3()["states"]
    assert st["energyInterval"] == 300     # 0x012C, five minutes
    assert st["sleepTime"] == 1200         # 0x04B0, twenty minutes
    assert st["lightSwitch"] == 1
    assert st["brightness"] == 3           # high
    assert st["noDisturbingSwitch"] == 0


def test_a_short_frame_is_dropped_rather_than_half_read():
    """A block with a known length that arrives short is a broken frame, and
    emitting the fields that happen to fit turns it into a confident reading.
    Both families now refuse; the W5 one used to be the permissive example."""
    import base64

    short = base64.b64encode(bytes(range(10))).decode()
    assert _ctw3(data=short) == {}


def test_the_older_ctw3_firmware_that_stops_at_26_bytes_is_still_read():
    """Every field the decoder names fits in 26. This demanded 30 and dropped
    the shorter block whole, which is the length aavdberg/ha-petkit accepts
    from real hardware."""
    import base64

    from petkit_local.devices.ble import CTW3_CONFIG_OFFSET

    full = base64.b64decode(CTW3_CMD230)
    short = base64.b64encode(full[:26]).decode()
    st = _ctw3(data=short)["states"]
    assert st["powerStatus"] == 1
    assert st["moduleStatus"] == 0
    # No config tail at that length, so none is claimed.
    assert "lightSwitch" not in st
    assert len(full) >= CTW3_CONFIG_OFFSET

    assert _ctw3(data=base64.b64encode(full[:25]).decode()) == {}


def test_a_transient_mode_of_zero_is_not_taken_as_the_mode():
    """A CTW3 reports 0 in the sleep half of its smart cycle. Stored, it turns
    the next touch of the power switch into cmd 220 with mode 0 — off, in no
    mode — because that frame is rebuilt from the last reading."""
    import base64

    full = bytearray(base64.b64decode(CTW3_CMD230))
    full[2] = 0
    st = _ctw3(data=base64.b64encode(bytes(full)).decode())["states"]
    assert "mode" not in st

    full[2] = 2
    assert _ctw3(data=base64.b64encode(bytes(full)).decode())["states"]["mode"] == 2


def _ctw3_in_mode(mode):
    import base64

    full = bytearray(base64.b64decode(CTW3_CMD230))
    full[2] = mode
    return _ctw3(data=base64.b64encode(bytes(full)).decode())["states"]


def test_mode_3_is_the_battery_mode_and_is_kept():
    """Issue #116. 3 was dropped with everything outside 1/2 as "the smart
    cycle's sleep half", so an unplugged fountain went on showing the mode it
    had on mains. PetKit's app reads 3 as the battery mode it cannot select
    (`CTW3HomeActivity.onClick`, 13.8.1), and no capture shows a smart cycle
    reporting it -- the one real frame we hold reads 1."""
    st = _ctw3_in_mode(3)
    assert st["mode"] == 3
    assert st["batteryMode"] == 1


def test_the_battery_flag_follows_every_real_mode():
    """It is set whenever `mode` is, so plugging the fountain back in clears
    it -- a flag only ever set to 1 would latch, the state being merged."""
    assert _ctw3_in_mode(1)["batteryMode"] == 0
    assert _ctw3_in_mode(2)["batteryMode"] == 0
    assert _ctw3()["states"]["batteryMode"] == 0      # the real frame, mode 1


def test_a_fountain_plugged_back_in_shows_its_real_mode_again():
    """Merged the way the relay merges a decoded frame (`ble_relay.py`)."""
    states: dict = {}
    states.update(_ctw3_in_mode(3))
    assert (states["mode"], states["batteryMode"]) == (3, 1)
    states.update(_ctw3_in_mode(0))       # a non-mode in between changes nothing
    assert (states["mode"], states["batteryMode"]) == (3, 1)
    states.update(_ctw3_in_mode(2))
    assert (states["mode"], states["batteryMode"]) == (2, 0)


def test_values_that_are_not_modes_are_still_dropped_with_their_flag():
    """0 (the suspected smart-cycle sleep, aavdberg/ha-petkit #57) and anything
    unknown keep the last real mode -- and say nothing about the battery,
    rather than declaring the fountain plugged in."""
    for value in (0, 4, 255):
        st = _ctw3_in_mode(value)
        assert "mode" not in st and "batteryMode" not in st, value


def test_the_w5_family_still_drops_a_3():
    """`FOUNTAIN_MODES` is the W5 family's, and has no battery mode in it."""
    from petkit_local.devices.ble import FOUNTAIN_MODES, _decode_w5_status

    assert FOUNTAIN_MODES == (1, 2)
    assert "mode" not in _decode_w5_status(bytes([1, 3, 0, 0, 0, 0, 0, 0, 0, 0, 90, 1]))["states"]


def test_the_ctw3_modes_are_graded_in_codes():
    """Protocol knowledge lives in `events/codes.py`, graded, and the select
    reads its keys from there."""
    from petkit_local.events.codes import CTW3_BATTERY_MODE, CTW3_MODES, GRADES, INFERRED
    from petkit_local.ha.entities.ble import get_ble_entities

    assert all(m.grade in GRADES and m.source for m in CTW3_MODES.values())
    assert CTW3_MODES[CTW3_BATTERY_MODE].key == "battery"
    assert CTW3_MODES[CTW3_BATTERY_MODE].grade == INFERRED
    assert not CTW3_MODES[CTW3_BATTERY_MODE].selectable
    assert [CTW3_MODES[v].label for v in (1, 2)] == ["Continuous", "Intermittent"]

    mode = next(e for e in get_ble_entities("ctw3") if e.key == "ctw3_mode")
    assert (mode.options, mode.option_values) == (["normal", "smart"], [1, 2])
    assert mode.readonly_options == {3: "battery"}


def test_a_non_status_cmd_is_ignored():
    """220/221 ACKs and 251/252 share the channel with the status frames."""
    import base64

    ack = base64.b64encode(bytes([1])).decode()
    assert _ctw3(data=ack, cmd=220) == {}


def test_the_ctw3_entities_read_what_the_decoder_writes():
    """The failure this prevents is silent: an entity whose `value_path` names
    a section the parser never fills reads unknown forever.

    A button is exempt and has to be: it names no path because it is an action,
    not a reading.
    """
    from petkit_local.ha.entities.ble import get_ble_entities

    fragment = _ctw3()
    for section, values in _ctw3_schedules().items():
        fragment.setdefault(section, {}).update(values)
    for entity in get_ble_entities("ctw3"):
        if entity.component == "button":
            assert not entity.value_path, entity.key
            continue
        section, _, field = entity.value_path.partition(".")
        assert section in fragment, entity.key
        assert field in fragment[section], entity.key


# --- getting the accessory to report at all ---------------------------------

class _FakeClient:
    """Records what the bridge publishes, in order."""

    def __init__(self):
        self.sent = []

    async def publish(self, topic, payload):
        self.sent.append((topic, payload))


#: The link wait the bridges built here use; see `BLE_LINK_WAIT_SECONDS`.
_TEST_LINK_WAIT = 0.05


def _bridge_with(parent_type, ble_type="ctw3", interval=0):
    reg = DeviceRegistry()
    parent = reg.get_or_create(petkit_id=10, device_type=parent_type, serial_number="SN10")
    parent.mqtt_connected = True      # the relay exists only over MQTT
    ble = BLERegistry()
    ble.register(ble_type=ble_type, petkit_id=700, mac="AABBCCDDEEFF",
                 secret="s", interval=interval, link_with=10)
    bridge = MQTTBridge(reg, None, ble)
    bridge._client = _FakeClient()
    # No parent here ever reports the link up unless a test says so: a write
    # would otherwise sit out the full BLE_LINK_WAIT_SECONDS before sending.
    bridge._ble_relay.link_wait_seconds = _TEST_LINK_WAIT
    return bridge, reg, ble


async def test_an_accessory_paired_to_a_feeder_still_gets_polled():
    """The whole of issue #4's silence, in one assertion.

    An accessory reports only when we push `thing/service/connect` to its
    parent, and the only thing that used to push one was the handler for the
    parent's `property/post`. A feeder never sends that topic — so a fountain
    relayed by a D4SH was polled zero times, for ever, while looking perfectly
    paired in the panel.
    """
    bridge, reg, _ = _bridge_with("d4sh")
    await bridge._ble_relay._poll_ble_accessories(reg.get(10))

    sent = bridge._client.sent
    assert len(sent) == 1, "the parent was never asked to open a session"
    topic, payload = sent[0]
    assert topic.endswith("/thing/service/connect")
    assert json.loads(payload)["params"]["connect_action"] == 1


async def test_the_poll_carries_the_scan_type_the_accessory_was_paired_with():
    bridge, reg, _ = _bridge_with("d4sh")
    await bridge._ble_relay._poll_ble_accessories(reg.get(10))
    params = json.loads(bridge._client.sent[0][1])["params"]
    assert params["device"] == {"type": 24, "mac": "aabbccddeeff"}


async def test_a_k3_is_never_asked_to_open_a_relay_session():
    """It is not in the relay list, so a `connect` for it named `type: 0` —
    a scan for a device the parent has never been told about."""
    bridge, reg, _ = _bridge_with("t5", ble_type="k3")
    await bridge._ble_relay._poll_ble_accessories(reg.get(10))
    assert bridge._client.sent == []


async def _polls_after(bridge, reg, elapsed):
    """Whether a poll goes out `elapsed` seconds after the last one."""
    relay = bridge._ble_relay
    relay._sessions.clear()             # the last session is long over
    relay._ble_poll_ts[700] = time.time() - elapsed
    before = len(bridge._client.sent)
    await relay._poll_ble_accessories(reg.get(10))
    return len(bridge._client.sent) > before


async def test_a_fountain_the_server_reads_is_not_asked_for_through_its_parent():
    """It takes one connection at a time, and a relay session holds it two minutes."""
    bridge, reg, ble = _bridge_with("d4sh")
    fountain = ble.get(700)
    fountain.direct = True
    fountain.last_seen = time.time() - 1.5 * fountain.poll_every
    assert not await _polls_after(bridge, reg, 10 * fountain.poll_every)
    # The server's readings brought nothing for too long: the parent is asked again.
    fountain.last_seen = time.time() - 3 * fountain.poll_every
    assert await _polls_after(bridge, reg, 10 * fountain.poll_every)


async def test_the_bridge_says_while_a_parent_holds_an_accessory():
    bridge, reg, ble = _bridge_with("d4sh")
    fountain = ble.get(700)
    assert not bridge.relay_holds(fountain)
    assert await bridge.request_ble_reading(reg.get(10), fountain)
    assert bridge.relay_holds(fountain)
    await bridge._ble_relay._handle_relay_over(
        reg.get(10), {"content": json.dumps({"action": 0, "result": 0,
                                             "device": {"mac": "aabbccddeeff"}})})
    assert not bridge.relay_holds(fountain)


async def test_the_default_pace_is_ours_and_not_the_wire_interval():
    """Issue #213: PetKit's `interval: 240` was read as our own seconds, which
    made some 280 Bluetooth sessions a day on a parent the cloud leaves alone."""
    bridge, reg, ble = _bridge_with("d4sh", interval=240)
    assert not await _polls_after(bridge, reg, 1795)
    assert await _polls_after(bridge, reg, 1805)
    assert ble.get(700).to_ble_list_entry()["interval"] == 240


async def test_the_owners_pace_is_used_and_never_reaches_the_parent():
    bridge, reg, ble = _bridge_with("d4sh", interval=240)
    ble.register(petkit_id=700, poll_seconds=14400)
    assert not await _polls_after(bridge, reg, 14395)
    assert await _polls_after(bridge, reg, 14405)
    assert ble.get(700).to_ble_list_entry()["interval"] == 240


@pytest.mark.parametrize("stored, pace", [(240, 1800), (14400, 14400), (60, 60),
                                          (0, 1800), (None, 1800)])
def test_an_older_file_keeps_a_pace_the_owner_typed(stored, pace):
    """`interval` did both jobs before `poll_seconds`: 240 was the default, and
    anything else a pace in seconds that also went out to the parent."""
    dev = BLEDevice.from_dict({"ble_type": "w5", "petkit_id": 700, "interval": stored})
    assert (dev.poll_every, dev.interval) == (pace, 240)
    again = BLEDevice.from_dict(dev.to_dict())
    assert (again.poll_every, again.interval) == (pace, 240)


async def test_the_session_is_closed_once_the_reading_is_in():
    """Left open, the parent holds its radio on the accessory until something
    else happens to end it."""
    bridge, reg, ble = _bridge_with("d4sh")
    await bridge._ble_relay._handle_ble_response(reg.get(10), {
        "content": json.dumps({"device": {"mac": "AABBCCDDEEFF"},
                               "payload": [{"cmd": 230, "data": CTW3_CMD230}]}),
    })
    assert ble.get(700).state["states"]["runStatus"] == 1
    assert json.loads(bridge._client.sent[-1][1])["params"]["connect_action"] == 0


# --- writing to a CTW3 ------------------------------------------------------
#
# The other direction of the same relay, and the first write path any accessory
# has had. Frame layout from issue #4; every byte below is asserted rather than
# described, because a frame the accessory does not understand is answered with
# silence and looks exactly like one that never arrived.

def _paired_ctw3(**state):
    dev = BLEDevice(ble_type="ctw3", petkit_id=700, mac="AABBCCDDEEFF", link_with=10)
    dev.state = {"states": state}
    return dev


def _decode_frame(encoded):
    import base64
    import urllib.parse
    return base64.b64decode(urllib.parse.unquote(encoded))


def test_an_outbound_frame_has_the_shape_the_accessory_answers_with():
    """The length is 16-bit LITTLE-endian, and this used to write one byte.

    Everything after it was therefore shifted by one: the accessory read our
    payload's first byte as the high half of the length, so a 12-byte config
    write announced 0x030C = 780 bytes and was still being waited for when the
    session closed. Silence at both ends, which is why no settings write to a
    CTW3 has ever been seen to take.
    """
    from petkit_local.devices.ble import build_ble_frame

    raw = _decode_frame(build_ble_frame(220, 7, bytes([1, 1, 2])))
    assert raw[:3] == bytes([0xFA, 0xFC, 0xFD])
    assert raw[3] == 220           # cmd, and the opcode: the same number
    assert raw[4] == 0x01          # type: request
    assert raw[5] == 7             # sequence
    assert raw[6:8] == bytes([3, 0])   # length, little-endian
    assert raw[8:11] == bytes([1, 1, 2])
    assert raw[-1] == 0xFB


def test_the_frame_builder_and_the_frame_reader_agree():
    """They never did. `_ble_unframe` has always read the payload from offset
    8 while the builder put it at 7, so this module encoded and decoded to two
    different specifications."""
    from petkit_local.devices.ble import _ble_unframe, build_ble_frame

    payload = bytes(range(20))
    cmd, data = _ble_unframe(_decode_frame(build_ble_frame(221, 3, payload)))
    assert cmd == 221
    assert data == payload


def test_a_command_we_have_no_frame_for_is_not_invented():
    from petkit_local.devices.ble import ble_command_frame

    assert ble_command_frame(999, 0, b"") is None
    assert ble_command_frame(221, 0, b"\x01") is not None


def test_setting_the_mode_restates_power_and_suspend():
    """cmd 220 carries all three. Sending it with only the field that changed
    would switch the fountain off as a side effect of changing its mode."""
    from petkit_local.devices.ble import CMD_SET_MODE, ble_command_for

    dev = _paired_ctw3(powerStatus=1, suspendStatus=1, mode=1)
    cmd, payload = ble_command_for(dev, "ctw3_mode", 2)
    assert cmd == CMD_SET_MODE
    assert payload == bytes([1, 1, 2])


def test_picking_a_mode_means_running_in_it():
    """Reading power back out of the last status sends `power=0` whenever the
    fountain was caught in the sleep half of its smart cycle, which leaves the
    pump off and makes the mode select look like it did nothing."""
    from petkit_local.devices.ble import ble_command_for

    asleep = _paired_ctw3(powerStatus=0, suspendStatus=0, mode=2)
    assert ble_command_for(asleep, "ctw3_mode", 1)[1] == bytes([1, 1, 1])
    assert ble_command_for(asleep, "ctw3_mode", 2)[1] == bytes([1, 1, 2])


def test_switching_a_ctw3_off_leaves_nothing_suspended():
    from petkit_local.devices.ble import ble_command_for

    dev = _paired_ctw3(powerStatus=1, suspendStatus=1, mode=1)
    assert ble_command_for(dev, "ctw3_power", 0)[1] == bytes([0, 0, 1])


def test_setting_the_brightness_restates_the_whole_config_block():
    """Twelve bytes, in the order PetKit's own app writes them
    (`CTW3DataConvertor.changeSmartMode`, app 13.8.1), which is the same order
    the status tail is read in — so the two really are one layout, as the real
    cmd-230 frame from issue #4 already implied.

    1.6.0 sent ten bytes with 6-8 reordered, following aavdberg/ha-petkit's
    capture. The app is the other end of that conversation and needs no
    interpreting; this is the assertion that would have caught it.
    """
    from petkit_local.devices.ble import CMD_SET_CONFIG, ble_command_for

    dev = _paired_ctw3(smartWorkingTime=3, smartSleepTime=3, energyInterval=300,
                       sleepTime=1200, lightSwitch=1, brightness=3,
                       noDisturbingSwitch=0, childLock=0,
                       smartInductiveSwitch=1, batteryInductiveSwitch=0)
    cmd, payload = ble_command_for(dev, "ctw3_brightness", 1)
    assert cmd == CMD_SET_CONFIG
    assert len(payload) == 12
    assert payload[0:2] == bytes([3, 3])                # smart cycle, restated
    assert payload[2:4] == (300).to_bytes(2, "big")     # 012C, unchanged
    assert payload[4:6] == (1200).to_bytes(2, "big")    # 04B0, unchanged
    assert payload[6] == 1                              # light still on
    assert payload[7] == 1                              # the one field asked for
    assert payload[8] == 0                              # do not disturb, off
    assert payload[9] == 0                              # child lock
    assert payload[10] == 1                             # smart inductive
    assert payload[11] == 0                             # battery inductive


def test_a_config_write_is_refused_before_the_first_full_status():
    """The block goes whole. Filling the unknown half with zeros would turn the
    light off and reset both intervals as a side effect of one change.

    The mode select is the exception and has to be: it states all three of
    cmd 220's fields itself, so it needs nothing read back.
    """
    from petkit_local.devices.ble import Refused, ble_command_for

    with pytest.raises(Refused):
        ble_command_for(_paired_ctw3(), "ctw3_brightness", 2)
    with pytest.raises(Refused):
        ble_command_for(_paired_ctw3(powerStatus=1), "ctw3_power", 0)
    assert ble_command_for(_paired_ctw3(), "ctw3_mode", 2)[1] == bytes([1, 1, 2])


def test_a_key_that_is_not_writable_is_refused_not_guessed():
    from petkit_local.devices.ble import Refused, ble_command_for

    with pytest.raises(Refused):
        ble_command_for(_paired_ctw3(), "ctw3_battery", 50)


def test_a_ctw3_key_is_refused_on_a_w5_and_the_other_way_round():
    """One dispatcher serves both families now, and a key that belongs to the
    other one has to be refused rather than half-recognised."""
    from petkit_local.devices.ble import Refused, ble_command_for

    w5 = BLEDevice(ble_type="w5", petkit_id=701, mac="AABBCCDDEEFF")
    w5.state = {"states": {"powerStatus": 1, "mode": 1}}
    with pytest.raises(Refused):
        ble_command_for(w5, "ctw3_power", 1)
    with pytest.raises(Refused):
        ble_command_for(_paired_ctw3(powerStatus=1), "w5_power", 1)


# --- a CTW3 on battery (issue #116) ------------------------------------------

def test_a_mode_write_on_battery_is_refused_with_a_reason():
    """PetKit's app skips both mode buttons while the fountain reports 3; so
    does this, and says why instead of sending a frame it would ignore."""
    from petkit_local.devices.ble import OnBattery, Refused, ble_command_for

    dev = _paired_ctw3(powerStatus=1, suspendStatus=1, mode=3, batteryMode=1)
    for value in (1, 2):
        with pytest.raises(OnBattery) as err:
            ble_command_for(dev, "ctw3_mode", value)
        assert isinstance(err.value, Refused)
        assert err.value.code == "on_battery"
        assert "battery" in str(err.value)
    assert dev.state["states"]["mode"] == 3


def test_battery_is_never_written_as_a_mode():
    from petkit_local.devices.ble import OnBattery, Refused, ble_command_for

    for state in ({"mode": 1}, {"mode": 3}):
        with pytest.raises(Refused) as err:
            ble_command_for(_paired_ctw3(powerStatus=1, suspendStatus=1, **state),
                            "ctw3_mode", 3)
        assert not isinstance(err.value, OnBattery)


def test_pause_and_power_still_work_on_battery_and_keep_mode_3():
    """PetKit's Pause is `[power, !suspendStatus, mode]` with the mode the
    fountain reports (`changePauseState`), 3 included."""
    from petkit_local.devices.ble import CMD_SET_MODE, ble_command_for

    dev = _paired_ctw3(powerStatus=1, suspendStatus=1, mode=3)
    assert ble_command_for(dev, "ctw3_working", 0) == (CMD_SET_MODE, bytes([1, 0, 3]))
    paused = _paired_ctw3(powerStatus=1, suspendStatus=0, mode=3)
    assert ble_command_for(paused, "ctw3_working", 1) == (CMD_SET_MODE, bytes([1, 1, 3]))
    assert ble_command_for(dev, "ctw3_power", 0) == (CMD_SET_MODE, bytes([0, 0, 3]))


def test_off_battery_the_modes_are_written_as_before():
    from petkit_local.devices.ble import ble_command_for

    dev = _paired_ctw3(powerStatus=1, suspendStatus=0, mode=2, batteryMode=0)
    assert ble_command_for(dev, "ctw3_mode", 1)[1] == bytes([1, 1, 1])


def test_the_battery_times_are_petkits_ranges_and_refused_outside_them():
    """`CTW3BatteryModeWindow(ctx, 15, 300, 60, 10800, ...)` in PetKit's app,
    seconds, stepped by the minimum. A write outside them is refused before a
    frame is built: past 65535 it could not even be packed."""
    from petkit_local.devices.ble import CMD_SET_CONFIG, Refused
    from petkit_local.ha.command_router import build_ble_command
    from petkit_local.ha.entities.ble import get_ble_entities

    ents = {e.key: e for e in get_ble_entities("ctw3")}
    work, sleep = ents["ctw3_energy_interval"], ents["ctw3_sleep_time"]
    assert (work.min_value, work.max_value, work.step, work.unit) == (15, 300, 15, "s")
    assert (sleep.min_value, sleep.max_value, sleep.step, sleep.unit) == (60, 10800, 60, "s")

    dev = _paired_ctw3(smartWorkingTime=3, smartSleepTime=3, energyInterval=300,
                       sleepTime=1200, lightSwitch=1, brightness=3,
                       noDisturbingSwitch=0, mode=3)
    cmd, payload = build_ble_command(dev, work, 120)
    assert cmd == CMD_SET_CONFIG and payload[2:4] == (120).to_bytes(2, "big")
    cmd, payload = build_ble_command(dev, sleep, 10800)
    assert payload[4:6] == (10800).to_bytes(2, "big")
    for entity, bad in ((work, 14), (work, 301), (work, 70000), (sleep, 59),
                        (sleep, 10801), (sleep, -1)):
        with pytest.raises(Refused, match="between"):
            build_ble_command(dev, entity, bad)


def test_the_filter_reset_needs_no_reading_at_all():
    """It carries no payload built from state, so it is the one write that
    works on an accessory that has never reported."""
    from petkit_local.devices.ble import CMD_RESET_FILTER, ble_command_for

    assert ble_command_for(_paired_ctw3(), "ctw3_reset_filter", 0)[0] == CMD_RESET_FILTER


def test_every_writable_entity_has_a_frame_behind_it():
    """A switch HA can toggle but nothing can send is worse than no switch."""
    from petkit_local.devices.ble import CTW3_WRITABLE, W5_WRITABLE
    from petkit_local.ha.entities.ble import get_ble_entities

    assert {e.key for e in get_ble_entities("ctw3") if e.is_settable} == CTW3_WRITABLE
    assert {e.key for e in get_ble_entities("w5") if e.is_settable} == W5_WRITABLE


# --- the W5 family's own settings and writes --------------------------------
#
# Layout from mr-ransel's protocol notes, matching aavdberg/ha-petkit's parser
# and builder field for field. Nobody here owns a W4, W5 or CTW2, so every byte
# below is asserted against those two sources rather than against a capture —
# which is exactly why it is asserted rather than described.

def _paired_w5(**state):
    dev = BLEDevice(ble_type="w5", petkit_id=701, mac="AABBCCDDEEFF", link_with=10)
    dev.state = {"states": state}
    return dev


#: One settings block: smart 5/10, ring on at brightness 7 from 08:00 to 22:00,
#: quiet from 23:00 to 07:00, child lock on.
W5_CONFIG = bytes([5, 10, 1, 7, 0x01, 0xE0, 0x05, 0x28, 1,
                   0x05, 0x64, 0x01, 0xA4, 1])


def test_a_w5_settings_frame_decodes_field_for_field():
    """cmd 211 was ignored entirely, so everything a settings write has to
    restate — both schedules included — had nowhere to come from."""
    import base64

    from petkit_local.devices.ble import parse_w5_ble_response

    st = parse_w5_ble_response({
        "device": {"mac": "aabbccddeeff"},
        "payload": [{"cmd": 211, "data": base64.b64encode(W5_CONFIG).decode()}],
    })["states"]
    assert st["smartWorkingTime"] == 5
    assert st["smartSleepTime"] == 10
    assert st["lampRingSwitch"] == 1
    assert st["lampRingBrightness"] == 7
    assert st["lampRingLightUpTime"] == 480      # 08:00
    assert st["lampRingGoOutTime"] == 1320       # 22:00
    assert st["noDisturbingSwitch"] == 1
    assert st["noDisturbingStartTime"] == 1380   # 23:00
    assert st["noDisturbingEndTime"] == 420      # 07:00
    assert st["isLock"] == 1


def test_a_w5_settings_write_restates_the_schedules_it_did_not_change():
    """The block goes whole and carries both schedules as minutes from
    midnight. Rebuilding it from anything but the last reading would erase
    them, and nothing else in the relayed traffic carries them."""
    from petkit_local.devices.ble import (
        CMD_SET_CONFIG, _decode_w5_config, ble_command_for,
    )

    dev = _paired_w5(**_decode_w5_config(W5_CONFIG))
    cmd, payload = ble_command_for(dev, "w5_brightness", 3)
    assert cmd == CMD_SET_CONFIG
    assert len(payload) == 14
    assert payload[3] == 3                       # the one field asked for
    assert payload == W5_CONFIG[:3] + bytes([3]) + W5_CONFIG[4:]


def test_a_w5_settings_write_is_refused_until_a_settings_frame_arrives():
    """A status frame carries the smart-cycle times but neither schedule, so
    reporting is not the same as being writable here."""
    from petkit_local.devices.ble import Refused, ble_command_for

    with pytest.raises(Refused):
        ble_command_for(_paired_w5(smartWorkingTime=5, smartSleepTime=10), "w5_light", 1)


def test_a_w5_mode_write_is_power_then_mode():
    """cmd 220 on a W5 is `[power, mode]` (alex-so-3/petkit-local#60, #161):
    `[1, 1]` normal, `[1, 2]` smart. The old `[mode, 0]` was acked and ignored."""
    from petkit_local.devices.ble import CMD_SET_MODE, ble_command_for, w5_mode_payload

    assert w5_mode_payload(1, 1) == bytes([1, 1])
    assert w5_mode_payload(1, 2) == bytes([1, 2])
    assert w5_mode_payload(0, 2) == bytes([0, 2])

    smart = _paired_w5(mode=2)
    assert ble_command_for(smart, "w5_power", 1) == (CMD_SET_MODE, bytes([1, 2]))
    # Off restates the mode, so the frame keeps its shape.
    assert ble_command_for(smart, "w5_power", 0) == (CMD_SET_MODE, bytes([0, 2]))
    assert ble_command_for(smart, "w5_mode", 1) == (CMD_SET_MODE, bytes([1, 1]))
    # Picking a mode powers it on, even on a fountain reported off.
    off = _paired_w5(powerStatus=0, mode=1)
    assert ble_command_for(off, "w5_mode", 2) == (CMD_SET_MODE, bytes([1, 2]))
    # Never reported: normal, rather than a fountain that will not switch on.
    assert ble_command_for(_paired_w5(), "w5_power", 1) == (CMD_SET_MODE, bytes([1, 1]))


def test_the_w5_filter_reset_is_the_same_command_on_both_families():
    from petkit_local.devices.ble import CMD_RESET_FILTER, ble_command_for

    assert ble_command_for(_paired_w5(), "w5_reset_filter", 0)[0] == CMD_RESET_FILTER


async def test_a_command_reaches_the_parent_as_a_ble_service_call():
    bridge, reg, ble = _bridge_with("d4sh")
    dev = ble.get(700)
    dev.state = {"states": {"powerStatus": 1, "suspendStatus": 1, "mode": 1}}

    from petkit_local.devices.ble import ble_command_for
    cmd, payload = ble_command_for(dev, "ctw3_power", 0)
    assert await bridge.publish_ble_command(reg.get(10), dev, cmd, payload)

    topic, body = bridge._client.sent[-1]
    assert topic.endswith("/thing/service/ble")
    params = json.loads(body)["params"]
    assert params["device"] == {"type": 24, "mac": "aabbccddeeff"}
    assert params["payload"]["cmd"] == 220
    assert _decode_frame(params["payload"]["data"])[8:11] == bytes([0, 0, 1])


async def test_the_sequence_number_advances_per_accessory():
    bridge, reg, ble = _bridge_with("d4sh")
    dev = ble.get(700)
    for _ in range(3):
        await bridge.publish_ble_command(reg.get(10), dev, 220, bytes([0, 1, 1, 1]))
    # The first write opens the session the others go into, so filter to the
    # frames that actually carry a payload.
    seqs = [_decode_frame(json.loads(b)["params"]["payload"]["data"])[5]
            for t, b in bridge._client.sent if t.endswith("/thing/service/ble")]
    assert seqs == [0, 1, 2]


async def test_an_accessory_remembers_when_it_last_spoke():
    """`BLEDevice` had no timestamp of any kind, so there was no way to tell
    one that has never reported from one reporting every four minutes — which
    is the first question to ask when its scan type is a guess."""
    bridge, reg, ble = _bridge_with("d4sh")
    assert ble.get(700).last_seen == 0.0

    await bridge._ble_relay._handle_ble_response(reg.get(10), {
        "content": json.dumps({"device": {"mac": "AABBCCDDEEFF"},
                               "payload": [{"cmd": 230, "data": CTW3_CMD230}]}),
    })
    stamped = ble.get(700).last_seen
    assert stamped > 0
    # It has to survive a restart: an accessory reports only when polled, so a
    # freshly loaded registry would otherwise read "never" for minutes.
    assert BLEDevice.from_dict(ble.get(700).to_dict()).last_seen == stamped


def test_the_refused_a_write_raises_is_the_one_the_panel_catches():
    """Two classes of one name reaching the same `except` is a trap, and the
    panel imports one of them from `ha.commands` while the accessory raises
    the other."""
    from petkit_local.devices.base import Refused as Base
    from petkit_local.devices.ble import Refused as Ble
    from petkit_local.ha.commands import Refused as Ha

    assert Ble is Ha is Base


# --- coverage against the protocol map in issue #4 --------------------------

def test_the_mac_goes_out_in_the_shape_the_cloud_uses():
    """Uppercase is our canonical form for comparing one; every captured cloud
    frame carries lowercase. Nothing says the parent compares case-sensitively,
    but nothing says it does not, and a MAC it will not match is a pairing that
    fails with no symptom."""
    dev = BLEDevice(ble_type="ctw3", petkit_id=1, mac="A4C138AABBCC")
    assert dev.mac == "A4C138AABBCC"          # stored, for matching
    assert dev.wire_mac == "a4c138aabbcc"     # sent
    assert dev.to_ble_list_entry()["mac"] == "a4c138aabbcc"


async def test_relay_plumbing_stays_out_of_the_timeline():
    """`ble_relay_start` and `ble_relay_over` bracket every reading. With a
    poll timer that is two rows per accessory per interval, for ever, in a
    Timeline that is supposed to be about the animal.

    `codes.MQTT_TRANSPORT_TOPICS` names all six and asks the bridge to read it;
    the bridge had drifted to a hardcoded three."""
    from petkit_local.events import codes

    assert {"ble_relay_start", "ble_relay_over", "property_post"} <= codes.MQTT_TRANSPORT_TOPICS
    src = (Path(__file__).resolve().parents[1]
           / "petkit_local" / "mqtt" / "bridge.py").read_text()
    assert "event_type not in codes.MQTT_TRANSPORT_TOPICS" in src
    assert 'event_type not in ("property", "data_get", "ble_response")' not in src


async def test_a_write_acknowledgement_is_named_rather_than_dropped(caplog):
    """A write comes back as a bare `01` on its own cmd. Silently ignoring it
    left "the switch flipped back" as the only symptom of a frame the
    accessory did not accept."""
    import base64
    import logging

    bridge, reg, ble = _bridge_with("d4sh")
    ack = base64.b64encode(bytes([1])).decode()
    with caplog.at_level(logging.INFO):
        await bridge._ble_relay._handle_ble_response(reg.get(10), {
            "content": json.dumps({"device": {"mac": "AABBCCDDEEFF"},
                                   "payload": [{"cmd": 220, "data": ack}]}),
        })
    assert "cmd 220" in caplog.text


def test_a_powered_off_w5_does_not_forget_which_mode_it_was_in():
    """Byte 1 is 0 on a fountain that is switched off, and `powerStatus` at
    byte 0 already says so — so storing the 0 costs the last real mode and
    gains nothing. Two consequences, both reported on hardware against
    aavdberg/ha-petkit (#106): the mode select renders blank, and switching the
    fountain back on silently puts it in normal because the smart it was in
    reads as nothing.
    """
    from petkit_local.devices.ble import _decode_w5_status

    running = bytes([1, 2, 0, 0, 0, 0, 0, 0, 0, 0, 90, 1])
    assert _decode_w5_status(running)["states"]["mode"] == 2

    off = bytes([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 90, 0])
    assert "mode" not in _decode_w5_status(off)["states"]


def test_switching_a_w5_back_on_returns_it_to_smart():
    """The whole point of latching. The power frame names a mode too, so
    turning the fountain on has to name the mode it was last in, or a
    smart-mode fountain quietly becomes a normal-mode one every time somebody
    uses the switch."""
    from petkit_local.devices.ble import CMD_SET_MODE, ble_command_for

    smart = _paired_w5(mode=2)
    assert ble_command_for(smart, "w5_power", 1) == (CMD_SET_MODE, bytes([1, 2]))
    # Never reported one: normal, rather than a fountain that will not start.
    assert ble_command_for(_paired_w5(), "w5_power", 1) == (CMD_SET_MODE, bytes([1, 1]))


def test_a_powered_w5_reporting_mode_zero_is_mid_smart_cycle():
    """A live W5 reported mode byte 0 while powered, on the rest half of its
    smart cycle (alex-so-3/petkit-local#60). Switched off, a 0 still means
    nothing."""
    from petkit_local.devices.ble import _decode_w5_status

    resting = bytes([1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 90, 0])
    assert _decode_w5_status(resting)["states"]["mode"] == 2
    off = bytes([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 90, 0])
    assert "mode" not in _decode_w5_status(off)["states"]


# --- telling the parent its list changed -------------------------------------

async def test_pairing_tells_the_parent_to_refetch_its_relay_list():
    """`dev_ble_device` answers `nextTick: 3600`, and the parent honours it —
    so without this an accessory is paired, published to Home Assistant, and
    invisible to the device meant to scan for it, for an hour. Worse than
    invisible: `_poll_ble_accessories` pushes `connect` for a MAC the parent
    was never told about, which fails exactly the way a wrong scan type does.

    `update_action: 1` is the trigger; any other value is logged and ignored by
    the firmware. Confirmed on a T5, where the publish is followed straight
    away by `GET /6/t5/dev_ble_device` (reported by @strxno).
    """
    bridge, reg, ble = _bridge_with("d4sh")
    assert await bridge.publish_relay_update(reg.get(10))

    topic, body = bridge._client.sent[-1]
    assert topic.endswith("/thing/service/ble_relay_update")
    env = json.loads(body)
    assert env["method"] == "thing.service.ble_relay_update"
    assert env["params"] == {"update_action": 1}


async def test_a_refresh_that_could_not_be_sent_says_so():
    """It is a convenience, not a command — but a caller must not report a
    refresh that never left."""
    bridge, reg, ble = _bridge_with("d4sh")
    bridge._client = None
    assert await bridge.publish_relay_update(reg.get(10)) is False


async def test_the_parent_is_asked_to_hold_the_session_open():
    """`connect_action: 1` alone opens the radio and lets it go again before
    the accessory has said anything useful. A CTW3 answers a bare open with a
    short 251/252 and only then does its own run-info pass, so the status
    arrives after the window. `time` is how long to hold it — confirmed at 30
    on hardware by @strxno."""
    from petkit_local.mqtt.ble_relay import BLE_SESSION_HOLD_SECONDS

    bridge, reg, ble = _bridge_with("d4sh")
    await bridge._ble_relay._poll_ble_accessories(reg.get(10))
    params = json.loads(bridge._client.sent[-1][1])["params"]
    assert params["connect_action"] == 1
    assert params["time"] == BLE_SESSION_HOLD_SECONDS

    # Closing carries no hold — there is nothing to hold open.
    await bridge._ble_relay._ble_connect(reg.get(10), ble.get(700), action=0)
    closing = json.loads(bridge._client.sent[-1][1])["params"]
    assert closing["connect_action"] == 0
    assert "time" not in closing


async def test_a_frame_that_is_not_a_reading_does_not_end_the_session():
    """Write acks and the short 251/252 share the channel with status frames.
    Hanging up on those cut the radio before the accessory reached its
    run-info pass, which is most of why a CTW3 was so hard to read."""
    import base64

    bridge, reg, ble = _bridge_with("d4sh")
    ack = base64.b64encode(bytes([1])).decode()
    await bridge._ble_relay._handle_ble_response(reg.get(10), {
        "content": json.dumps({"device": {"mac": "AABBCCDDEEFF"},
                               "payload": [{"cmd": 252, "data": ack}]}),
    })
    # A 252 is a link-up, so it is answered with reads -- and with no
    # `connect` of either kind: neither a hang-up nor a re-open.
    topics = [t.rsplit("/", 1)[-1] for t, _ in bridge._client.sent]
    assert "connect" not in topics, "hung up before the accessory had spoken"

    # Readings still close it -- the radio is not left on for ever -- once
    # every read the link-up sent is answered: a 230 answers the status and
    # the settings, and the schedules come back on their own.
    await bridge._ble_relay._handle_ble_response(reg.get(10), {
        "content": json.dumps({"device": {"mac": "AABBCCDDEEFF"},
                               "payload": [{"cmd": 230, "data": CTW3_CMD230}]}),
    })
    assert "connect" not in [t.rsplit("/", 1)[-1] for t, _ in bridge._client.sent]
    await bridge._ble_relay._handle_ble_response(reg.get(10), {
        "content": _schedules_frame("AABBCCDDEEFF")})
    assert json.loads(bridge._client.sent[-1][1])["params"]["connect_action"] == 0


async def test_a_write_opens_the_session_it_needs():
    """Published on its own, a write is accepted by the parent, forwarded, and
    does nothing. @strxno saw the same 221 frame acknowledged with a session
    held open and ignored in silence without one — which from here is
    indistinguishable from a frame the accessory refused."""
    bridge, reg, ble = _bridge_with("d4sh")
    assert await bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b"")

    topics = [t.rsplit("/", 1)[-1] for t, _ in bridge._client.sent]
    assert topics == ["connect", "ble"], topics
    opened = json.loads(bridge._client.sent[0][1])["params"]
    assert opened["connect_action"] == 1 and "time" in opened


# --- reading a fountain once its link is up ----------------------------------
#
# A T4 (1.652) relaying a CTW3 brought the link up on 4 of 4 sessions, passed
# on one 252 and then nothing until it hung up. The D4SH observation everything
# relied on -- the CTW3 pushing its run-info unasked -- did not hold there. The
# frames below are that T4's own, from `fixtures/`.

T4_CAPTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "t4_ble_relay_and_data_get.json")
    .read_text(encoding="utf-8"))
RELAY = T4_CAPTURE["relay"]


#: What a CTW3 is asked on every link-up: status, settings, then its light and
#: do-not-disturb schedules.
CTW3_READS = [210, 211, 215, 216]


def _t4_with_ctw3():
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10").mqtt_connected = True
    ble = BLERegistry()
    # The capture's MAC, so the captured frames match it unchanged.
    ble.register(ble_type="ctw3", petkit_id=700, mac="A4C138AABBCC",
                 secret="s", interval=240, link_with=10)
    bridge = MQTTBridge(reg, None, ble)
    bridge._client = _FakeClient()
    # No parent here ever reports the link up unless a test says so: a write
    # would otherwise sit out the full BLE_LINK_WAIT_SECONDS before sending.
    bridge._ble_relay.link_wait_seconds = _TEST_LINK_WAIT
    return bridge, reg, ble


def _sent_ble(bridge):
    """`(cmd, decoded frame)` for every `thing/service/ble` publish, in order."""
    out = []
    for topic, body in bridge._client.sent:
        if topic.endswith("/thing/service/ble"):
            payload = json.loads(body)["params"]["payload"]
            out.append((payload["cmd"], _decode_frame(payload["data"])))
    return out


def _services(bridge):
    return [t.rsplit("/", 1)[-1] for t, _ in bridge._client.sent]


async def test_a_link_up_is_followed_by_a_state_read_and_a_settings_read():
    bridge, reg, _ = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])

    sent = _sent_ble(bridge)
    assert [cmd for cmd, _ in sent] == CTW3_READS
    # Exactly the bytes, header to trailer: an empty request, seq per accessory.
    assert sent[0][1] == bytes.fromhex("fafcfdd201000000fb")
    assert sent[1][1] == bytes.fromhex("fafcfdd301010000fb")
    # Then the two schedules, as PetKit's app asks them after 210 and 211.
    assert sent[2][1] == bytes.fromhex("fafcfdd701020000fb")
    assert sent[3][1] == bytes.fromhex("fafcfdd801030000fb")
    # Into the session the parent has just reported up -- a `connect` here would
    # ask it to bring the link up all over again.
    assert "connect" not in _services(bridge)


async def test_a_read_goes_out_as_the_writes_do():
    bridge, reg, _ = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    topic, body = bridge._client.sent[0]
    env = json.loads(body)
    assert topic.endswith("/thing/service/ble")
    assert env["method"] == "thing.service.ble"
    assert env["params"]["device"] == {"type": 24, "mac": "a4c138aabbcc"}
    # URL-encoded base64, the inverse of what `_ble_decode_data` undoes.
    assert env["params"]["payload"]["data"] == "%2Bvz90gEAAAD7"


async def test_the_252_behind_the_link_up_is_the_same_link_up():
    """Both carry one `event_id`; reading twice would double every poll."""
    bridge, reg, _ = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    await bridge._handle_event(reg.get(10), "ble_response", RELAY["response_252"])
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    assert [cmd for cmd, _ in _sent_ble(bridge)] == CTW3_READS


async def test_a_252_on_its_own_still_gets_the_reads():
    """Either half of the link-up may arrive alone."""
    bridge, reg, _ = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_response", RELAY["response_252"])
    assert [cmd for cmd, _ in _sent_ble(bridge)] == CTW3_READS


async def test_the_next_link_up_is_read_again(monkeypatch):
    from petkit_local.mqtt import ble_relay

    bridge, reg, _ = _t4_with_ctw3()
    clock = [1794949774.0]
    monkeypatch.setattr(ble_relay.time, "time", lambda: clock[0])
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])

    clock[0] += 240
    later = json.loads(json.dumps(RELAY["over_link_up"]))
    later["params"]["event_id"] = "100000001_1794950014"
    await bridge._handle_event(reg.get(10), "ble_relay_over", later)
    assert [cmd for cmd, _ in _sent_ble(bridge)] == CTW3_READS * 2


async def test_a_link_up_without_an_event_id_is_still_read_once(monkeypatch):
    from petkit_local.mqtt import ble_relay

    bridge, reg, _ = _t4_with_ctw3()
    monkeypatch.setattr(ble_relay.time, "time", lambda: 1794949774.0)
    bare = json.loads(json.dumps(RELAY["over_link_up"]))
    del bare["params"]["event_id"]
    await bridge._handle_event(reg.get(10), "ble_relay_over", bare)
    await bridge._handle_event(reg.get(10), "ble_relay_over", bare)
    assert [cmd for cmd, _ in _sent_ble(bridge)] == CTW3_READS


@pytest.mark.parametrize("frame", ["start", "over_failed", "over_closed"])
async def test_nothing_is_read_when_the_link_is_not_up(frame):
    """`result 6` is a link that never came up; `action 0` is one going down;
    `ble_relay_start` is the parent only starting to try."""
    bridge, reg, _ = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), f"ble_relay_{frame.split('_')[0]}",
                               RELAY[frame])
    assert bridge._client.sent == []


async def test_a_k3_or_a_stranger_is_never_read():
    """A K3 has no frame decoder to read a reply with; a MAC nobody paired is
    nobody's."""
    bridge, reg, ble = _t4_with_ctw3()
    ble.remove(700)
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    ble.register(ble_type="k3", petkit_id=555, mac="A4C138AABBCC", link_with=10)
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    assert bridge._client.sent == []


@pytest.mark.parametrize("content", [
    "not json", "[1, 2]", json.dumps({"action": "x", "result": None,
                                      "device": {"mac": 42}}), None,
])
async def test_a_garbled_relay_report_is_ignored_not_raised(content):
    bridge, reg, _ = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_over",
                               {"params": {"content": content}})
    assert bridge._client.sent == []


async def test_the_session_stays_open_until_every_read_is_answered():
    """The status, the settings and the schedules come back as separate
    replies. Hanging up on the first -- as every decoded frame used to -- loses
    the others."""
    import base64

    bridge, reg, ble = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])

    status = base64.b64decode(CTW3_CMD230)[:30]
    await bridge._handle_event(reg.get(10), "ble_response", {"params": {
        "event_id": "100000001_1794949774",
        "content": json.dumps({"device": {"type": 24, "mac": "a4c138aabbcc"},
                               "payload": [{"cmd": 210,
                                            "data": base64.b64encode(status).decode()}]})}})
    assert ble.get(700).state["states"]["runStatus"] == 1
    assert "connect" not in _services(bridge), "hung up on the settings reply"

    settings = bytes.fromhex("030300780" + "4b001030000" + "0100")
    await bridge._handle_event(reg.get(10), "ble_response", {"params": {
        "event_id": "100000001_1794949774",
        "content": json.dumps({"device": {"type": 24, "mac": "a4c138aabbcc"},
                               "payload": [{"cmd": 211,
                                            "data": base64.b64encode(settings).decode()}]})}})
    assert ble.get(700).state["states"]["brightness"] == 3
    assert "connect" not in _services(bridge), "hung up on the schedule replies"

    await bridge._handle_event(reg.get(10), "ble_response", {"params": {
        "event_id": "100000001_1794949774", "content": _schedules_frame("a4c138aabbcc")}})
    assert ble.get(700).state["states"]["disturbSchedule"] == "22:00-06:00"
    assert json.loads(bridge._client.sent[-1][1])["params"]["connect_action"] == 0


async def test_a_pushed_230_answers_the_status_and_settings_reads_at_once():
    bridge, reg, ble = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    await bridge._handle_event(reg.get(10), "ble_response", {"params": {
        "content": json.dumps({"device": {"mac": "a4c138aabbcc"},
                               "payload": [{"cmd": 230, "data": CTW3_CMD230}]})}})
    await bridge._handle_event(reg.get(10), "ble_response", {"params": {
        "content": _schedules_frame("a4c138aabbcc")}})
    assert json.loads(bridge._client.sent[-1][1])["params"]["connect_action"] == 0


async def test_a_session_that_ends_forgets_its_unanswered_reads():
    """Otherwise the NEXT link's first reading would wait on a read that went
    unanswered on this one."""
    bridge, reg, ble = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_closed"])
    assert bridge._ble_relay._pending_reads == {}


async def test_no_broker_means_no_reads_and_no_error():
    bridge, reg, _ = _t4_with_ctw3()
    bridge._client = None
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    assert bridge._ble_relay._pending_reads[700] == set()


async def test_a_frame_that_decodes_to_nothing_is_still_heard():
    """The T4's CTW3 said nothing but a 252 on every link-up. That is not
    silence: the pairing works and the link comes up. `last_seen` cannot say so
    -- nothing decoded -- so a second clock does."""
    bridge, reg, ble = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_response", RELAY["response_252"])
    dev = ble.get(700)
    assert dev.last_heard > 0
    assert dev.last_seen == 0.0, "a 252 is not a reading"

    assert BLEDevice.from_dict(dev.to_dict()).last_heard == dev.last_heard
    # A record written before the field existed loads as "never heard".
    old = {k: v for k, v in dev.to_dict().items() if k != "last_heard"}
    assert BLEDevice.from_dict(old).last_heard == 0.0


async def test_a_frame_for_nobody_stamps_nobody():
    bridge, reg, ble = _t4_with_ctw3()
    stranger = json.loads(json.dumps(RELAY["response_252"]))
    stranger["params"]["content"] = stranger["params"]["content"].replace(
        "a4c138aabbcc", "a4c138000000")
    await bridge._handle_event(reg.get(10), "ble_response", stranger)
    assert ble.get(700).last_heard == 0.0


async def test_the_panel_shows_both_clocks():
    app, reg, ble = _panel()
    reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10")
    ble.register(ble_type="ctw3", petkit_id=700, mac="A4C138AABBCC", link_with=10)
    ble.get(700).last_heard = 1794949774.5
    c = await _client(app)
    try:
        row = (await (await c.get("/api/ble")).json())["accessories"][0]
        assert row["last_heard"] == 1794949774.5
        assert row["last_seen"] == 0.0
    finally:
        await c.close()


# --- a K3 reports through its parent, and only through it --------------------

async def test_a_k3_reading_moves_its_last_seen_on_either_transport():
    """Its parent's state report IS its reading: the panel said "never" for a
    spray whose battery and liquid had been arriving all along."""
    from petkit_local.mqtt.ble_relay import update_linked_k3

    reg = DeviceRegistry()
    parent = reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10")
    ble = BLERegistry()
    ble.register(ble_type="k3", petkit_id=555, mac="A4C138DDEEFF", link_with=10)
    bridge = MQTTBridge(reg, _FakePublisher(), ble)

    # MQTT: the T4's own property post, as captured (battery 90, liquid 50).
    await bridge._handle_event(parent, "property", {"params": {
        "k3Id": 555, "liquid": 50, "battery": 90, "device": {"k3LightSwitch": 0}}})
    first = ble.get(555).last_seen
    assert first > 0
    assert ble.get(555).last_heard == 0.0, "a K3 sends no frame of its own"

    # HTTP: the same keys at the top of a state report.
    ble.get(555).last_seen = 0.0
    assert update_linked_k3(parent, {"battery": 89}, ble) is not None
    assert ble.get(555).last_seen > 0

    # A report without them says nothing about the spray.
    ble.get(555).last_seen = 0.0
    assert update_linked_k3(parent, {"sandPercent": 40}, ble) is None
    assert ble.get(555).last_seen == 0.0


async def test_a_k3_is_never_asked_for_a_reading_even_on_request():
    """`request_ble_reading` bypassed the rule the periodic poll keeps, and
    "Read now" on a K3 pushed `connect` with `type: 0` (seen on a T4)."""
    bridge, reg, ble = _t4_with_ctw3()
    ble.register(ble_type="k3", petkit_id=555, mac="A4C138DDEEFF", link_with=10)
    assert await bridge.request_ble_reading(reg.get(10), ble.get(555)) is False
    assert bridge._client.sent == []

    # Nor is an accessory through a parent that does not relay it.
    reg.get_or_create(petkit_id=11, device_type="t4", serial_number="SN11")
    assert await bridge.request_ble_reading(reg.get(11), ble.get(700)) is False
    assert bridge._client.sent == []

    # Its own parent still asks for it.
    assert await bridge.request_ble_reading(reg.get(10), ble.get(700)) is True
    assert _services(bridge) == ["connect"]


async def test_read_now_on_a_k3_is_refused_with_the_reason():
    from petkit_local.web import appkeys as panel_keys

    app, reg, ble = _panel()
    parent = reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10")
    parent.mqtt_connected = True
    ble.register(ble_type="k3", petkit_id=555, mac="A4C138DDEEFF", link_with=10)

    class _Bridge:
        _client = object()
        asked = False

        async def request_ble_reading(self, parent, dev):
            _Bridge.asked = True
            return True

    app[panel_keys.BRIDGE] = _Bridge()
    c = await _client(app)
    try:
        r = await c.post("/api/ble/555/poll")
        assert r.status == 409
        assert "reports inside its parent" in (await r.json())["error"]
        assert _Bridge.asked is False
        row = (await (await c.get("/api/ble")).json())["accessories"][0]
        assert row["reports_via_parent"] is True
    finally:
        await c.close()


# --- an accessory under a parent that cannot be asked (issue #99) -------------

def _row_for(parent_type="t4", *, mqtt=False, online=True, linked=True, ble_type="ctw3"):
    from petkit_local.web.api.ble import _ble_view

    reg = DeviceRegistry()
    parent = reg.get_or_create(petkit_id=10, device_type=parent_type, serial_number="SN10")
    parent.mqtt_connected = mqtt
    parent.online = online
    ble = BLERegistry()
    dev = ble.register(ble_type=ble_type, petkit_id=700, mac="A4C138AABBCC",
                       link_with=10 if linked else 0)
    return _ble_view(dev, reg)


def test_the_row_says_whether_the_accessory_can_be_reached():
    on_mqtt = _row_for(mqtt=True)
    assert on_mqtt["reachable"] is True and on_mqtt["unreachable_reason"] == ""
    assert on_mqtt["parent_mqtt"] is True

    on_http = _row_for(mqtt=False)
    assert on_http["reachable"] is False and on_http["parent_mqtt"] is False
    assert on_http["unreachable_reason"] == (
        "Pura Max talks HTTP: an accessory can only be read or set while its "
        "parent is on MQTT")

    offline = _row_for(mqtt=False, online=False)
    assert offline["reachable"] is False
    assert offline["unreachable_reason"].startswith("Pura Max is offline:")

    unknown = _row_for(linked=False)
    assert unknown["reachable"] is False
    assert unknown["unreachable_reason"] == "No registered device relays this accessory"


def test_the_row_points_at_the_firmware_job_only_where_there_is_one():
    """`patchers/esp32_ota.py` is what puts a T4 on the local broker; a T5 gets
    there with its own patchers, and pointing it at the job would be wrong."""
    assert _row_for("t4")["parent_firmware_job"] is True
    assert _row_for("t5")["parent_firmware_job"] is False
    assert _row_for(linked=False)["parent_firmware_job"] is False


def test_a_k3_is_never_unreachable_on_its_parents_transport():
    """Nothing is sent to it; its readings come over HTTP as well as MQTT."""
    row = _row_for(mqtt=False, ble_type="k3")
    assert row["reachable"] is True and row["unreachable_reason"] == ""


async def test_read_now_and_a_write_refuse_in_the_rows_words():
    from petkit_local.web import appkeys as panel_keys

    app, reg, ble = _panel()
    parent = reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10")
    parent.online = True
    ble.register(ble_type="ctw3", petkit_id=700, mac="A4C138AABBCC", link_with=10)
    app[panel_keys.BRIDGE] = type("B", (), {"_client": object()})()
    c = await _client(app)
    try:
        reason = (await (await c.get("/api/ble")).json())["accessories"][0]["unreachable_reason"]
        r = await c.post("/api/ble/700/poll")
        assert r.status == 409 and (await r.json())["error"] == reason
        r = await c.post("/api/ble/700/command", json={"entity": "ctw3_power", "value": "OFF"})
        assert r.status == 409 and (await r.json())["error"] == reason
    finally:
        await c.close()


async def test_the_panel_shows_battery_and_refuses_a_mode_on_it():
    """Issue #116, the panel's half: the row carries the label the select shows
    for mode 3, and a mode write is refused with the reason, nothing sent."""
    from petkit_local.web import appkeys as panel_keys

    sent = []

    class _Bridge:
        _client = object()

        async def publish_ble_command(self, parent, dev, cmd, payload):
            sent.append((cmd, payload))
            return True

    app, reg, ble = _panel()
    parent = reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10")
    parent.online = parent.mqtt_connected = True
    dev = ble.register(ble_type="ctw3", petkit_id=700, mac="A4C138AABBCC", link_with=10)
    dev.state = {"states": {"powerStatus": 1, "suspendStatus": 1, "mode": 3,
                            "batteryMode": 1}}
    app[panel_keys.BRIDGE] = _Bridge()
    c = await _client(app)
    try:
        row = (await (await c.get("/api/ble")).json())["accessories"][0]
        ents = {e["key"]: e for e in row["entities"]}
        assert ents["ctw3_mode"]["value"] == 3
        assert ents["ctw3_mode"]["readonly_options"] == {"3": "battery"}
        assert ents["ctw3_battery_mode"]["value"] == 1
        r = await c.post("/api/ble/700/command", json={"entity": "ctw3_mode", "value": "smart"})
        assert r.status == 400 and "battery" in (await r.json())["error"]
        assert not sent
        r = await c.post("/api/ble/700/command", json={"entity": "ctw3_working", "value": "OFF"})
        assert r.status == 200, await r.text()
        assert sent == [(220, bytes([1, 0, 3]))]
    finally:
        await c.close()


def test_the_panel_select_shows_a_value_it_does_not_offer():
    """Without it the browser selects the first option, so a fountain on
    battery read `normal` in the panel."""
    js = (Path(__file__).resolve().parents[1] / "petkit_local" / "web" / "static"
          / "js" / "entities.js").read_text(encoding="utf-8")
    assert "readonly_options" in js and "selected disabled" in js


def test_the_panel_offers_no_button_that_would_fail():
    """The JS half of #99: the row's actions are decided before any button is
    drawn, the controls are switched off rather than left to fail, and the
    firmware job is linked only where the server says there is one."""
    js = (Path(__file__).resolve().parents[1] / "petkit_local" / "web" / "static"
          / "js" / "devices.js").read_text(encoding="utf-8")
    actions = js[js.index("function accActions("):]
    actions = actions[: actions.index("\n}\n")]
    press = actions.index("press-entity")
    assert actions.index("if (a.reports_via_parent)") < press
    assert actions.index("if (!a.reachable)") < press
    # Read now sits beside the accessory's name, under the same two conditions,
    # or for a fountain read over the server's own Bluetooth, parent or not.
    head = js[js.index("function accSummary("):]
    head = head[: head.index("\n}\n")]
    gate = head.index("(a.reachable || a.direct) && !a.reports_via_parent ?")
    assert gate < head.index("ble-read-now")
    assert "a.unreachable_reason" in actions
    assert "a.parent_firmware_job" in actions and 'data-tab="patchers"' in actions

    body = js[js.index("function accBody("):]
    body = body[: body.index("\n}\n")]
    assert "accActions(a, actions)" in body and "ble-read-now" not in body
    assert "a.reachable ? '' : 'disabled'" in body


def test_a_read_is_not_a_write_and_a_write_is_not_a_read():
    """Two sets, two builders: a read sent through the write path would open a
    session first, and a write sent as a read would go out with no payload."""
    from petkit_local.devices.ble import ble_command_frame, ble_read_frame

    assert ble_read_frame(210, 0) is not None
    assert ble_command_frame(210, 0, b"") is None
    assert ble_read_frame(220, 0) is None
    assert ble_read_frame(252, 0) is None


def test_a_ctw3_settings_reply_decodes_with_no_new_offsets():
    """A CTW3 answers cmd 211 over the relay, though it is silent to a direct
    GATT client on firmware 111 — which is why nothing here ever asked. The
    reply is the same 12-byte block as a 221 write and the tail of a long 230.

    These bytes are off a live fountain, and they are also what settles the
    byte order: writing "light off" moved byte 6 from 01 to 00 and left byte 7
    at 03, which is only consistent with 6 being the light switch.
    """
    import base64

    blob = bytes.fromhex("030300780" + "4b001030000" + "0100")
    st = _ctw3(data=base64.b64encode(blob).decode(), cmd=211)["states"]
    assert st["smartWorkingTime"] == 3
    assert st["energyInterval"] == 120
    assert st["sleepTime"] == 1200
    assert st["lightSwitch"] == 1
    assert st["brightness"] == 3
    assert st["noDisturbingSwitch"] == 0
    assert st["childLock"] == 0
    assert st["smartInductiveSwitch"] == 1
    assert st["batteryInductiveSwitch"] == 0


@pytest.mark.parametrize("typed", [
    "AA:BB:CC:DD:EE:01", "aa-bb-cc-dd-ee-01", "aabbccddee01", "AABBCCDDEE01",
])
def test_the_wire_mac_is_canonical_however_it_was_stored(typed):
    """The cloud sends `aabbccddee01` and so must we. Enforced where the value
    is stored rather than at each caller: two normalised before handing one
    over, and a third that forgot would put a malformed MAC on the wire while
    every lookup here kept working — `get_by_mac` normalises both sides, so the
    only thing that would ever notice is the device, silently."""
    reg = BLERegistry()
    reg.register(ble_type="w5", petkit_id=700, mac=typed, link_with=10)
    assert reg.get(700).to_ble_list_entry()["mac"] == "aabbccddee01"


def test_a_mac_that_cannot_be_parsed_is_kept_not_blanked():
    """It is already unmatchable; keeping it is what lets the panel show the
    owner what they actually typed."""
    reg = BLERegistry()
    reg.register(ble_type="w5", petkit_id=700, mac="nonsense", link_with=10)
    assert reg.get(700).mac == "nonsense"


def test_the_empty_ble_list_answer_stays_under_the_firmware_length_gate():
    """40 bytes, checked before any parsing, on three device families.

    `pk_schmg_parse_ble_dev_list` rejects a shorter body outright with
    `ble list len too short`. Our empty answer is below that, which is WHY it
    is safe: it never reaches the parser that owners reported crashing when
    1.8.1 sent `list: []`. Both serialisations are measured because they are
    not the same length — aiohttp spaces its JSON and the MQTT bridge does
    not — so a change could pass on one transport and cross the gate on the
    other.
    """
    import json as _json

    empty = {"result": {"nextTick": 3600}}
    http_len = len(_json.dumps(empty).encode())
    assert http_len < 40, f"HTTP empty answer is {http_len} B and now reaches the parser"

    # Over MQTT there is no short form to send: the captured `user/get`
    # envelope alone is past the gate. So nothing is sent at all.
    reg = DeviceRegistry()
    reg.get_or_create(petkit_id=10, device_type="t4", serial_number="SN10")
    bridge = MQTTBridge(reg, None, BLERegistry())
    assert bridge._user_get_payload(reg.get(10), "dev_ble_device") is None
    from petkit_local.devices.payloads import to_data_get_reply
    wrapped = to_data_get_reply(reg.get(10), "dev_ble_device", {"nextTick": 3600}, now=0)
    assert len(_json.dumps(wrapped, separators=(",", ":")).encode()) >= 40


# --- one relay session per parent ---------------------------------------------
#
# A T4 (ESP32, 1.652) re-signed up as after a reboot ten seconds after the poll
# pushed a second `connect` for its CTW3 while the first session had never been
# reported closed (#106). A suspicion from timing, not a proven cause -- but a
# second session on a parent that never ended the first is nothing this needs
# to send.

def _connects(bridge):
    return [json.loads(b)["params"]["connect_action"]
            for t, b in bridge._client.sent if t.endswith("/thing/service/connect")]


async def _poll_due(bridge, reg):
    """Poll as if every accessory's interval had run out."""
    bridge._ble_relay._ble_poll_ts.clear()
    await bridge._ble_relay._poll_ble_accessories(reg.get(10))


async def test_no_second_connect_while_the_parent_holds_a_session():
    bridge, reg, _ = _t4_with_ctw3()
    await _poll_due(bridge, reg)
    assert _connects(bridge) == [1]

    await _poll_due(bridge, reg)
    assert _connects(bridge) == [1], "a second session was opened over the first"
    # Held back, not throttled: the next tick tries again.
    assert 700 not in bridge._ble_relay._ble_poll_ts

    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_closed"])
    await _poll_due(bridge, reg)
    assert _connects(bridge) == [1, 1]


async def test_our_own_hang_up_does_not_end_the_parents_session():
    bridge, reg, ble = _t4_with_ctw3()
    await _poll_due(bridge, reg)
    await bridge._ble_relay._ble_connect(reg.get(10), ble.get(700), action=0)
    await _poll_due(bridge, reg)
    assert _connects(bridge) == [1, 0]


async def test_a_session_never_reported_closed_is_released_after_the_timeout():
    import time

    from petkit_local.mqtt.ble_relay import BLE_SESSION_HOLD_SECONDS, BLE_SESSION_TIMEOUT_SECONDS

    # Clearly past the 133 s a T4 held a session it was asked to hold for 30.
    assert BLE_SESSION_TIMEOUT_SECONDS > 133 > BLE_SESSION_HOLD_SECONDS
    bridge, reg, _ = _t4_with_ctw3()
    await _poll_due(bridge, reg)
    bridge._ble_relay._sessions[10] = (700, time.time() - BLE_SESSION_TIMEOUT_SECONDS - 1)
    await _poll_due(bridge, reg)
    assert _connects(bridge) == [1, 1]


async def test_a_parent_that_reconnected_holds_no_session():
    import time

    bridge, reg, _ = _t4_with_ctw3()
    await _poll_due(bridge, reg)
    reg.get(10).mqtt_connected_at = time.time() + 1
    await _poll_due(bridge, reg)
    assert _connects(bridge) == [1, 1]


async def test_one_session_per_parent_whichever_accessory_it_is_for():
    bridge, reg, ble = _t4_with_ctw3()
    ble.register(ble_type="ctw3", petkit_id=701, mac="A4C138112233",
                 secret="s", interval=240, link_with=10)
    await _poll_due(bridge, reg)
    assert _connects(bridge) == [1]


async def test_a_session_the_parent_opened_itself_holds_off_the_poll():
    """Proxy mode relays the real cloud's `connect` down; the parent reports
    the session it opened for it with `ble_relay_start`."""
    bridge, reg, _ = _t4_with_ctw3()
    await bridge._handle_event(reg.get(10), "ble_relay_start", RELAY["start"])
    await _poll_due(bridge, reg)
    assert _connects(bridge) == []


async def test_a_write_goes_into_the_session_already_open_for_its_accessory():
    bridge, reg, ble = _t4_with_ctw3()
    await _poll_due(bridge, reg)
    assert await bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b"")
    assert _services(bridge) == ["connect", "ble"]
    # A reading asked for now is the one already on its way.
    assert await bridge.request_ble_reading(reg.get(10), ble.get(700))
    assert _services(bridge) == ["connect", "ble"]


async def test_a_session_for_another_accessory_refuses_a_write_and_a_read():
    bridge, reg, ble = _t4_with_ctw3()
    ble.register(ble_type="ctw3", petkit_id=701, mac="A4C138112233",
                 secret="s", interval=240, link_with=10)
    assert await bridge.request_ble_reading(reg.get(10), ble.get(700))
    assert not await bridge.publish_ble_command(reg.get(10), ble.get(701), 222, b"")
    assert not await bridge.request_ble_reading(reg.get(10), ble.get(701))
    assert _services(bridge) == ["connect"]


async def test_nothing_is_sent_for_an_accessory_whose_parent_is_off_mqtt():
    """The parent is subscribed to nothing, so every publish would vanish."""
    bridge, reg, ble = _t4_with_ctw3()
    reg.get(10).mqtt_connected = False
    await _poll_due(bridge, reg)
    assert not await bridge.request_ble_reading(reg.get(10), ble.get(700))
    assert not await bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b"")
    assert bridge._client.sent == []
    assert 700 not in bridge._ble_relay._ble_poll_ts


# --- a write waits for the link (#161) --------------------------------------
#
# The parent acks `connect` when it starts connecting; only
# `ble_relay_over(action 1, result 0)` says the accessory is reached, and a
# frame sent before that is forwarded into nothing (alex-so-3/petkit-local#60).


def _relay_over(mac, *, action=1, result=0):
    content = {"action": action, "result": result, "device": {"mac": mac, "type": 24}}
    return {"method": "thing.event.ble_relay_over.post",
            "params": {"event_id": f"x_{mac}_{action}_{result}", "content": json.dumps(content)}}


def _writes(bridge, cmd=222):
    """The write frames sent so far -- not the link-up reads around them."""
    return [c for c, _ in _sent_ble(bridge) if c == cmd]


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_a_write_waits_for_the_link_before_its_frame():
    bridge, reg, ble = _t4_with_ctw3()
    bridge._ble_relay.link_wait_seconds = 5.0
    started = time.monotonic()
    write = asyncio.create_task(
        bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b""))
    await _settle()
    assert _services(bridge) == ["connect"], "the frame overtook the link"

    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    assert await write
    assert _writes(bridge) == [222]
    assert time.monotonic() - started < 2.0, "released by the timeout, not the link"


async def test_a_write_the_link_never_confirms_is_sent_after_a_bounded_wait(caplog):
    """Not dropped: a parent that reports no link-up is not proven unable to
    deliver, and writes that worked without the wait must keep working."""
    bridge, reg, ble = _t4_with_ctw3()
    bridge._ble_relay.link_wait_seconds = 0.1
    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        assert await bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b"")
    elapsed = time.monotonic() - started
    assert 0.09 <= elapsed < 2.0
    assert _services(bridge) == ["connect", "ble"]
    assert "not confirmed" in caplog.text


def test_the_default_link_wait_is_bounded():
    from petkit_local.mqtt.ble_relay import BLE_LINK_WAIT_SECONDS, BLE_SESSION_HOLD_SECONDS

    assert 0 < BLE_LINK_WAIT_SECONDS < BLE_SESSION_HOLD_SECONDS


async def test_a_failed_link_releases_the_write_at_once(caplog):
    bridge, reg, ble = _t4_with_ctw3()
    bridge._ble_relay.link_wait_seconds = 5.0
    write = asyncio.create_task(
        bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b""))
    await _settle()
    with caplog.at_level(logging.WARNING):
        await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_failed"])
        assert await asyncio.wait_for(write, 1.0)
    assert _writes(bridge) == [222]
    assert "failed" in caplog.text


async def test_the_accessorys_own_link_notice_counts_as_the_link():
    """relay_over and the 252 sharing its event_id may each arrive alone."""
    bridge, reg, ble = _t4_with_ctw3()
    bridge._ble_relay.link_wait_seconds = 5.0
    write = asyncio.create_task(
        bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b""))
    await _settle()
    await bridge._ble_relay._handle_ble_response(reg.get(10), RELAY["response_252"]["params"])
    assert await asyncio.wait_for(write, 1.0)
    assert _writes(bridge) == [222]


async def test_a_link_already_up_is_written_into_at_once():
    bridge, reg, ble = _t4_with_ctw3()
    bridge._ble_relay.link_wait_seconds = 5.0
    await _poll_due(bridge, reg)
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    assert await asyncio.wait_for(
        bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b""), 1.0)
    assert _connects(bridge) == [1]
    assert _writes(bridge) == [222]


async def test_a_write_waits_per_accessory():
    """One accessory's link-up says nothing about another's."""
    bridge, reg, ble = _t4_with_ctw3()
    reg.get_or_create(petkit_id=11, device_type="t4", serial_number="SN11").mqtt_connected = True
    ble.register(ble_type="ctw3", petkit_id=701, mac="A4C138112233",
                 secret="s", interval=240, link_with=11)
    bridge._ble_relay.link_wait_seconds = 5.0
    first = asyncio.create_task(
        bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b""))
    second = asyncio.create_task(
        bridge.publish_ble_command(reg.get(11), ble.get(701), 222, b""))
    await _settle()

    await bridge._handle_event(reg.get(11), "ble_relay_over", _relay_over("a4c138112233"))
    assert await asyncio.wait_for(second, 1.0)
    await _settle()
    assert not first.done(), "another accessory's link released this write"
    macs = [json.loads(b)["params"]["device"]["mac"] for t, b in bridge._client.sent
            if t.endswith("/thing/service/ble")
            and json.loads(b)["params"]["payload"]["cmd"] == 222]
    assert macs == ["a4c138112233"]

    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    assert await asyncio.wait_for(first, 1.0)
    assert _writes(bridge) == [222, 222]


async def test_a_write_after_our_hang_up_waits_for_a_fresh_link():
    """Our `action 0` does not end the parent's session, so a write then
    neither trusts the old link nor opens a second session: it waits for the
    parent's `action 0`, re-opens, and waits for the new link."""
    bridge, reg, ble = _t4_with_ctw3()
    bridge._ble_relay.link_wait_seconds = 5.0
    await _poll_due(bridge, reg)
    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_link_up"])
    await bridge._ble_relay._ble_connect(reg.get(10), ble.get(700), action=0)
    assert _connects(bridge) == [1, 0]

    write = asyncio.create_task(
        bridge.publish_ble_command(reg.get(10), ble.get(700), 222, b""))
    await _settle()
    assert _writes(bridge) == [], "written into a session we hung up on"

    await bridge._handle_event(reg.get(10), "ble_relay_over", RELAY["over_closed"])
    await _settle()
    assert _connects(bridge) == [1, 0, 1]
    assert _writes(bridge) == []

    await bridge._handle_event(reg.get(10), "ble_relay_over", _relay_over("a4c138aabbcc"))
    assert await asyncio.wait_for(write, 1.0)
    assert _writes(bridge) == [222]
