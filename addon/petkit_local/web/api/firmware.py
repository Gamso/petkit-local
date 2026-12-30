"""Firmware: is there a newer one, and the ESP32 card that flashes one.

`api_firmware_check` is for every model: it asks PetKit what it lists for the
device and installs nothing. `api_accessory_firmware_check` does the same for a
Bluetooth fountain, in the owner's PetKit account. The rest is the ESP32 firmware card: fetch a
release, flash it, roll it back.

`patchers/esp32_ota.py` holds the store and the job; this is the panel's way in.
Every action is a button: `check` and `fetch` are the calls to PetKit (signed
as the device, like every other `http/cloud_fetch.py` request), and `flash` /
`rollback` only arm a job — and close the MQTT session of a device that has
one, since the job reaches it over HTTP only. The device does the rest the
next time it asks `dev_ota_check`, and reports back through
`http/handlers/ota.py`. Progress is
narrated on the hub as `patcher` events prefixed `[esp32fw]`, which the
Patchers tab follows the way it follows a Linux patcher's run.
"""
from __future__ import annotations

import asyncio
import logging
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

import aiohttp
from aiohttp import web

from petkit_local.devices import firmware_check
from petkit_local.http.cloud_fetch import (
    FIRMWARE_TIMEOUT, CloudRefused, download_firmware_module, fetch_firmware_listing,
    fetch_newer_firmware,
)
from petkit_local.http.dns import UpstreamResolver
from petkit_local.http.handlers.iot_device_info import self_mqtt_host
from petkit_local.http.proxy import resolve_upstream
from petkit_local.mqtt.broker import drop_device_session
from petkit_local.patchers import esp32_ota
from petkit_local.patchers.firmware import FirmwareImageError
from petkit_local.web.api._common import _device_or_404, _json_body, _path_id
from petkit_local.web.appkeys import (
    BLE_REGISTRY, CFG, HUB, LIVE_CONFIG, MQTT_BROKER, PETKIT_ACCOUNT, REGISTRY,
)

log = logging.getLogger(__name__)

#: One fetch per device at a time: two would download the same release twice
#: and race over its files.
_FETCH_LOCKS: dict[int, asyncio.Lock] = {}

#: The panel waits on a check, so it gives up long before a download would.
CHECK_TIMEOUT = aiohttp.ClientTimeout(total=20)

#: The accessories whose firmware PetKit's app asks about in a way we have read.
ACCOUNT_CHECKED_TYPES = frozenset({"ctw3"})

_ACTIONS = ("fetch", "flash", "rollback", "cancel")


def _data_dir(request: web.Request) -> str:
    return request.app[CFG].get("data_dir", "/data")


async def api_firmware_status(request: web.Request) -> web.Response:
    """What the firmware card shows for one device.

    `supported` is False for every model the CA swap is not offered for, with
    nothing else; the card is not drawn for those.
    """
    d = _device_or_404(request)
    if d.device_type.lower() not in esp32_ota.PATCHABLE_TYPES:
        return web.json_response({"supported": False})
    data_dir = _data_dir(request)
    state = esp32_ota.firmware_state(d)
    release = (esp32_ota.load_release(data_dir, d.device_type, state["release"])
               if state.get("release") else None)
    return web.json_response({
        "supported": True,
        "firmware": d.firmware,
        "release": release.summary() if release else None,
        "running": state.get("running", ""),
        "job": esp32_ota.active_job(d),
        "last_result": state.get("last_result"),
        "mqtt_connected": d.mqtt_connected,
        "ca_sha256": esp32_ota.ca_fingerprint(data_dir),
        "broker": await _broker_status(request, d),
    })


async def _broker_status(request: web.Request, d: Any) -> dict[str, Any]:
    """The DNS record a patched device needs, and whether it is in place.

    The device dials `<productKey>.iot-as-mqtt.eu-central-1.aliyuncs.com` on
    443 whatever address it is handed, and every patched device is handed the
    same key, so that one name (`esp32_ota.PATCHED_BROKER_NAME`) has to point
    here. Resolved with this add-on's own resolver, which on most networks is
    the one the device asks too. Aliyun answers every name under that domain,
    so "resolves" alone proves nothing: it has to resolve to `host`.
    """
    name = esp32_ota.PATCHED_BROKER_NAME
    return {
        "name": name,
        "host": self_mqtt_host(request.app[CFG]),
        "resolves_to": await resolve(name),
        "in_use": esp32_ota.uses_local_broker(d),
    }


