"""The command-line provisioner (`ble_provision.py`) against the Provision tab.

`provision.js` is the reference. Both are run here against the same scripted
device, on a virtual clock, and every write is compared: its bytes and its time.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from petkit_local import ble_provision as bp
from tests.test_provision_js import PROVISION_JS

PAYLOAD = bp.build_payload("Mon réseau", 'p"ss wörd', "http://192.0.2.10/6/", 5.75, "Asia/Kathmandu")

#: Answers per key, in order; the last one repeats. None is silence, "gone" a
#: device that hangs up. `result` is what the command returns, `page` the page.
ID, OK = {"sn": "X", "version": "943"}, {"state": 1}
SCRIPTS = {
    "joins": ({110: [ID], 151: [OK], 112: [{"state": 1}, {"state": 2}, {"state": 6}, {"state": 10}]},
              bp.JOINED, True),
    "server_only": ({110: [ID], 151: [OK], 112: [{"state": 7, "code": 0}]}, bp.JOINED, True),
    "asked_twice": ({110: [None, ID], 151: [OK], 112: [{"state": 10}]}, bp.JOINED, True),
    "never_answers": ({110: [None]}, bp.FAILED, False),
    "no_ack": ({110: [ID], 151: [None]}, bp.FAILED, False),
    "password_recovers": ({110: [ID], 151: [OK], 112: [{"state": 3, "code": 2}, {"state": 7}]},
                          bp.JOINED, True),
    "no_such_wifi": ({110: [ID], 151: [OK], 112: [{"state": 2}, {"state": 4}]}, bp.FAILED, False),
}

JS = r"""
const noop = () => {};
globalThis.location = {pathname: '/'};
const node = {style: {}, textContent: '', scrollHeight: 0};
globalThis.document = {addEventListener: noop, getElementById: () => node};
const m = await import(PROVISION);
let now = 0;
Date.now = () => now;
globalThis.setTimeout = (fn, ms) => { queueMicrotask(() => { now += ms; fn(); }); };
const {scripts, payload, blufi} = JSON.parse(ARGS);
const out = {};
for (const [name, script] of Object.entries(scripts)) {
  now = 0;
  const writes = [], asked = {}, dev = {frag: [], replies: {}};
  let notify;
  const reply = doc => {
    const json = [...new TextEncoder().encode(JSON.stringify(doc))];
    const say = bytes => notify({target: {value: new DataView(new Uint8Array(bytes).buffer)}});
    if (!blufi) { say([...m.pkFrame(0, doc)]); return; }
    for (let off = 0; off < json.length; off += 12) {
      const part = json.slice(off, off + 12), left = json.length - off;
      say(left > 12 ? [0x4d, 0x10, 0, 14, left & 255, left >> 8, ...part]
                    : [0x4d, 0, 0, part.length, ...part]);
    }
  };
  const rx = {
    uuid: '0000aaa2-0000-1000-8000-00805f9b34fb',
    writeValueWithResponse: async bytes => {
      writes.push([Math.round(now), Buffer.from(bytes).toString('hex')]);
      let doc;
      if (blufi) {
        dev.replies = {};
        m.blufiExplain(new DataView(bytes.slice().buffer), dev);
        const key = Object.keys(dev.replies)[0];
        if (key === undefined) return;
        doc = {key: Number(key)};
      } else doc = m.pkParse(bytes);
      const answers = script[doc.key] || [null];
      const n = (asked[doc.key] = (asked[doc.key] || 0) + 1);
      const payload = answers[Math.min(n, answers.length) - 1];
      if (payload) reply({key: doc.key, payload});
    },
  };
  const tx = {
    uuid: '0000aaa1-0000-1000-8000-00805f9b34fb',
    addEventListener: (_t, fn) => { notify = fn; },
    startNotifications: async () => {},
  };
  const service = {
    getCharacteristics: async () => [tx, rx],
    getCharacteristic: async uuid => (uuid.includes('ff01') ? rx : tx),
  };
  const run = blufi ? m.provisionBlufi : m.provisionPetkit;
  out[name] = {result: await run(service, {payload, language: 'fr_FR'}), writes};
}
console.log(JSON.stringify(out));
"""


class Device:
    """The same scripted device, as a `BleakClient`."""

    def __init__(self, script: dict, blufi: bool) -> None:
        self.script, self.blufi = script, blufi
        self.is_connected, self.now = True, 0.0
        self.writes: list = []
        self.asked: dict = {}
        self.partial = b""

    async def sleep(self, seconds: float) -> None:
        self.now += seconds

    async def start_notify(self, _tx, callback) -> None:
        self.notify = callback

    async def write_gatt_char(self, _rx, data: bytes, response: bool) -> None:
        assert response
        if not self.is_connected:
            raise OSError("not connected")
        self.writes.append([round(self.now * 1000), data.hex()])
        if self.blufi:
            more = bool(data[1])
            self.partial += data[6:] if more else data[4:]
            if more:
                return
            doc, self.partial = json.loads(self.partial), b""
        else:
            doc = bp.pk_parse(data)
        key = doc["key"]
        answers = self.script.get(key, [None])
        self.asked[key] = self.asked.get(key, 0) + 1
        payload = answers[min(self.asked[key], len(answers)) - 1]
        if payload == "gone":
            self.is_connected = False
        elif payload:
            reply = {"key": key, "payload": payload}
            frames = (bp.blufi_frames(0, bp._json(reply))[0] if self.blufi
                      else [bp.pk_frame(0, reply)])
            for frame in frames:
                self.notify(None, bytearray(frame))


def _run(script: dict, blufi: bool, monkeypatch) -> tuple[int, Device]:
    dev = Device(script, blufi)
    monkeypatch.setattr(bp, "asyncio", SimpleNamespace(sleep=dev.sleep))
    monkeypatch.setattr(bp, "time", SimpleNamespace(monotonic=lambda: dev.now,
                                                    strftime=lambda _f: "00:00:00"))
    args = (dev, "tx", "rx", PAYLOAD) + (("fr_FR",) if blufi else ())
    result = asyncio.run((bp.provision_blufi if blufi else bp.provision_petkit)(*args))
    return result, dev


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("blufi", [False, True], ids=["ingenic", "esp32"])
def test_the_command_writes_what_the_page_writes_when_it_writes_it(blufi, monkeypatch):
    args = json.dumps({"scripts": {n: s[0] for n, s in SCRIPTS.items()},
                       "payload": PAYLOAD, "blufi": blufi})
    code = JS.replace("PROVISION", repr(PROVISION_JS.as_uri())).replace("ARGS", json.dumps(args))
    proc = subprocess.run(["node", "--input-type=module"], input=code, capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    page = json.loads(proc.stdout)
    for name, (script, result, page_result) in SCRIPTS.items():
        got, dev = _run(script, blufi, monkeypatch)
        assert page[name]["result"] is page_result, name
        assert got == result, name
        assert dev.writes == page[name]["writes"], name


FORM_JS = r"""
const noop = () => {};
globalThis.location = {pathname: '/'};
const values = JSON.parse(FORM);
const nodes = {};
let click;
globalThis.document = {
  addEventListener: (type, fn) => { if (type === 'click') click = fn; },
  getElementById: id => (nodes[id] ??= {style: {}, textContent: '', value: values[id] ?? ''}),
};
const rx = {
  uuid: '0000aaa2-0000-1000-8000-00805f9b34fb',
  writeValueWithResponse: async bytes => {
    const doc = m.pkParse(bytes);
    if (doc.key === 151) { console.log(JSON.stringify(doc.payload)); process.exit(0); }
    notify({target: {value: new DataView(m.pkFrame(0, {key: 110, payload: {}}).buffer)}});
  },
};
let notify;
const tx = {uuid: '0000aaa1-0000-1000-8000-00805f9b34fb', startNotifications: async () => {},
            addEventListener: (_t, fn) => { notify = fn; }};
