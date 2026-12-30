"""A CTW3 read over the server's own Bluetooth (`ble_direct.py`).

The fountain here is scripted at the frame level, with what a real one was
seen to do: it answers nothing before the 86, sends its history one 512-byte
chunk at a time, and forgets it only when its 69 is answered. What is held:

* the drinks, status and firmware of a session are stored, the drinks once;
* a history that fits in one chunk stays on the fountain; a longer one is
  taken whole, stored, and only then retired;
* a lost packet is asked for again, a split or joined notification is read;
* each failure is said, coded, and retried sooner than the interval;
* the secret is never logged, and PetKit is asked for it on a press only;
* the phone is told to ask the server rather than connect.
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local import ble_direct
from petkit_local.app_api.appkeys import BLE_DIRECT as APP_BLE_DIRECT
from petkit_local.app_api.server import create_app_api
from petkit_local.ble_direct import (
    MIN_INTERVAL_SECONDS, RETRY_SECONDS, BleakRadio, DirectReader, RadioError, _pick,
)
from petkit_local.devices.ble import CTW3_CLOCK_EPOCH, BLEDevice, BLERegistry
from petkit_local.devices.ble.framing import BLE_STREAM_HEADER, BLE_TYPE_REQUEST, ble_frame
from petkit_local.devices.ble.session import Ctw3Session, FrameAssembler, clock_payload
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.events import codes
from petkit_local.http.cloud_fetch import CloudRefused
from petkit_local.web.api import ble as ble_api
from petkit_local.web.appkeys import BLE_DIRECT
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app
from tests.test_app_api import PASSWORD, _Schemas
from tests.test_app_api_accessories import CTW3_ID, K3_ID, AccessoryEnv

SECRET = "0123456789abcdef"
START = int(time.time()) - 86400


def _records(count: int) -> bytes:
    return b"".join((START + i * 60 - CTW3_CLOCK_EPOCH).to_bytes(4, "big") + (20).to_bytes(2, "big")
                    for i in range(count))


def _packet(cmd: int, index: int, total: int, data: bytes) -> bytes:
    return bytes([*BLE_STREAM_HEADER, cmd, 1, index, total,
                  len(data) & 0xFF, len(data) >> 8]) + data


class Fountain:
    """A CTW3's side of the session, over whatever link it is given."""

    CHUNK = 510
    PACKET = 60

    def __init__(self, drinks: int = 0, secret: str = SECRET) -> None:
        self.memory = _records(drinks)
        self.secret = bytes.fromhex(secret)
        self.sent: list[tuple[int, int, bytes]] = []
        self.unlocked = False
        self.lose: set[int] = set()      # packet indexes dropped once
        self.mute: set[int] = set()      # commands never answered
        self.split = 0                   # bytes per notification, 0 for whole
        self.offset = 0
        self.status = bytes(26)
        self.feed = lambda data: None
        self.closed = lambda: None

    def notify(self, frame: bytes) -> None:
        size = self.split or len(frame)
        for i in range(0, len(frame), size):
            self.feed(frame[i:i + size])

    def chunk(self) -> list[bytes]:
        part = self.memory[self.offset:self.offset + self.CHUNK]
        return [part[i:i + self.PACKET] for i in range(0, len(part), self.PACKET)]

    def stream(self) -> None:
        packets = self.chunk()
        for i, data in enumerate(packets):
            if i in self.lose:
                self.lose.discard(i)
            else:
                self.notify(_packet(68, i, len(packets), data))
        self.notify(ble_frame(67, 9, b"", BLE_TYPE_REQUEST))

    async def write(self, raw: bytes) -> None:
        cmd, kind, seq = raw[3], raw[4], raw[5]
        data = raw[8:-1]
        self.sent.append((cmd, kind, data))
        if kind == 2:
            if cmd == 67:
                total = len(self.chunk())
                bits = int.from_bytes(data, "big")
                if any(not bits >> (31 - i) & 1 for i in range(total)):
                    self.stream()
                    return
                self.offset += self.CHUNK
                if self.offset < len(self.memory):
                    self.stream()
                else:
                    self.notify(ble_frame(69, 10, b"", BLE_TYPE_REQUEST))
            elif cmd == 69:
                self.memory = b""
            return
        if cmd in self.mute or (not self.unlocked and cmd not in (213, 86)):
            return
        reply = b"\x01"
        if cmd == 86:
            self.unlocked = data == self.secret
            reply = b"\x01" if self.unlocked else b"\x00"
        elif cmd == 200:
            reply = bytes([1, 111])
        elif cmd == 210:
            self.notify(ble_frame(230, 77, self.status, BLE_TYPE_REQUEST))
            reply = self.status
        elif cmd == 212:
            reply = b"\x01" + len(self.memory).to_bytes(4, "big")
        self.notify(ble_frame(cmd, seq, reply, 2))
        if cmd == 80:
            self.offset = 0
            self.stream()

    @property
    def erased(self) -> bool:
        return any(cmd == 69 for cmd, _, _ in self.sent)


