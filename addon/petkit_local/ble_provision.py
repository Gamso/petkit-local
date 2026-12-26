"""Set a device up over Bluetooth from a command line, without a browser.

The panel's Provision tab needs Web Bluetooth: Chrome or Edge, on a page served
over HTTPS with a certificate the browser trusts, on a computer near the device.
A container publishes the panel on plain HTTP, and the computer with a Bluetooth
radio is often a server with no screen. There, one command does what the tab does:

    pip install bleak
    python3 ble_provision.py --ssid MyWifi --server http://192.168.1.10/6/

This file needs nothing else from the package, on purpose: it can be copied alone
to the computer with the radio. `bleak` is imported in `run` only, because
neither the add-on image nor CI has it.

`web/static/js/provision.js` is the reference and says where each constant and
delay comes from. This is the same exchange, and `tests/test_ble_provision.py`
runs both against one scripted device and compares every byte written and when.
Change one and that test asks for the other.

From upstream alex-so-3/petkit-local#46, whose author set up a T5 (firmware 943)
with it. The ESP32 path has not been run against a device from here.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import math
import os
import re
import sys
import time
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlsplit

# --- Ingenic devices (T5/T6/T7/D4H/D4SH/W7H): framed JSON -------------------
BLE_SERVICE = "0000aaa0-0000-1000-8000-00805f9b34fb"
BLE_TX = "0000aaa1-0000-1000-8000-00805f9b34fb"  # device -> us, notify
BLE_RX = "0000aaa2-0000-1000-8000-00805f9b34fb"  # us -> device, write
PK_MAGIC = bytes([0xFA, 0xFC, 0xFD, 0x46])
PK_TAIL = 0xFB
PK_TYPE_OUT = 0x18

# --- ESP32 devices (T4, D4, D4S): the same JSON as BLUFI custom data ---------
BLUFI_SERVICE = "0000ffff-0000-1000-8000-00805f9b34fb"
BLUFI_P2E = "0000ff01-0000-1000-8000-00805f9b34fb"  # us -> device, write
BLUFI_E2P = "0000ff02-0000-1000-8000-00805f9b34fb"  # device -> us, notify
BLUFI_TYPE_DATA = 0x01
BLUFI_DATA_CUSTOM = 0x13
BLUFI_DATA_WIFI_REP = 0x0F
BLUFI_DATA_ERROR_INFO = 0x12
BLUFI_FC_FRAG = 0x10
BLUFI_FRAG_LEN = 12

#: What the device reports in key 112 while it joins.
PK_JOIN_STATES = {
    0: "starting",
    1: "looking for the network",
    2: "connecting to the network",
    3: "the Wi-Fi password is wrong",
    4: "that Wi-Fi network was not found",
    5: "could not connect to the Wi-Fi",
    6: "on Wi-Fi, connecting to the server",
    7: "connected to the server",
    8: "could not connect to the server",
    9: "connecting to MQTT",
    10: "online",
}
PK_JOIN_FAILED = (4, 5, 8)
PK_JOIN_WARN = (3,)
PK_JOIN_DONE = (7, 10)

#: Bluetooth-only accessories: no Wi-Fi to set up.
BLE_ACCESSORY_PREFIXES = (
    "Petkit_W5", "Petkit_W4X", "Petkit_CTW2", "Petkit_CTW3", "Petkit_K2", "Petkit_K3",
)

# Exit codes. ACCEPTED is not JOINED: the device took the settings, then said
# nothing about reaching the server.
JOINED, FAILED, USAGE, NOT_FOUND, UNSUPPORTED, NO_BLUETOOTH, ACCEPTED = range(7)

SCAN_SECONDS = 8.0
_SECRETS = frozenset({"pwd", "password", "secret"})


# ---------------- Framing ----------------

def _json(obj) -> bytes:
    """The bytes `JSON.stringify` gives: the CRC and the fragments depend on them."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


def pk_crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, xorout 0."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def pk_frame(seq: int, obj) -> bytes:
    """One JSON document in the FA FC FD 46 envelope. The length counts the CRC."""
    body = _json(obj)
    return (PK_MAGIC + bytes([PK_TYPE_OUT, seq & 0xFF]) + (len(body) + 2).to_bytes(2, "little")
            + body + pk_crc16(body).to_bytes(2, "little") + bytes([PK_TAIL]))