async def resolve(name: str) -> list[str]:
    """Every IPv4 address `name` resolves to, or [] — within two seconds."""
    try:
        infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
            name, 443, family=socket.AF_INET, type=socket.SOCK_STREAM), 2)
    except (OSError, asyncio.TimeoutError):
        return []
    return sorted({info[4][0] for info in infos})


async def _refuse_if_upstream_is_self(app: web.Application, upstream: str, dns: str) -> None:
    """Fail early, and say why, if PetKit's name points back at this add-on.

    A LAN that redirects PetKit's names here answers OUR lookup with this host
    too, so the fetch would dial ourselves on 443 — the MQTT port, not an HTTP
    API — and return an opaque connect error with no hint of the cause. Caught
    here, it becomes one line that says exactly what to change.

    Only meaningful when the fetch will use the system resolver (`dns` empty):
    with a resolver set, that resolver is the one doing the lookup, and asking
    the system one instead would answer for a different name than the fetch sees.
    Refuses only when EVERY address is ours — a name that also resolves
    elsewhere is reachable and left alone.
    """
    if dns:
        return
    host = urlparse(upstream).hostname
    if not host:
        return
    self_host = self_mqtt_host(app[CFG])
    ours = set(await resolve(self_host))
    if self_host:
        ours.add(self_host)
    theirs = set(await resolve(host))
    if theirs and theirs <= ours:
        raise CloudRefused(
            f"{host} resolves to this add-on ({', '.join(sorted(theirs))}), so the "
            "fetch would reach itself instead of PetKit. Your DNS points PetKit's "
            "names here; set 'DNS for upstream lookups' in Setup to a public resolver "
            "(e.g. 1.1.1.1) and try again.")


@asynccontextmanager
async def _petkit(app: web.Application,
                  timeout: aiohttp.ClientTimeout) -> AsyncIterator[tuple[Any, str]]:
    """A session to PetKit, and the upstream to use with it.

    Upstream and resolver are proxy mode's (`live_config`), as for every cloud
    fetch: a LAN that points PetKit's names here needs the same DNS override.

    Raises:
        CloudRefused: PetKit's name leads back to this add-on.
    """
    live = app.get(LIVE_CONFIG) or {}
    dns = live.get("proxy_dns", "")
    upstream = resolve_upstream(live.get("proxy_upstream", ""))
    await _refuse_if_upstream_is_self(app, upstream, dns)
    async with _http(dns, timeout) as session:
        yield session, upstream


def _http(dns: str, timeout: aiohttp.ClientTimeout) -> aiohttp.ClientSession:
    connector = aiohttp.TCPConnector(resolver=UpstreamResolver(dns)) if dns else None
    return aiohttp.ClientSession(timeout=timeout, connector=connector)


def waits_for_device(d: Any) -> bool:
    """Whether PetKit cannot be asked yet: the device has not said its own words."""
    return (firmware_check.question(d.config, d.firmware) is None
            and d.device_type.lower() not in esp32_ota.PATCHABLE_TYPES)