class FakeRadio:
    """Hands out a link to one fountain, or refuses."""

    def __init__(self, fountain: Fountain) -> None:
        self.fountain = fountain
        self.refuse: Exception | None = None
        self.addresses: list[str] = []

    @asynccontextmanager
    async def link(self, address, feed, closed):
        self.addresses.append(address)
        if self.refuse is not None:
            raise self.refuse
        self.fountain.unlocked = False
        self.fountain.feed, self.fountain.closed = feed, closed
        yield SimpleNamespace(mtu=158, write=self.fountain.write)


@pytest.fixture(autouse=True)
def _impatient(monkeypatch):
    """The real waits, a hundred times shorter."""
    real = Ctw3Session.__init__

    def quick(self, *args, **kwargs):
        real(self, *args, **{"reply_timeout": 0.03, "stream_idle": 0.07, **kwargs})
    monkeypatch.setattr(Ctw3Session, "__init__", quick)


@pytest.fixture
def rig(event_store):
    registry = BLERegistry()
    ble = registry.register(ble_type="ctw3", petkit_id=CTW3_ID, link_with=300,
                            mac="AABBCCDDEE02", secret=SECRET)
    ble.direct = True
    fountain = Fountain()
    radio = FakeRadio(fountain)
    hub = EventHub()
    reader = DirectReader(registry, event_store, hub=hub, radio=radio)
    return SimpleNamespace(registry=registry, ble=ble, fountain=fountain, radio=radio,
                           reader=reader, store=event_store, hub=hub)


async def _drinks(rig) -> list[dict]:
    rows = await rig.store.query_timeline(device_id=CTW3_ID, limit=6000)
    return [r for r in rows if r["event_type"] == codes.BLE_DRINK_EVENT]


# --- the reading --------------------------------------------------------------------

async def test_a_reading_stores_drinks_status_and_firmware_once(rig):
    rig.fountain.memory = _records(5)
    assert await rig.reader.read(rig.ble)
    status = rig.reader.status(rig.ble)
    assert status.error == "" and status.new_drinks == 5 and status.ok_at
    assert len(await _drinks(rig)) == 5
    assert rig.ble.firmware == "1.111"
    assert rig.ble.state and rig.ble.last_seen and rig.ble.last_heard
    assert rig.radio.addresses == ["AA:BB:CC:DD:EE:02"]

    assert await rig.reader.read(rig.ble)
    assert rig.reader.status(rig.ble).new_drinks == 0
    assert len(await _drinks(rig)) == 5


async def test_the_session_asks_what_petkits_app_asks_in_its_order(rig):
    rig.fountain.memory = _records(1)
    await rig.reader.read(rig.ble)
    asked = [cmd for cmd, kind, _ in rig.fountain.sent if kind == 1]
    assert asked == [*codes.CTW3_SESSION_STEPS, 80]
    setting = next(data for cmd, _, data in rig.fountain.sent if cmd == 80)
    assert setting == (32).to_bytes(4, "big") + (158).to_bytes(4, "big")
    # A pushed status is acknowledged, or the fountain goes on repeating it.
    assert (230, 2, b"\x01") in rig.fountain.sent


async def test_a_warning_in_the_status_reaches_the_timeline(rig):
    rig.fountain.status = bytes(6) + b"\x01" + bytes(19)       # water low
    assert await rig.reader.read(rig.ble) and await rig.reader.read(rig.ble)
    rows = await rig.store.query_timeline(device_id=CTW3_ID, limit=10)
    assert [r["event_type"] for r in rows] == [codes.BLE_ALERT_START]


async def test_no_drink_waiting_starts_no_stream(rig):
    assert await rig.reader.read(rig.ble)
    assert 80 not in [cmd for cmd, _, _ in rig.fountain.sent]