def pk_parse(data: bytes) -> dict | None:
    """The document a device sent, framed or bare. None if it is neither."""
    candidates = [data]
    if len(data) >= 11 and data[:4] == PK_MAGIC:
        # Some models count the CRC in the length and some do not.
        length = int.from_bytes(data[6:8], "little")
        candidates = [data[8:8 + length - 2], data[8:-3]]
    for raw in candidates:
        try:
            doc = json.loads(raw.decode())
        except (ValueError, RecursionError):
            continue
        return doc if isinstance(doc, dict) else None
    return None


def blufi_frames(seq: int, data: bytes) -> tuple[list[bytes], int]:
    """`data` as BLUFI custom-data frames, and the next sequence number.

    A fragment carries what REMAINS, itself included, not the whole length.
    """
    head = BLUFI_TYPE_DATA | (BLUFI_DATA_CUSTOM << 2)
    frames = []
    for off in range(0, len(data), BLUFI_FRAG_LEN):
        chunk = data[off:off + BLUFI_FRAG_LEN]
        remaining = len(data) - off
        flags = 0x00
        if remaining > BLUFI_FRAG_LEN:
            flags = BLUFI_FC_FRAG
            chunk = remaining.to_bytes(2, "little") + chunk
        frames.append(bytes([head, flags, seq & 0xFF, len(chunk)]) + chunk)
        seq += 1
    return frames, seq


# ---------------- What is sent ----------------