const gatt = {getPrimaryService: async () => ({getCharacteristics: async () => [tx, rx]}),
              disconnect: noop};
Object.defineProperty(globalThis, 'navigator', {configurable: true, value: {
  language: 'fr-FR',
  bluetooth: {requestDevice: async () => ({name: 'Petkit_T5', gatt: {connect: async () => gatt}})},
}});
const m = await import(PROVISION);
const button = {dataset: {action: 'provision'}, closest: () => button};
click({target: button});
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_settings_are_the_ones_the_form_sends():
    """Order included: the text of the document is what is sent and checksummed."""
    form = {"p-ssid": PAYLOAD["ssid"], "p-pass": PAYLOAD["pwd"], "p-tz": "5.75",
            "p-server": PAYLOAD["apiServers"][0]}
    code = FORM_JS.replace("PROVISION", repr(PROVISION_JS.as_uri())).replace(
        "FORM", json.dumps(json.dumps(form)))
    proc = subprocess.run(["node", "--input-type=module"], input=code, capture_output=True,
                          text=True, encoding="utf-8", timeout=60,
                          env={**os.environ, "TZ": "Asia/Kathmandu"})
    page = json.loads(proc.stdout or "null")
    assert page, proc.stderr[-2000:]
    # Node names this zone by its older alias on some builds.
    page["locale"] = page["locale"].replace("Katmandu", "Kathmandu")
    assert list(page.items()) == list(PAYLOAD.items())