async def test_a_drink_with_an_impossible_time_is_said_in_the_log(rig, caplog):
    bad = (5).to_bytes(4, "big") + (20).to_bytes(2, "big")      # January 2000
    rig.fountain.memory = _records(1) + bad
    with caplog.at_level(logging.INFO):
        assert await rig.reader.read(rig.ble)
    assert len(await _drinks(rig)) == 1
    assert "1 records with an impossible time" in caplog.text and bad.hex() in caplog.text
    assert "12 bytes of history waiting, 1 drinks read, 1 new" in caplog.text


async def test_a_history_of_one_chunk_is_left_on_the_fountain(rig):
    rig.fountain.memory = _records(85)
    assert await rig.reader.read(rig.ble)
    assert len(await _drinks(rig)) == 85
    assert not rig.fountain.erased and rig.fountain.memory


async def test_a_longer_history_comes_whole_and_is_then_retired(rig):
    rig.fountain.memory = _records(200)
    assert await rig.reader.read(rig.ble)
    assert len(await _drinks(rig)) == 200
    assert rig.fountain.erased and not rig.fountain.memory


async def test_nothing_is_retired_that_was_not_stored(rig, monkeypatch):
    rig.fountain.memory = _records(200)

    def broken():
        raise OSError("disk full")
    monkeypatch.setattr(rig.store, "transaction", broken)
    assert not await rig.reader.read(rig.ble)
    assert not rig.fountain.erased and rig.fountain.memory
    assert "still on the fountain" in rig.reader.status(rig.ble).error


@pytest.mark.parametrize("drinks", [60, 200])
async def test_a_lost_packet_is_asked_for_again(rig, drinks):
    rig.fountain.memory = _records(drinks)
    rig.fountain.lose = {2, 4}
    assert await rig.reader.read(rig.ble)
    assert len(await _drinks(rig)) == drinks


async def test_frames_cut_across_notifications_are_read(rig):
    rig.fountain.memory = _records(100)
    rig.fountain.split = 7
    assert await rig.reader.read(rig.ble)
    assert len(await _drinks(rig)) == 100


def test_the_assembler_skips_noise_and_never_waits_on_an_absurd_length():
    frames = FrameAssembler().feed(b"\x00\xfa" + b"\xfa\xfc\xfd\xd2\x02\x01\xff\xff"
                                   + ble_frame(212, 3, b"\x01") + ble_frame(200, 4, b"\x01\x02"))
    assert [(f.cmd, f.seq, f.data) for f in frames] == [(212, 3, b"\x01"), (200, 4, b"\x01\x02")]


def test_the_clock_counts_from_2000():
    payload = clock_payload(CTW3_CLOCK_EPOCH + 5)
    assert payload[:5] == b"\x00\x00\x00\x00\x05" and 0 <= payload[5] <= 26


# --- what goes wrong ----------------------------------------------------------------

async def test_a_refused_secret_is_said_and_never_logged(rig, caplog):
    caplog.set_level(logging.DEBUG)
    rig.ble.secret = "1111111111111111"
    assert not await rig.reader.read(rig.ble)
    status = rig.reader.status(rig.ble)
    assert status.error_code == "secret_refused"
    assert "1111111111111111" not in caplog.text + status.error


async def test_no_secret_opens_no_link(rig):
    rig.ble.secret = ""
    assert not await rig.reader.read(rig.ble)
    assert rig.reader.status(rig.ble).error_code == "secret_unknown"
    assert rig.radio.addresses == []


async def test_a_fountain_that_stops_answering_keeps_what_it_said(rig):
    rig.fountain.mute = {212}
    assert not await rig.reader.read(rig.ble)
    assert rig.reader.status(rig.ble).error_code == "link_lost"
    assert rig.ble.firmware == "1.111"


async def test_failures_are_retried_sooner_and_further_apart(rig):
    rig.radio.refuse = RadioError("not in range", "not_found")
    status = rig.reader.status(rig.ble)
    waits = []
    for _ in range(5):
        assert not await rig.reader.read(rig.ble)
        waits.append(round(status.due_at - time.time()))
    assert waits == [RETRY_SECONDS, 2 * RETRY_SECONDS, 4 * RETRY_SECONDS,
                     rig.ble.poll_every, rig.ble.poll_every]
    rig.radio.refuse = None
    assert await rig.reader.read(rig.ble)
    assert status.failures == 0 and status.error_code == ""