def timezone_text(hours: float) -> str:
    """Hours with one decimal, rounded as `Number.toFixed` does.

    Python's own format gives "0.2" for a quarter of an hour, the page "0.3".
    """
    return str(Decimal(str(hours)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def build_payload(ssid: str, pwd: str, server: str, tz_hours: float, zone: str) -> dict:
    """The key-151 payload, in the page's order. `locale` is a time zone NAME."""
    return {
        "ssid": ssid,
        "pwd": pwd,
        "hide": 1,
        "locale": zone,
        "timezone": timezone_text(tz_hours),
        "apiServers": [server],
        "ipServers": [server],
    }


def join_state_text(payload: dict | None) -> str:
    if not payload or "state" not in payload:
        return "never reported"
    base = PK_JOIN_STATES.get(_state(payload), f"state {payload['state']}")
    return f"{base} (code {payload['code']})" if "code" in payload else base


def _state(payload: dict | None) -> int | None:
    state = (payload or {}).get("state")
    return state if isinstance(state, int) else None


def _redacted(obj):
    if isinstance(obj, dict):
        return {k: "***" if k in _SECRETS else _redacted(v) for k, v in obj.items()}
    return [_redacted(v) for v in obj] if isinstance(obj, list) else obj


def _log(msg: str) -> None:
    # A device names itself, and a Windows console may not know the character.
    print(time.strftime("%H:%M:%S"), msg.encode("ascii", "backslashreplace").decode(), flush=True)


# ---------------- The exchange ----------------

class _Replies(dict):
    """The last payload received for each key."""

    def take(self, doc: dict | None) -> None:
        if doc is None or not isinstance(doc.get("key"), int):
            return
        payload = doc.get("payload")
        self[doc["key"]] = payload if isinstance(payload, dict) else {}
        _log(f"device: key {doc['key']} {json.dumps(_redacted(self[doc['key']]))}")


async def _finish(send, *docs: dict) -> int:
    """The device has joined. Losing it now changes nothing: it may hang up first."""
    try:
        for doc in docs:
            await send(doc)
    except Exception as exc:  # noqa: BLE001 - bleak's own class is not importable here
        _log(f"the device hung up before the last message ({type(exc).__name__})")
    return JOINED


def _report(payload: dict | None) -> None:
    _log(f"device: {join_state_text(payload)}")
    if _state(payload) in PK_JOIN_WARN:
        _log("warning: devices have been seen to recover from this one, still waiting")


async def provision_petkit(client, tx, rx, payload: dict, *, response: bool = True) -> int:
    """The Ingenic exchange. The delays are the official app's: do not round them."""
    replies = _Replies()
    await client.start_notify(tx, lambda _char, data: replies.take(pk_parse(bytes(data))))
    seq = 0

    async def send(doc: dict) -> None:
        nonlocal seq
        frame = pk_frame(seq, doc)
        seq += 1
        await client.write_gatt_char(rx, frame, response=response)

    async def heard(answered) -> bool:
        for _ in range(20):
            if answered():
                return True
            await asyncio.sleep(0.25)
        return answered()

    _log("asking the device who it is")
    await send({"key": 110})
    if not await heard(lambda: 110 in replies):
        _log("no answer yet, asking once more")
        await send({"key": 110})
        if not await heard(lambda: 110 in replies):
            _log("the device never answered: make sure it is still in pairing mode")
            return FAILED
    await asyncio.sleep(1.045)

    _log("sending the Wi-Fi and server address")
    await send({"key": 151, "payload": payload})
    if not await heard(lambda: _state(replies.get(151)) == 1):
        _log("the device did not accept them")
        return FAILED

    _log("accepted, waiting for the device to join the network")
    shown = None
    for poll in range(25):
        await asyncio.sleep(3.0 if poll else 3.34)
        await send({"key": 112})
        state = _state(replies.get(112))
        if state != shown:
            shown = state
            _report(replies[112])
        if state in PK_JOIN_DONE:
            await asyncio.sleep(5.78)
            await send({"key": 112})
            await asyncio.sleep(1.03)
            if _state(replies.get(112)) in PK_JOIN_DONE:
                return await _finish(send, {"key": 101})
        if _state(replies.get(112)) in PK_JOIN_FAILED:
            _log(f"the device gave up: {join_state_text(replies[112])}")
            return FAILED
    _log(f"the device did not report joining (last status: {join_state_text(replies.get(112))})")
    return ACCEPTED


async def provision_blufi(client, tx, rx, payload: dict, language: str, *,
                          response: bool = True) -> int:
    """The ESP32 exchange: the same keys, carried as BLUFI custom data."""
    replies = _Replies()
    partial = bytearray()

    def on_notify(_char, data: bytearray) -> None:
        packet = bytes(data)
        if len(packet) < 4 or packet[0] & 0x03 != BLUFI_TYPE_DATA:
            return
        subtype, body = packet[0] >> 2, packet[4:4 + packet[3]]
        if subtype == BLUFI_DATA_CUSTOM:
            if packet[1] & BLUFI_FC_FRAG:
                partial.extend(body[2:])
                return
            whole = bytes(partial) + body
            partial.clear()
            replies.take(pk_parse(whole))
        elif subtype == BLUFI_DATA_WIFI_REP:
            _log("device: Wi-Fi " + ("connected" if body[1:2] == b"\0" else "not connected"))
        elif subtype == BLUFI_DATA_ERROR_INFO:
            _log(f"device: BLUFI error report, code {body[:1].hex()}")

    await client.start_notify(tx, on_notify)
    seq = 0

    async def send(doc: dict) -> None:
        nonlocal seq
        frames, seq = blufi_frames(seq, _json(doc))
        for frame in frames:
            await client.write_gatt_char(rx, frame, response=response)

    async def heard(answered, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while client.is_connected and time.monotonic() < end and not answered():
            await asyncio.sleep(0.25)
        return answered()

    def silence(what: str) -> int:
        _log(("timed out" if client.is_connected else "the device disconnected") + f" {what}")
        return FAILED

    _log("asking the device who it is")
    await send({"key": 110})
    await asyncio.sleep(2)
    if client.is_connected and 110 not in replies:
        _log("no answer yet, asking once more")
        await send({"key": 110})
    if not await heard(lambda: 110 in replies, 5):
        return silence("before it identified itself")

    _log("sending the Wi-Fi and server address")
    await send({"key": 151, "payload": payload})
    if not await heard(lambda: _state(replies.get(151)) in (1, *PK_JOIN_FAILED), 10):
        return silence("before it accepted them")
    if _state(replies[151]) != 1:
        _log(f"the device refused them: {join_state_text(replies[151])}")
        return FAILED

    _log("accepted, waiting for the device to join the network")
    await send({"key": 112})
    shown = None
    asked_details = False
    end = time.monotonic() + 120
    while client.is_connected and time.monotonic() < end:
        await asyncio.sleep(1)
        state = _state(replies.get(112))
        if state != shown:
            shown = state
            _report(replies[112])
        if state in PK_JOIN_FAILED:
            _log(f"the device gave up: {join_state_text(replies[112])}")
            return FAILED
        if state in PK_JOIN_DONE:
            return await _finish(send, {"key": 114, "payload": {"language": language}},
                                 {"key": 101})
        if state == 6 and not asked_details:
            asked_details = True
            await send({"key": 111})
        else:
            await send({"key": 112})
    return silence(f"before it joined (last status: {join_state_text(replies.get(112))})")


# ---------------- Finding the device ----------------

def pick_devices(seen: dict, prefix: str, address: str | None) -> list[tuple[str, str, object]]:
    """`(name, address, device)` of what a scan saw and the user can mean.

    An accessory never hides the device being set up: a fountain on the same
    shelf advertises all day, while the feeder is only found in pairing mode.
    """
    named = [(adv.local_name or dev.name or "", addr, dev) for addr, (dev, adv) in seen.items()]
    if address:
        return [d for d in named if d[1].upper() == address.upper()]
    return sorted((d for d in named
                   if d[0].startswith(prefix) and not d[0].startswith(BLE_ACCESSORY_PREFIXES)),
                  key=lambda d: d[:2])


async def _find(scanner, args: argparse.Namespace) -> tuple[int, object]:
    """`(0, device)`, or an exit code and None."""
    _log(f"looking for {args.address or args.name + '*'} for up to {args.wait} s: "
         "put the device in pairing mode")
    end = time.monotonic() + args.wait
    while True:
        found = pick_devices(await scanner.discover(timeout=SCAN_SECONDS, return_adv=True),
                             args.name, args.address)
        for name, address, _dev in found:
            _log(f"found {name or '(no name)'} at {address}")
        if len(found) == 1:
            break
        if found:
            _log("several devices answer: choose one with --address")
            return (0 if args.scan_only else NOT_FOUND), None
        if time.monotonic() >= end:
            _log("no device found")
            return NOT_FOUND, None
    name, _address, device = found[0]
    if name.startswith(BLE_ACCESSORY_PREFIXES):
        _log("this accessory has no Wi-Fi to set up: pair it in the panel, on the page of the "
             "litter box or feeder that will relay for it")
        return UNSUPPORTED, None
    return 0, device


def _characteristic(service, uuid: str, *properties: str):
    """By UUID, or like the page the first one that can do the job."""
    chars = service.characteristics
    return (next((c for c in chars if c.uuid.lower() == uuid), None)
            or next((c for c in chars if set(properties) & set(c.properties)), None))


async def provision(client, args: argparse.Namespace, pwd: str) -> int:
    """Set up a connected device, with whichever protocol it offers."""
    payload = build_payload(args.ssid, pwd, args.server, args.tz, args.zone)
    services = {s.uuid.lower(): s for s in client.services}
    blufi = BLE_SERVICE not in services
    service = services.get(BLUFI_SERVICE if blufi else BLE_SERVICE)
    if service is None:
        _log("this device offers no Wi-Fi setup over Bluetooth. Services seen: "
             + ", ".join(sorted(services)))
        return UNSUPPORTED
    tx = _characteristic(service, BLUFI_E2P if blufi else BLE_TX, "notify", "indicate")
    rx = _characteristic(service, BLUFI_P2E if blufi else BLE_RX,
                         "write", "write-without-response")
    if tx is None or rx is None:
        _log("the device's setup service has no way in or out")
        return UNSUPPORTED
    response = "write" in rx.properties
    if not blufi:
        return await provision_petkit(client, tx, rx, payload, response=response)
    if (urlsplit(args.server).port or 80) != 80 or args.server.startswith("https"):
        _log("warning: this is an ESP32 model, and they need the server on http port 80")
    return await provision_blufi(client, tx, rx, payload, args.language, response=response)


async def run(args: argparse.Namespace, pwd: str) -> int:
    try:
        from bleak import BleakClient, BleakScanner  # noqa: PLC0415 - only where the radio is
        from bleak.exc import BleakError  # noqa: PLC0415
    except ImportError:
        _log("this needs the bleak library: pip install bleak")
        return NO_BLUETOOTH

    try:
        code, device = await _find(BleakScanner, args)
    except (BleakError, OSError) as exc:
        _log(f"Bluetooth is not usable on this computer: {exc}")
        return NO_BLUETOOTH
    if device is None or args.scan_only:
        return code

    result = FAILED
    try:
        async with BleakClient(device, timeout=20) as client:
            result = await provision(client, args, pwd)
    except (BleakError, OSError, asyncio.TimeoutError) as exc:
        # Raised by the hang-up after a finished exchange too: keep its result.
        _log(f"the Bluetooth connection failed: {exc or type(exc).__name__}")
    _log({
        JOINED: "done: the device is on the network and has reached the server",
        ACCEPTED: "the device took the settings but never said it joined: "
                  "watch the panel's Devices tab",
    }.get(result, "the device was not set up"))
    return result


# ---------------- Command line ----------------

def local_offset_hours() -> float:
    offset = datetime.now().astimezone().utcoffset()
    return offset.total_seconds() / 3600 if offset else 0.0


def local_zone_name() -> str:
    """This computer's zone name, or "". Never guessed from the offset, which
    names no single zone. Windows has no IANA name to give."""
    names = [os.environ.get("TZ", "").lstrip(":"),
             os.path.realpath("/etc/localtime").partition("zoneinfo/")[2]]
    try:
        with open("/etc/timezone", encoding="utf-8") as f:
            names.append(f.read().strip())
    except (OSError, ValueError):
        pass
    return next((n for n in names if re.fullmatch(r"[A-Za-z_]+(/[\w+-]+)+", n)), "")


def _server(value: str) -> str:
    try:
        url = urlsplit(value)
        ok = url.scheme in ("http", "https") and url.hostname and (url.port or 1)
    except ValueError:
        ok = False
    if not ok or not url.path.endswith("/6/"):
        raise argparse.ArgumentTypeError("expected an address like http://192.168.1.10/6/")
    return value


def _hours(value: str) -> float:
    hours = float(value)
    if not (math.isfinite(hours) and -12 <= hours <= 14):
        raise argparse.ArgumentTypeError("expected hours from UTC, from -12 to 14")
    return hours


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Give a PetKit device its Wi-Fi and petkit-local's address over Bluetooth, "
                    "without a browser. The Wi-Fi password is asked for, or read from $WIFI_PASS.",
        epilog="Exit status: 0 joined, 1 failed, 2 usage, 3 no (single) device found, 4 a device "
               "with no Wi-Fi setup, 5 no Bluetooth here, 6 settings taken but joining not seen.")
    ap.add_argument("--ssid", help="Wi-Fi network the device will join")
    ap.add_argument("--server", type=_server,
                    help="petkit-local's address as the DEVICE reaches it, ending in /6/, e.g. "
                         "http://192.168.1.10/6/. ESP32 models need port 80")
    ap.add_argument("--address", help="the device's Bluetooth address, if several are found")
    ap.add_argument("--name", default="Petkit", help="start of its Bluetooth name (%(default)s)")
    ap.add_argument("--tz", type=_hours, default=local_offset_hours(),
                    help="hours from UTC for its clock (this computer's: %(default)s)")
    ap.add_argument("--zone", default=local_zone_name(),
                    help="time zone name stored beside it (this computer's: '%(default)s')")
    ap.add_argument("--language", default="en_US", help="ESP32 models only (%(default)s)")
    ap.add_argument("--wait", type=int, default=300, help="seconds to look for it (%(default)s)")
    ap.add_argument("--scan-only", action="store_true", help="list devices and change nothing")
    args = ap.parse_args(argv)
    if not args.scan_only and not (args.ssid and args.server):
        ap.error("--ssid and --server are required")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    pwd = os.environ.get("WIFI_PASS", "")
    try:
        if not args.scan_only:
            if re.search(r"\.local\.?$", urlsplit(args.server).hostname or ""):
                _log("warning: most devices cannot resolve a .local name, use an IP address")
            if not pwd and sys.stdin.isatty():
                pwd = getpass.getpass(f"Wi-Fi password for {args.ssid}: ")
            if not pwd:
                _log("a Wi-Fi password is required: set WIFI_PASS, or run this in a terminal")
                return USAGE
        return asyncio.run(run(args, pwd))
    except KeyboardInterrupt:
        _log("stopped")
        return 130


if __name__ == "__main__":
    sys.exit(main())