def test_a_device_that_never_reports_joining_is_not_called_set_up(monkeypatch):
    """The page says so in words. A script only reads the exit status."""
    script = {110: [ID], 151: [OK], 112: [{"state": 6}]}
    assert _run(script, False, monkeypatch)[0] == bp.ACCEPTED
    assert _run(script, True, monkeypatch)[0] == bp.FAILED


def test_a_device_that_hangs_up_once_it_has_joined_is_set_up(monkeypatch):
    dev = Device({110: [ID], 151: [OK], 112: [{"state": 10}], 114: ["gone"]}, True)
    monkeypatch.setattr(bp, "asyncio", SimpleNamespace(sleep=dev.sleep))
    assert asyncio.run(bp.provision_blufi(dev, "tx", "rx", PAYLOAD, "en_US")) == bp.JOINED


def test_the_wifi_password_is_never_printed(monkeypatch, capsys):
    _run({110: [{"pwd": "s3cret", "wifi": {"secret": "s3cret"}}], 151: [OK],
          112: [{"state": 10}]}, False, monkeypatch)
    out = capsys.readouterr().out
    assert "s3cret" not in out and "ss w" not in out and "***" in out


def test_garbage_from_a_device_is_ignored():
    for junk in (b"", b"{", b"[1]", b"7", b"\xff\xfe", b"\xfa\xfc\xfd\x46" + b"\xff" * 9,
                 b"[" * 100_000):
        assert bp.pk_parse(junk) is None
    replies = bp._Replies()
    for doc in ({"key": [1]}, {"payload": {}}, {"key": 112, "payload": 3}, None):
        replies.take(doc)
    assert replies == {112: {}}
    assert bp.join_state_text({"state": [1]}) == "state [1]"


def test_the_timezone_is_rounded_as_the_page_rounds_it():
    # (h).toFixed(1) in node.
    for hours, text in {5.75: "5.8", 0.25: "0.3", -3.25: "-3.3", -9.5: "-9.5", 1: "1.0"}.items():
        assert bp.timezone_text(hours) == text


# ---------------- finding the device ----------------

def _seen(*names: str) -> dict:
    return {f"AA:{i}": (SimpleNamespace(name=None), SimpleNamespace(local_name=n))
            for i, n in enumerate(names)}


class Scanner:
    def __init__(self, *rounds: dict) -> None:
        self.rounds = list(rounds)

    async def discover(self, timeout: float, return_adv: bool) -> dict:
        return self.rounds.pop(0) if len(self.rounds) > 1 else self.rounds[0]


def _find(scanner: Scanner, *argv: str):
    args = bp.parse_args(["--scan-only", "--wait", "0", *argv])
    args.scan_only = False
    return asyncio.run(bp._find(scanner, args))


def test_a_fountain_nearby_does_not_hide_the_feeder():
    seen = _seen("Petkit_CTW3_1", "Petkit_D4SH_2", "TV", "")
    code, device = _find(Scanner(seen))
    assert code == 0 and device is seen["AA:1"][0]