async def test_the_parents_session_is_waited_out(rig, monkeypatch):
    """A connected fountain does not advertise: looking for it then finds nothing."""
    monkeypatch.setattr(ble_direct, "RELAY_TICK_SECONDS", 0.001)
    held = [True, True, True, False]
    rig.reader._relay_holds = lambda ble: held.pop(0)
    assert await rig.reader.read(rig.ble)
    assert held == []


async def test_a_parent_that_never_lets_go_does_not_block_the_reading(rig, monkeypatch):
    monkeypatch.setattr(ble_direct, "RELAY_TICK_SECONDS", 0.001)
    monkeypatch.setattr(ble_direct, "RELAY_WAIT_SECONDS", 0.02)
    rig.reader._relay_holds = lambda ble: True
    assert await rig.reader.read(rig.ble)


async def test_an_unexpected_error_does_not_escape(rig):
    rig.radio.refuse = ZeroDivisionError()
    assert not await rig.reader.read(rig.ble)
    assert rig.reader.status(rig.ble).error_code == "failed"


async def test_only_what_is_switched_on_and_due_is_read(rig):
    now = time.time()
    assert rig.reader._due(rig.ble, now)
    await rig.reader.read(rig.ble)
    assert not rig.reader._due(rig.ble, now)
    assert rig.reader._due(rig.ble, now + max(rig.ble.poll_every, MIN_INTERVAL_SECONDS) + 60)
    rig.reader.request(rig.ble)
    assert rig.reader._due(rig.ble, now) and rig.reader.status(rig.ble).view()["pending"]
    rig.ble.direct = False
    assert not rig.reader._due(rig.ble, now)
    w5 = BLEDevice(ble_type="w5", petkit_id=5, direct=True)
    assert not rig.reader._due(w5, now)


async def test_without_the_library_the_radio_says_so(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "bleak", None)
    with pytest.raises(RadioError, match="bleak"):
        async with BleakRadio().link("AA:BB:CC:DD:EE:02", lambda d: None, lambda: None):
            pass


def test_a_characteristic_is_picked_by_what_it_can_do():
    one = SimpleNamespace(uuid=codes.BLE_GATT_WRITE, properties=["notify"])
    two = SimpleNamespace(uuid=codes.BLE_GATT_NOTIFY, properties=["write", "notify"])
    assert _pick([one, two], codes.BLE_GATT_WRITE, {"write"}) is two
    assert _pick([one, two], codes.BLE_GATT_NOTIFY, {"notify"}) is two
    assert _pick([one], codes.BLE_GATT_WRITE, {"write"}) is None


def test_the_switch_survives_a_restart(rig):
    assert BLEDevice.from_dict(rig.ble.to_dict()).direct is True
    old = rig.ble.to_dict()
    del old["direct"]
    assert BLEDevice.from_dict(old).direct is False


# --- the panel ----------------------------------------------------------------------

@pytest.fixture
async def panel(rig, monkeypatch):
    devices = DeviceRegistry()
    devices.get_or_create(petkit_id=300, device_type="t4", serial_number="SN300")
    app = create_panel_app(devices, rig.registry, rig.hub, {})
    app[BLE_DIRECT] = rig.reader
    asked: list[str] = []
    answer = {"result": {"list": [{"id": CTW3_ID, "type": 24, "mac": "aabbccddee02",
                                   "secret": SECRET, "sn": "S"}]}}

    async def fetch(session, upstream, device, endpoint):
        asked.append(endpoint)
        if isinstance(answer.get("refuse"), Exception):
            raise answer["refuse"]
        return answer
    monkeypatch.setattr(ble_api, "fetch_as_device", fetch)
    async with TestClient(TestServer(app)) as client:
        yield SimpleNamespace(client=client, asked=asked, answer=answer)


async def test_switching_it_on_fetches_the_missing_secret(rig, panel):
    rig.ble.direct, rig.ble.secret = False, ""
    r = await panel.client.post(f"/api/ble/{CTW3_ID}", json={"direct": True})
    body = await r.json()
    assert r.status == 200 and "secret_error" not in body, body
    assert rig.ble.direct and rig.ble.secret == SECRET
    assert panel.asked == ["dev_ble_device"]
    row = next(a for a in body["accessories"] if a["petkit_id"] == CTW3_ID)
    assert row["direct_supported"] and row["direct"] and row["direct_status"]["pending"]