async def api_firmware_check(request: web.Request) -> web.Response:
    """Ask PetKit whether it has a newer firmware for this device, and keep the answer.

    In the device's own words when it has asked since it runs this firmware:
    then an empty answer means nothing newer, so the installed version is what
    gets kept. Before that, an ESP32 can still be asked for its model's whole
    listing; for any other model there is no question to send yet.

    Nothing is downloaded or offered to the device. A failure leaves the
    previous answer in place.

    Returns:
        `{"ok": True, "firmware", "check": firmware_check.view(...)}`, or 502
        with `error` when PetKit refused or was not reached, 409 when
        the device has yet to ask (`waits_for_device`).
    """
    d = _device_or_404(request)
    if waits_for_device(d):
        return web.json_response(
            {"error": "Not yet: this device has to look for an update itself first. "
                      "It does so when it restarts"},
            status=409)
    question = firmware_check.question(d.config, d.firmware)
    try:
        async with _petkit(request.app, CHECK_TIMEOUT) as (session, upstream):
            listing = (await fetch_newer_firmware(session, upstream, d, question) if question
                       else await fetch_firmware_listing(session, upstream, d))
    except CloudRefused as e:
        return web.json_response({"error": str(e)}, status=502)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
        log.warning("Firmware check for %d failed: %s", d.petkit_id, e or type(e).__name__)
        return web.json_response({"error": "PetKit could not be reached"}, status=502)
    listed = listing.get("version") if listing.get("details") else d.firmware
    if not firmware_check.record(d.config, listed):
        return web.json_response({"error": "PetKit's answer names no usable version"}, status=502)
    request.app[REGISTRY].save()
    return web.json_response({"ok": True, "firmware": d.firmware,
                              "check": firmware_check.view(d.config, d.firmware)})


async def api_accessory_firmware_check(request: web.Request) -> web.Response:
    """The same question for a Bluetooth fountain, in the owner's PetKit account.

    PetKit's app sends the two version bytes the fountain gave it, and takes an
    update to exist when the reply has a `file` (`http/cloud_account.py`). No
    file means nothing newer, so the installed version is what gets kept.

    Returns:
        As `api_firmware_check`. 400 when the model is not one PetKit is asked
        about here, or its version has not been read yet.
    """
    ble = request.app[BLE_REGISTRY]
    dev = ble.get(_path_id(request)) if ble is not None else None
    if dev is None:
        return web.json_response({"error": "unknown accessory"}, status=404)
    if dev.ble_type not in ACCOUNT_CHECKED_TYPES:
        return web.json_response(
            {"error": "how PetKit is asked about this model is not known"}, status=400)
    installed = dev.firmware
    if installed is None:
        return web.json_response(
            {"error": "its installed version is not known yet: read the fountain first"},
            status=400)
    dns = (request.app.get(LIVE_CONFIG) or {}).get("proxy_dns", "")

    async def check_host(url: str) -> None:
        await _refuse_if_upstream_is_self(request.app, url, dns)

    hardware = str(dev.version["hardware"])
    try:
        async with _http(dns, CHECK_TIMEOUT) as session:
            result = await request.app[PETKIT_ACCOUNT].ask(
                session, f"{dev.ble_type}/upgradeCheck",
                {"id": str(dev.petkit_id), "hardware": hardware,
                 "firmware": str(dev.version["firmware"])},
                check_host=check_host)
    except CloudRefused as e:
        return web.json_response({"error": str(e)}, status=502)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
        log.warning("Firmware check for accessory %d failed: %s", dev.petkit_id,
                    e or type(e).__name__)
        return web.json_response({"error": "PetKit could not be reached"}, status=502)
    listed: Any = installed
    if isinstance(result, dict) and result.get("file"):
        version = result.get("version")
        # Its own byte only; the hardware's is the one the fountain gave.
        listed = f"{hardware}.{version}" if isinstance(version, (int, str)) else None
    if not firmware_check.record(dev.firmware_listed, listed):
        return web.json_response({"error": "PetKit's answer names no usable version"}, status=502)
    ble.save()
    return web.json_response({"ok": True, "firmware": installed,
                              "check": firmware_check.view(dev.firmware_listed, installed)})