def test_two_devices_are_never_chosen_between(capsys):
    seen = _seen("Petkit_T5_1", "Petkit_D4_2")
    assert _find(Scanner(seen)) == (bp.NOT_FOUND, None)
    assert "--address" in capsys.readouterr().out
    assert _find(Scanner(seen), "--address", "aa:1") == (0, seen["AA:1"][0])


def test_an_accessory_named_by_its_address_is_refused():
    assert _find(Scanner(_seen("Petkit_K3_1")), "--address", "AA:0") == (bp.UNSUPPORTED, None)


def test_it_gives_up_when_nothing_answers():
    assert _find(Scanner(_seen("TV"))) == (bp.NOT_FOUND, None)


@pytest.mark.parametrize("service, tx, rx, blufi", [
    (bp.BLE_SERVICE, bp.BLE_TX, bp.BLE_RX, False),
    (bp.BLUFI_SERVICE, bp.BLUFI_E2P, bp.BLUFI_P2E, True),
    ("0000180a-0000-1000-8000-00805f9b34fb", "x", "y", None),
])
def test_the_whole_command(service, tx, rx, blufi, monkeypatch, capsys):
    """From the scan to the exit status, with `bleak` replaced."""
    dev = Device({110: [ID], 151: [OK], 112: [{"state": 10}]}, bool(blufi))
    dev.services = [SimpleNamespace(uuid=service.upper(), characteristics=[
        SimpleNamespace(uuid=rx, properties=["write"]),
        SimpleNamespace(uuid=tx, properties=["notify"])])]
    used = []

    class Client:
        def __init__(self, device, timeout: float) -> None:
            used.append(device)

        async def __aenter__(self):
            return dev

        async def __aexit__(self, *_exc) -> None:
            raise BleakError("already gone")

    class BleakError(Exception):
        pass

    seen = _seen("Petkit_D4SH_1")
    monkeypatch.setitem(sys.modules, "bleak", SimpleNamespace(
        BleakClient=Client, BleakScanner=Scanner(seen)))
    monkeypatch.setitem(sys.modules, "bleak.exc", SimpleNamespace(BleakError=BleakError))
    monkeypatch.setattr(bp.asyncio, "sleep", dev.sleep)
    monkeypatch.setenv("WIFI_PASS", "s3cret")
    code = bp.main(["--ssid", "x", "--server", "http://192.0.2.10:8080/6/"])
    out = capsys.readouterr().out
    assert used == [seen["AA:0"][0]] and "s3cret" not in out
    assert code == (bp.UNSUPPORTED if blufi is None else bp.JOINED), out
    assert ("port 80" in out) is bool(blufi)
    assert bool(dev.writes) is (blufi is not None)


# ---------------- the command line ----------------

@pytest.mark.parametrize("argv", [
    [], ["--ssid", "x"],
    ["--ssid", "x", "--server", "192.0.2.10"],
    ["--ssid", "x", "--server", "http://192.0.2.10"],
    ["--ssid", "x", "--server", "http://192.0.2.10:port/6/"],
    ["--ssid", "x", "--server", "http://192.0.2.10/6/", "--tz", "nan"],
    ["--ssid", "x", "--server", "http://192.0.2.10/6/", "--tz", "60"],
])
def test_a_wrong_command_is_refused_before_any_bluetooth(argv):
    with pytest.raises(SystemExit) as stop:
        bp.parse_args(argv)
    assert stop.value.code == bp.USAGE


def test_a_missing_password_is_refused(monkeypatch):
    monkeypatch.delenv("WIFI_PASS", raising=False)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
    assert bp.main(["--ssid", "x", "--server", "http://192.0.2.10/6/"]) == bp.USAGE


def test_without_bleak_it_says_what_to_install(monkeypatch, capsys):
    """The add-on image and CI do not have it, and CI imports every module."""
    monkeypatch.setitem(sys.modules, "bleak", None)
    assert bp.main(["--scan-only"]) == bp.NO_BLUETOOTH
    assert "pip install bleak" in capsys.readouterr().out


def test_the_file_runs_alone(tmp_path):
    """It is meant to be copied to the computer that has the radio."""
    copy = shutil.copy(bp.__file__, tmp_path)
    r = subprocess.run([sys.executable, "-I", copy, "--help"], capture_output=True, text=True)
    assert r.returncode == 0 and "--scan-only" in r.stdout, r.stderr