async def test_a_secret_already_held_asks_petkit_nothing(rig, panel):
    rig.ble.direct = False
    await panel.client.post(f"/api/ble/{CTW3_ID}", json={"direct": True})
    r = await panel.client.post(f"/api/ble/{CTW3_ID}/poll")
    assert (await r.json())["via"] == "bluetooth" and panel.asked == []


async def test_a_secret_petkit_does_not_give_is_said(rig, panel):
    rig.ble.direct, rig.ble.secret = False, ""
    panel.answer["refuse"] = CloudRefused("no", 704)
    r = await panel.client.post(f"/api/ble/{CTW3_ID}", json={"direct": True})
    assert "PetKit refused" in (await r.json())["secret_error"]
    assert (await panel.client.post(f"/api/ble/{CTW3_ID}/poll")).status == 502


async def test_a_refused_secret_is_fetched_again_by_read_now(rig, panel):
    rig.ble.secret = "1111111111111111"
    await rig.reader.read(rig.ble)
    assert panel.asked == []                     # the loop never asks
    assert (await panel.client.post(f"/api/ble/{CTW3_ID}/poll")).status == 200
    assert panel.asked == ["dev_ble_device"] and rig.ble.secret == SECRET


async def test_only_a_ctw3_can_be_switched(rig, panel):
    rig.registry.register(ble_type="w5", petkit_id=5, link_with=300, mac="AABBCCDDEE05")
    assert (await panel.client.post("/api/ble/5", json={"direct": True})).status == 400
    assert (await panel.client.post(f"/api/ble/{CTW3_ID}", json={"direct": "yes"})).status == 400


# --- the phone app ------------------------------------------------------------------

@pytest.fixture
async def a(tmp_path, event_store, pet_registry):
    e = AccessoryEnv(tmp_path, event_store, pet_registry)
    e.radio = FakeRadio(Fountain(drinks=3))
    e.reader = DirectReader(e.ble, event_store, hub=e.hub, radio=e.radio)
    e.app = create_app_api(e.auth, e.registry, ble_registry=e.ble, event_store=event_store,
                           pet_registry=pet_registry, throttle=e.throttle, hub=e.hub,
                           ble_direct=e.reader)
    assert e.app[APP_BLE_DIRECT] is e.reader
    await e.start()
    await e.auth.set_password(PASSWORD)
    e.token = await e.login()
    yield e
    await e.client.close()


async def test_the_phone_asks_the_server_and_is_given_no_secret(a):
    a.ctw3.secret, a.ctw3.direct = SECRET, True
    r = await a.call("GET", f"/accessories/{CTW3_ID}/ble-sync")
    body = await r.json()
    _Schemas().check(body, "BleSync")
    assert body["secret"] is None and body["sync_supported"] is False
    assert body["server_sync"]["pending"] is False and SECRET not in await r.text()

    r = await a.call("POST", f"/accessories/{CTW3_ID}/sync")
    asked = await r.json()
    _Schemas().check(asked, "ServerSync")
    assert r.status == 202 and asked["pending"] is True

    await a.reader.read(a.ctw3)
    done = (await a.json(f"/accessories/{CTW3_ID}/ble-sync"))["server_sync"]
    assert (done["pending"], done["new_drinks"], done["error_code"]) == (False, 3, None)


async def test_a_missing_secret_does_not_hide_the_servers_answer(a):
    a.ctw3.secret, a.ctw3.direct = "", True
    await a.reader.read(a.ctw3)
    sync = (await a.json(f"/accessories/{CTW3_ID}/ble-sync"))["server_sync"]
    assert sync["error_code"] == "secret_unknown" and sync["error"]


async def test_switched_off_the_phone_syncs_as_before(a):
    a.ctw3.secret = SECRET
    body = await a.json(f"/accessories/{CTW3_ID}/ble-sync")
    assert body["secret"] == SECRET and body["server_sync"] is None
    for wanted in (CTW3_ID, K3_ID):
        r = await a.call("POST", f"/accessories/{wanted}/sync")
        assert r.status == 409 and (await r.json())["error"] == "server_sync_off"
    assert (await a.call("POST", "/accessories/12345/sync")).status == 404