async def api_firmware_action(request: web.Request) -> web.Response:
    """`{"action": "fetch" | "flash" | "rollback" | "cancel"}` for one device.

    `fetch` answers at once and runs in the background, narrated on the hub;
    the others take effect before they answer.
    """
    d = _device_or_404(request)
    if d.device_type.lower() not in esp32_ota.PATCHABLE_TYPES:
        return web.json_response(
            {"error": f"firmware patching is not offered for a {d.device_type.upper()}"},
            status=400)
    body = await _json_body(request)
    action = body.get("action")
    if action not in _ACTIONS:
        return web.json_response({"error": f"unknown action {action!r}"}, status=400)

    reg = request.app[REGISTRY]
    hub = request.app[HUB]
    did = d.petkit_id

    def say(line: str) -> None:
        hub.publish("patcher", did, f"[esp32fw] {line}")

    if action == "fetch":
        from petkit_local.web.panel import _spawn_background  # noqa: PLC0415 - see patchers.py

        _spawn_background(request.app, _fetch(request.app, d, say),
                          name=f"esp32fw-fetch-{did}")
        say("fetch started")
        return web.json_response({"ok": True, "action": action})

    if action == "cancel":
        had = esp32_ota.disarm(d)
        reg.save()
        say("job cancelled" if had else "no job was armed")
        return web.json_response({"ok": True, "action": action})

    state = esp32_ota.firmware_state(d)
    release = (esp32_ota.load_release(_data_dir(request), d.device_type, state["release"])
               if state.get("release") else None)
    if release is None:
        return web.json_response(
            {"error": "no firmware stored for this device — fetch it first"}, status=400)
    target = esp32_ota.PATCHED if action == "flash" else esp32_ota.STOCK
    esp32_ota.arm(d, release, target)
    reg.save()
    # A device on MQTT has stopped polling the heartbeat the nudge is queued
    # on. Closed here and refused until the job ends (`held_on_http`), it
    # falls back to it.
    broker = request.app.get(MQTT_BROKER)
    if d.mqtt_connected and broker is not None and await drop_device_session(
            broker, d.mqtt_product_key, d.mqtt_device_name):
        where = ("its MQTT session was closed, so it returns to the heartbeat and is "
                 "told there; power-cycling it also starts it")
    elif d.mqtt_connected:
        where = "it takes MQTT now, so power-cycle it to start"
    else:
        where = "it is told on its next heartbeat; power-cycling it also starts it"
    say(f"armed: {target} {release.version} — {where}")
    return web.json_response({"ok": True, "action": action, "target": target})


async def _fetch(app: web.Application, device: Any, say) -> None:
    """Download this model's firmware from PetKit, patch it and store both.

    The CA is minted, and the image patched, off the event loop: RSA keygen
    and a 1.4 MB rewrite are not things a WebSocket should wait behind.
    """
    lock = _FETCH_LOCKS.setdefault(device.petkit_id, asyncio.Lock())
    if lock.locked():
        say("a fetch is already running for this device")
        return
    async with lock:
        try:
            release = await _download_and_store(app, device, say)
        except asyncio.CancelledError:
            say("fetch cancelled (shutting down)")
            raise
        except (CloudRefused, FirmwareImageError) as e:
            say(f"fetch FAILED: {e}")
            return
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            say(f"fetch FAILED: PetKit could not be reached ({e or type(e).__name__})")
            return
        except Exception as e:
            log.exception("ESP32 firmware fetch failed for %d", device.petkit_id)
            say(f"fetch FAILED: {e}")
            return
        esp32_ota.set_release(device, release)
        app[REGISTRY].save()
        patched = next(m for m in release.summary()["modules"]
                       if m["module"] == esp32_ota.CA_MODULE)
        say(f"done: {release.version} stored, stock and patched "
            f"(patched {esp32_ota.CA_MODULE} md5 {patched['patched_md5']})")


async def _download_and_store(app: web.Application, device: Any, say) -> esp32_ota.Release:
    """The network half of `_fetch`, then the CPU half on a worker thread."""
    async with _petkit(app, FIRMWARE_TIMEOUT) as (session, upstream):
        say("asking PetKit for this model's current firmware...")
        listing = await fetch_firmware_listing(session, upstream, device)
        manifest = esp32_ota.validate_manifest(listing)
        say(f"PetKit lists {manifest['version']} (the device runs "
            f"{device.firmware or 'an unknown version'}): "
            + ", ".join(d["module"] for d in manifest["details"]))
        modules: dict[str, bytes] = {}
        for d in manifest["details"]:
            file = d["file"]
            say(f"downloading {d['module']} ({file['size']} bytes)...")
            modules[d["module"]] = await download_firmware_module(
                session, file["url"], size=file["size"], digest=file["digest"])
    say("verifying and patching...")
    return await asyncio.to_thread(
        esp32_ota.save_release, app[CFG].get("data_dir", "/data"),
        device.device_type, manifest, modules)

