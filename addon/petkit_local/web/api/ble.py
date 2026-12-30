"""BLE accessories: pairing them, importing them, and writing to them.

Pairing lives here because it lives in the cloud, and we are the cloud — see the
comment over `ACCESSORY_ID_BASE` for why a form and not a discovery scan. The
delivery rules differ from a real device's on purpose: an accessory has no
heartbeat queue, so a command is either relayed by a parent that is on MQTT
right now, or refused.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

import aiohttp
from aiohttp import web

from petkit_local.ble_direct import supports_direct
from petkit_local.devices import firmware_check
from petkit_local.devices.ble import (
    BLE_TYPES, CLOUD_BINDING_ENDPOINTS, cloud_bindings, ctw3_secret_hex, normalize_mac,
    relay_blocker,
)
from petkit_local.ha.command_router import build_ble_command
from petkit_local.ha.commands import PROPERTY_SET_SUFFIX, Refused, make_mqtt_property_set
from petkit_local.ha.entities.ble import get_ble_entities
from petkit_local.http.cloud_fetch import CLOUD_TIMEOUT, CloudRefused, fetch_as_device
from petkit_local.patchers.esp32_ota import PATCHABLE_TYPES
from petkit_local.utils.coerce import to_int
from petkit_local.utils.dicts import dig_path
from petkit_local.web.api._common import _cloud_upstream, _json_body, _path_id
from petkit_local.web.api.devices import ModelChoiceRefused, model_view, parse_model_choice
from petkit_local.web.api.firmware import ACCOUNT_CHECKED_TYPES
from petkit_local.web.appkeys import (
    BLE_DIRECT, BLE_REGISTRY, BRIDGE, HA_PUBLISHER, HUB, REGISTRY,
)

if TYPE_CHECKING:
    from petkit_local.ble_direct import DirectReader
    from petkit_local.devices.ble import BLEDevice, BLERegistry
    from petkit_local.devices.registry import DeviceRegistry

log = logging.getLogger(__name__)


# --- BLE accessories ---------------------------------------------------------
# A K3 Pura Air spray or W5 fountain has no network identity: it is reached over BLE
# by a mains-powered neighbour that relays for it. The device does NOT discover
# accessories — it pulls a list from the cloud (`dev_ble_device`) and scans for
# exactly those MACs, and no firmware in any of the three we have examined has
# an endpoint for reporting a newly-found one upward. Pairing happens in
# PetKit's app, which is to say in the cloud; since we ARE the cloud, pairing
# has to be entered here. That is why this is a form and not a discovery scan.


#: Accessory ids are allocated from here up. Deliberately far above the 8-digit
#: ids PetKit issues real devices, so a generated one cannot be mistaken for a
#: real device id and cannot collide with one that registers later.
ACCESSORY_ID_BASE = 900001


def _next_accessory_id(reg: DeviceRegistry, ble: BLERegistry) -> int:
    """An unused id for a new accessory.

    The id is ours to choose. The firmware stores whatever we send in its relay
    list, but every report it sends back identifies the accessory by
    `{"mac", "type"}` — the id appears in no report format string in any of the
    three firmwares. So it is a handle for our side (it becomes the Home
    Assistant device identity and the MQTT topic), not something the user has
    to go and look up.
    """
    taken = {d.petkit_id for d in ble.all()} | {d.petkit_id for d in reg.all()}
    candidate = ACCESSORY_ID_BASE
    while candidate in taken:
        candidate += 1
    return candidate


def _ble_views(request: web.Request) -> list[dict[str, Any]]:
    """Every accessory as the panel shows it."""
    return [_ble_view(d, request.app[REGISTRY], request.app.get(BLE_DIRECT))
            for d in request.app[BLE_REGISTRY].all()]


def _ble_view(dev: BLEDevice, reg: DeviceRegistry | None = None,
              direct: DirectReader | None = None) -> dict[str, Any]:
    """One accessory as the panel shows it: identity, wire entry, and its state.

    Carries the same `entities` block a real device's detail does — resolved
    values included — because the panel renders an accessory as its own device
    panel and reuses the very same table and control renderers. Without it the
    accessory was three cells in its parent's card while its decoded state, its
    entities and its controls existed only in Home Assistant.

    The state document needs no adapter: an accessory's `value_path` is already
    `states.x`/`consumables.x` and `dev.state` has exactly those sections, so
    `dig_path` reads it directly. A button has no path and no value — it is an
    action, and `None` is the honest answer rather than the whole document.
    """
    entities = get_ble_entities(dev.ble_type)
    parent = reg.get(dev.link_with) if (reg and dev.link_with) else None
    blocker = relay_blocker(dev, parent)
    return {
        "petkit_id": dev.petkit_id,
        "ble_type": dev.ble_type,
        # The product name, generation included ("EverSweet Max 2"); the
        # codename's own name while the generation is unknown.
        "name": dev.model_name,
        "generation": dev.generation,
        # Read by the phone app when it syncs a CTW3's drinks; None until then.
        "firmware": dev.firmware,
        # What PetKit listed the last time somebody asked, and whether it can be
        # asked at all: only in the owner's account (`http/cloud_account.py`).
        "firmware_check": firmware_check.view(dev.firmware_listed, dev.firmware),
        "firmware_check_supported": dev.ble_type in ACCOUNT_CHECKED_TYPES,
        # The Model card, as a WiFi device's detail carries it; None for a
        # codename sold in one generation only.
        "modelInfo": _ble_model_view(dev),
        # Who relays for it. An accessory with no reachable parent is not
        # merely offline, it is unaddressable, and the panel says which.
        "parent_name": parent.model_name if parent else "",
        "parent_type": parent.device_type if parent else "",
        "parent_online": bool(parent and parent.online),
        "parent_mqtt": bool(parent and parent.mqtt_connected),
        # Whether "Read now" and the writes can work at all right now, and if
        # not, why — said on the row, instead of offering buttons that fail
        # (issue #99). The row is rebuilt on every hub event, which includes
        # the parent's MQTT connect and disconnect, so they come back by
        # themselves.
        "reachable": not blocker,
        "unreachable_reason": blocker,
        # A parent the ESP32 firmware job can put on the local broker: the
        # one fix for "talks HTTP" there is, so the row points at it.
        "parent_firmware_job": bool(parent and parent.device_type in PATCHABLE_TYPES),
        # The server's own Bluetooth (`ble_direct.py`): whether this kind can be
        # read that way, whether the owner asked for it, and how it is going.
        "direct_supported": supports_direct(dev),
        "direct": dev.direct,
        "direct_status": direct.status(dev).view() if direct and dev.direct else None,
        # A reading, and any frame at all. A fountain that answers its link-up
        # but has never reported is the case the second one exists for.
        "last_seen": dev.last_seen,
        "last_heard": dev.last_heard,
        # A K3: it has no relay session to read, and `last_seen` is when its
        # parent last reported it.
        "reports_via_parent": dev.reports_via_parent,
        "entities": [{
            "component": e.component, "key": e.key, "name": e.name,
            "value_path": e.value_path, "unit": e.unit, "device_class": e.device_class,
            "icon": e.icon, "options": e.options, "option_values": e.option_values,
            "readonly_options": e.readonly_options,
            "settable": e.is_settable,
            "entity_category": e.entity_category,
            "min": e.min_value, "max": e.max_value, "step": e.step,
            "value": dig_path(dev.state, e.value_path) if e.value_path else None,
        } for e in entities],
        "mac": dev.mac,
        "secret": dev.secret,
        "poll_every": dev.poll_every,
        "poll_seconds": dev.poll_seconds,
        "link_with": dev.link_with,
        "serial_number": dev.serial_number,
        "scan_type": dev.scan_type,
        # True when the `type` in the wire entry below is a working assumption
        # rather than a value anybody has captured. Surfaced because the person
        # who can settle it is the one whose fountain either pairs or does not.
        "scan_type_is_guessed": dev.scan_type_is_guessed,
        # Exactly what `dev_ble_device` will hand the parent, so a user can see
        # whether what they typed is what the device will be told to scan for.
        "wire_entry": dev.to_ble_list_entry(),
        "state": dev.state,
    }


def _ble_model_view(dev: BLEDevice) -> dict[str, Any] | None:
    """`web/api/devices.py::model_view` for an accessory (`BLEDevice.generation`)."""
    return model_view(dev.ble_type, dev.generation_choice, dev.generation_learned)


async def api_ble_model(request: web.Request) -> web.Response:
    """GET/POST which generation of its codename an accessory is.

    The accessory twin of `web/api/devices.py::api_model`, with the same body:
    `{"generation": 2}` for an EverSweet Max 2, `{"generation": null}` for
    "Automatic", which hands the name back to whatever was learned -- nothing,
    for a CTW3 today -- or to the codename's own name. Persisted in
    `ble_devices.json` with the rest of the accessory; nothing is sent to the
    accessory or its parent, neither of which has such a setting. Home
    Assistant's device model is re-announced at once.

    Answers the model view; 404 for no such accessory, 400 for a codename with
    one generation, or a value it does not have.
    """
    ble = request.app[BLE_REGISTRY]
    if ble is None:
        return web.json_response({"error": "no BLE registry"}, status=503)
    dev = ble.get(_path_id(request))
    if dev is None:
        return web.json_response({"error": "not found"}, status=404)
    view = _ble_model_view(dev)
    if view is None:
        return web.json_response(
            {"error": f"a {dev.model_name} comes in one model only"}, status=400)
    if request.method == "GET":
        return web.json_response(view)

    try:
        dev.generation_choice = parse_model_choice(dev.ble_type, await _json_body(request))
    except ModelChoiceRefused as e:
        return web.json_response({"error": str(e)}, status=400)
    ble.save()
    log.info("BLE %d: model set to %s by the owner", dev.petkit_id, dev.model_name)

    publisher = request.app.get(HA_PUBLISHER)
    if publisher is not None:
        await publisher.publish_ble_discovery(dev)
    return web.json_response({"ok": True, **_ble_model_view(dev)})


async def _send_k3_link(request: web.Request, parent_id: int, k3_id: int) -> str:
    """Tell a parent litter box which K3 it owns. Returns the transport used.

    A K3 is the one accessory NOT served through `dev_ble_device` — the relay
    list deliberately excludes it — so pairing one means writing `k3Id` on the
    parent instead. `autoRefresh` rides along on a link, and `k3Id: 0` unlinks.
    Both come from localkit's `PetkitPuraMax::link/unlink`, which is the only
    source for this; no capture of ours has ever contained a linked K3.

    Best-effort by design: the accessory is registered either way, because a
    parent that is asleep must not fail the pairing the user just entered. It
    picks the property up from `dev_device_info` on its next poll regardless.
    """
    reg = request.app[REGISTRY]
    bridge = request.app.get(BRIDGE)
    parent = reg.get(parent_id)
    if parent is None:
        return "no parent"

    params = {"k3Id": k3_id, "autoRefresh": 1} if k3_id else {"k3Id": 0}
    envelope = make_mqtt_property_set(params)
    if parent.mqtt_connected and bridge is not None and getattr(bridge, "_client", None):
        try:
            await bridge.publish_to_device(parent, PROPERTY_SET_SUFFIX, envelope)
            return "mqtt"
        except Exception as e:
            log.warning("panel: K3 link publish failed for device %d, queueing: %s", parent_id, e)
    envelope["_service_suffix"] = PROPERTY_SET_SUFFIX
    parent.command_queue.append(envelope)
    return "heartbeat-queue"


async def _nudge_relay_list(request: web.Request, parent_id: int) -> None:
    """Tell a parent to refetch `dev_ble_device` now, after its list changed.

    Without it a pairing takes effect on the parent's own schedule, and that
    schedule is `nextTick: 3600` — an hour in which the accessory is in the
    panel, in Home Assistant, and invisible to the device meant to scan for it.
    The poll meanwhile pushes `connect` for a MAC the parent has never been
    told about, which fails exactly like a wrong scan type does.

    Best effort: a parent that is off MQTT picks the change up on its next
    fetch, which is the behaviour we had for everything.
    """
    bridge = request.app.get(BRIDGE)
    reg = request.app[REGISTRY]
    parent = reg.get(parent_id) if parent_id else None
    if bridge is None or parent is None:
        return
    try:
        await bridge.publish_relay_update(parent)
    except Exception as exc:  # a refresh is a convenience, never a failure
        log.warning("Could not nudge parent %d to refresh its relay list: %s",
                    parent_id, exc)


async def api_ble_accessories(request: web.Request) -> web.Response:
    """List (GET) or pair/update (POST) a BLE accessory.

    POST body: `{ble_type, petkit_id, link_with, mac, secret, poll_seconds,
    serial_number, scan_type}`. The parent is told five things, named by the
    firmware's own parse logs in `ble_relay_network.c`: `id`, `mac`, `secret`,
    `type`, and `interval`, which this form does not set (`WIRE_INTERVAL`).
    `poll_seconds` stays here: it is how often we ask for a session.

    Answers `{"accessories": [...]}` either way, so the caller never has to
    re-fetch after a write.
    """
    ble = request.app[BLE_REGISTRY]
    reg = request.app[REGISTRY]
    if ble is None:
        return web.json_response({"error": "no BLE registry"}, status=503)

    if request.method == "POST":
        body = await _json_body(request)
        if not isinstance(body, dict):
            return web.json_response({"error": "expected an object"}, status=400)

        ble_type = str(body.get("ble_type", "")).lower().strip()
        if ble_type not in BLE_TYPES:
            return web.json_response(
                {"error": f"ble_type must be one of {', '.join(BLE_TYPES)}"}, status=400)

        petkit_id = to_int(body.get("petkit_id"), 0) or 0
        if petkit_id < 0:
            return web.json_response({"error": "petkit_id cannot be negative"}, status=400)
        if not petkit_id:
            petkit_id = _next_accessory_id(reg, ble)
        # An accessory shares the `petkit_{id}` HA identity and the
        # `petkit-local/{id}/state` topic with real devices, so a collision does
        # not merely confuse the panel — it makes two devices fight over one
        # Home Assistant entity set.
        if reg.get(petkit_id) is not None:
            return web.json_response(
                {"error": f"id {petkit_id} is already a real device"}, status=409)

        mac = normalize_mac(str(body.get("mac", "")))
        if not mac:
            return web.json_response(
                {"error": "mac must be 12 hex digits, e.g. AA:BB:CC:DD:EE:FF"}, status=400)
        clash = ble.get_by_mac(mac)
        if clash is not None and clash.petkit_id != petkit_id:
            return web.json_response(
                {"error": f"mac already paired to id {clash.petkit_id}"}, status=409)

        link_with = to_int(body.get("link_with"), 0) or 0
        if link_with and reg.get(link_with) is None:
            return web.json_response({"error": f"no device with id {link_with}"}, status=400)

        ble.register(
            ble_type=ble_type,
            petkit_id=petkit_id,
            mac=mac,
            secret=str(body.get("secret", "")),
            # Ours alone; the wire's `interval` is not the owner's to set
            # (`WIRE_INTERVAL`). 0 keeps what is stored, or the default.
            poll_seconds=max(to_int(body.get("poll_seconds"), 0) or 0, 0),
            link_with=link_with,
            serial_number=str(body.get("serial_number", "")),
            # Optional: overrides the `type` the parent is told to scan for.
            # Only the W5's is a captured value, so for the other fountains this
            # is the field that turns a guess into something a user can correct.
            scan_type=max(to_int(body.get("scan_type"), 0) or 0, 0),
        )
        await _announce_pairing(request, ble.get(petkit_id))

    return web.json_response({"accessories": _ble_views(request)})


async def _fetch_secret(request: web.Request, dev: BLEDevice) -> str:
    """Ask PetKit's account for this accessory's pairing secret, and keep it.

    One request as the parent, for the one thing the server's own Bluetooth
    cannot do without. Only ever on the owner's press: turning that Bluetooth
    on, or Read now. Nothing else of the pairing is touched.

    Returns:
        "" when a secret was stored, else why not, worded for the owner.
    """
    parent = request.app[REGISTRY].get(dev.link_with) if dev.link_with else None
    if parent is None:
        return "no device relays this accessory, so PetKit cannot be asked for its secret"
    try:
        async with aiohttp.ClientSession(timeout=CLOUD_TIMEOUT) as session:
            payload = await fetch_as_device(
                session, _cloud_upstream(request), parent, "dev_ble_device")
    except CloudRefused as e:
        return f"PetKit refused to give the pairing secret: {e}"
    except (aiohttp.ClientError, TimeoutError, OSError) as e:
        return f"PetKit could not be reached for the pairing secret: {e or type(e).__name__}"
    for fields in cloud_bindings("dev_ble_device", payload, parent.petkit_id):
        if fields["petkit_id"] == dev.petkit_id and ctw3_secret_hex(fields.get("secret")):
            dev.secret = fields["secret"]
            request.app[BLE_REGISTRY].save()
            log.info("BLE %d: pairing secret fetched from PetKit", dev.petkit_id)
            return ""
    return "PetKit's account does not list this accessory under the device relaying it"


async def _announce_pairing(request: web.Request, dev: BLEDevice | None) -> None:
    """Make a just-paired accessory real to Home Assistant and to its parent.

    Shared by hand-pairing and by cloud import so the two cannot drift: an
    accessory that reaches the registry through one path and not the other is
    the kind of difference nobody notices until a device is silent.
    """
    if dev is None:
        return

    # Publish immediately rather than waiting for the next HA reconnect:
    # an accessory that appears in the panel but not in HA reads as broken.
    publisher = request.app.get(HA_PUBLISHER)
    if publisher is not None:
        await publisher.publish_ble_discovery(dev)
        await publisher.publish_ble_state(dev)

    # A W5 is picked up from the relay list the parent already polls; a K3
    # is not in that list at all and has to be named on the parent.
    if dev.ble_type == "k3" and dev.link_with:
        await _send_k3_link(request, dev.link_with, dev.petkit_id)
    else:
        await _nudge_relay_list(request, dev.link_with)


async def api_ble_import(request: web.Request) -> web.Response:
    """Ask PetKit which accessories this device owns, and pair them here.

    POST body: `{device_id}`.

    One request out and one answer back, on a button — nothing runs in the
    background and nothing is staged. That is the whole design: the account is
    asked when somebody wants to know, not on a schedule of ours.

    Three endpoints are read, because a K3 is in none of the same places a
    fountain is: `dev_ble_device` lists the relayed accessories, and the spray's
    binding and parameters live in `dev_device_info` and `dev_k3_device_info`
    (issue #6, and the half of #17 that needs the account's `secret`).

    Answers `{imported, results, accessories}` where `results` names every
    accessory and what happened to it, refusals included — an import that
    quietly covers four of five is worse than one that says so.
    """
    ble = request.app[BLE_REGISTRY]
    reg = request.app[REGISTRY]
    if ble is None:
        return web.json_response({"error": "no BLE registry"}, status=503)

    body = await _json_body(request)
    if not isinstance(body, dict):
        return web.json_response({"error": "expected an object"}, status=400)

    device = reg.get(to_int(body.get("device_id"), 0) or 0)
    if device is None:
        return web.json_response({"error": "no such device"}, status=404)

    # `dev_k3_device_info` is a litter box's endpoint — PetKit answers 404 to a
    # feeder or a camera asking, and the firmware string behind it is
    # `t4/dev_k3_device_info`. Skipped rather than asked-and-reported, so the
    # answer for a device that can never have a spray is not a line of noise.
    endpoints = sorted(
        e for e in CLOUD_BINDING_ENDPOINTS
        if e != "dev_k3_device_info" or device.is_litter)

    results: list[dict[str, Any]] = []
    paired: list[Any] = []
    async with aiohttp.ClientSession(timeout=CLOUD_TIMEOUT) as session:
        for endpoint in endpoints:
            try:
                payload = await fetch_as_device(
                    session, _cloud_upstream(request), device, endpoint)
            except CloudRefused as e:
                # Not fatal on its own: one endpoint refusing must not cost the
                # others. A 404 is not even reported — confirmed against the
                # real cloud on a T5, PetKit answers 404 to
                # `dev_k3_device_info`, so that endpoint is a T4's (its firmware
                # string is `t4/dev_k3_device_info`) and its absence elsewhere
                # is normal rather than a problem somebody should read about.
                if e.status == 404:
                    log.debug("PetKit has no %s for a %s", endpoint, device.device_type)
                else:
                    results.append({"endpoint": endpoint, "outcome": str(e)})
                continue
            except asyncio.CancelledError:
                raise
            except Exception as e:
                return web.json_response(
                    {"error": f"could not reach PetKit: {e}"}, status=502)

            for fields in cloud_bindings(endpoint, payload, device.petkit_id):
                if reg.get(fields["petkit_id"]) is not None:
                    results.append({"petkit_id": fields["petkit_id"],
                                    "outcome": "that id is already a real device"})
                    continue
                dev, outcome = ble.apply_cloud_binding(fields)
                results.append({"petkit_id": fields["petkit_id"],
                                "ble_type": fields.get("ble_type"),
                                "mac": fields.get("mac"), "outcome": outcome})
                if dev is not None and outcome != "unchanged":
                    paired.append(dev)

    for dev in paired:
        await _announce_pairing(request, dev)

    return web.json_response({
        "imported": len(paired),
        "results": results,
        "accessories": _ble_views(request),
    })


def _ble_entity_value(entity: Any, payload: str) -> int | None:
    """A panel control's payload as the integer an accessory frame carries.

    Same three shapes Home Assistant sends — ON/OFF, a select label, a decimal
    — because `controlRow` in the panel emits exactly what the HA entity would.
    None for anything else: a write to a fountain is not worth guessing at.

    A button carries no value; 0 stands in for one, and the command it builds
    never reads it.
    """
    text = payload.strip()
    if entity.component == "button":
        return 0
    if entity.component == "switch":
        upper = text.upper()
        if upper in ("ON", "1", "TRUE"):
            return 1
        if upper in ("OFF", "0", "FALSE"):
            return 0
        return None
    if entity.component == "select":
        options = list(entity.options or [])
        if text in options:
            values = entity.option_values or list(range(len(options)))
            # Twin of `ha/command_router.py::ble_command_value` — `option_values`
            # may be strings (the W7H's voice language) and an accessory frame
            # carries a byte, so this coerces rather than casting.
            return to_int(values[options.index(text)], None)
        return None
    return to_int(text, None)


async def api_ble_command(request: web.Request) -> web.Response:
    """Set one entity on a BLE accessory, from the panel.

    The accessory twin of `api_send_command`, and it has to be a twin rather
    than a branch: the delivery rules are different in a way that matters.

    There is no `transport` here. A real device that is off MQTT still has a
    heartbeat queue to hold a command until it polls; an accessory has neither
    — it is reachable only while its parent is on MQTT, because the command is
    a `thing/service/ble` publish to that parent. So the honest answers are
    "sent" or "cannot reach it", and queueing into nothing is not one of them.

    Returns 400 with the reason when the write is refused — both CTW3 frames
    restate every field they carry, so a setting cannot be changed before the
    accessory has reported the rest of them.
    """
    ble = request.app[BLE_REGISTRY]
    reg = request.app[REGISTRY]
    bridge = request.app.get(BRIDGE)
    hub = request.app[HUB]

    ble_id = to_int(request.match_info.get("id"), 0) or 0
    dev = ble.get(ble_id)
    if dev is None:
        return web.json_response({"error": "not found"}, status=404)

    body = await _json_body(request)

    entity_key = body.get("entity")
    entity = next((e for e in get_ble_entities(dev.ble_type) if e.key == entity_key), None)
    if entity is None:
        return web.json_response({"error": f"unknown entity {entity_key}"}, status=400)

    value = _ble_entity_value(entity, str(body.get("value", "")))
    if value is None:
        return web.json_response(
            {"error": f"unusable value for {entity.key}"}, status=400)

    parent = reg.get(dev.link_with) if dev.link_with else None
    blocker = relay_blocker(dev, parent)
    if blocker:
        return web.json_response({"error": blocker}, status=409)
    if bridge is None or not getattr(bridge, "_client", None):
        return web.json_response({"error": "MQTT bridge is not running"}, status=409)

    try:
        cmd, payload = build_ble_command(dev, entity, value)
    except Refused as exc:
        return web.json_response({"error": str(exc)}, status=400)

    if not await bridge.publish_ble_command(parent, dev, cmd, payload):
        return web.json_response({"error": "nothing was sent"}, status=502)

    # Optimistic, exactly as the HA path is: the accessory acknowledges the
    # write, but only its next status proves it, and that is a poll away. A
    # button has no state and no `value_path` to file one under.
    if entity.value_path:
        dev.state.setdefault("states", {})[entity.value_path.split(".")[-1]] = value
    ble.mark_dirty()
    hub.record_command(ble_id, "ble", f"{entity.key}={value} (cmd {cmd})")
    return web.json_response({"ok": True, "delivered": "ble", "entity": entity.key,
                              "cmd": cmd, "via": parent.petkit_id})


async def api_ble_poll(request: web.Request) -> web.Response:
    """Ask an accessory's parent to fetch a reading now.

    The one action a BLE accessory has, and it is not the accessory's: nothing
    in the CTW3 protocol is shaped like "do X now" — its four writes are all
    settings. What IS worth a button is the relay itself, because an accessory
    speaks only when its parent is told to open a session, and otherwise that
    happens on a timer up to `interval` seconds away. When the scan type is a
    guess, "has it ever answered" is the only question, and waiting four
    minutes to ask it is not a workflow.

    An accessory switched to the server's own Bluetooth is read over that
    instead, parent or no parent; the answer comes when the radio is done, so
    this only says it was asked.
    """
    ble = request.app[BLE_REGISTRY]
    reg = request.app[REGISTRY]
    bridge = request.app.get(BRIDGE)
    hub = request.app[HUB]

    dev = ble.get(to_int(request.match_info.get("id"), 0) or 0)
    if dev is None:
        return web.json_response({"error": "not found"}, status=404)
    if dev.reports_via_parent:
        # Before any transport check: no parent and no transport would make
        # this one work. A `connect` for a K3 asks the parent to scan for a
        # device it was never told to relay.
        return web.json_response(
            {"error": f"a {dev.model_name} has nothing to read on its own: "
                      f"it reports inside its parent's state, on the parent's schedule"},
            status=409)
    direct = request.app.get(BLE_DIRECT)
    if dev.direct and direct is not None:
        if (ctw3_secret_hex(dev.secret) is None
                or direct.status(dev).error_code == "secret_refused"):
            problem = await _fetch_secret(request, dev)
            if problem:
                return web.json_response({"error": problem}, status=502)
        direct.request(dev)
        hub.record_command(dev.petkit_id, "ble", "read now (server Bluetooth)")
        return web.json_response({"ok": True, "via": "bluetooth"})
    parent = reg.get(dev.link_with) if dev.link_with else None
    blocker = relay_blocker(dev, parent)
    if blocker:
        return web.json_response({"error": blocker}, status=409)
    if bridge is None or not getattr(bridge, "_client", None):
        return web.json_response({"error": "MQTT bridge is not running"}, status=409)

    if not await bridge.request_ble_reading(parent, dev):
        return web.json_response({"error": "nothing was sent"}, status=502)
    hub.record_command(dev.petkit_id, "ble", "read now")
    return web.json_response({"ok": True, "via": parent.petkit_id})


def _ble_edits(dev: BLEDevice, body: dict[str, Any], reg: DeviceRegistry,
               ble: BLERegistry) -> dict[str, Any]:
    """The fields `body` changes on `dev`, checked.

    A key left out is left alone, and so is an empty `secret`: the form never
    fills that box, so empty means "not touched". Everywhere else empty is a
    value: 0 gives `poll_seconds` and `scan_type` back to their default, and an
    empty `serial_number` clears it.

    Raises:
        ValueError: a value that cannot be stored, worded for the owner.
    """
    wanted: dict[str, Any] = {}
    if "mac" in body:
        wanted["mac"] = normalize_mac(str(body["mac"]))
        if not wanted["mac"]:
            raise ValueError("mac must be 12 hex digits, e.g. AA:BB:CC:DD:EE:FF")
        clash = ble.get_by_mac(wanted["mac"])
        if clash is not None and clash is not dev:
            raise ValueError(f"mac already paired to id {clash.petkit_id}")
    if "link_with" in body:
        wanted["link_with"] = to_int(body["link_with"], 0) or 0
        if reg.get(wanted["link_with"]) is None:
            raise ValueError(f"no device with id {body['link_with']}")
    if body.get("secret"):
        wanted["secret"] = str(body["secret"])
    if "serial_number" in body:
        wanted["serial_number"] = str(body["serial_number"] or "").strip()
    for key, label in (("poll_seconds", "poll interval"), ("scan_type", "scan type")):
        if key in body:
            value = to_int(body[key], None)
            if value is None or value < 0:
                raise ValueError(f"{label} must be a whole number, 0 for the default")
            wanted[key] = value
    if "direct" in body:
        if type(body["direct"]) is not bool:
            raise ValueError("direct must be true or false")
        if body["direct"] and not supports_direct(dev):
            raise ValueError(f"a {dev.model_name} cannot be read over the server's Bluetooth")
        wanted["direct"] = body["direct"]
    return {k: v for k, v in wanted.items() if getattr(dev, k) != v}


#: The edits a parent has to hear about: what its relay list carries, and
#: which parent carries it. The name and the pace are ours alone.
_RELAYED_FIELDS = frozenset({"mac", "secret", "scan_type", "link_with"})


async def api_ble_edit(request: web.Request) -> web.Response:
    """Change a paired accessory: who relays it, and how it is reached and read.

    POST body: any of `{link_with, mac, secret, serial_number, poll_seconds,
    scan_type, direct}` (`_ble_edits`). Not its model, which decides its entities, nor
    its id, which is its Home Assistant identity: those take a new pairing.

    Nothing is changed unless every value is good. Answers the same
    `{"accessories": [...]}` as pairing does, and `secret_error` when the
    server's Bluetooth was turned on for an accessory whose pairing secret is
    not held and could not be fetched.
    """
    ble = request.app[BLE_REGISTRY]
    reg = request.app[REGISTRY]
    if ble is None:
        return web.json_response({"error": "no BLE registry"}, status=503)
    dev = ble.get(_path_id(request))
    if dev is None:
        return web.json_response({"error": "not found"}, status=404)
    body = await _json_body(request)
    if not isinstance(body, dict):
        return web.json_response({"error": "expected an object"}, status=400)
    try:
        edits = _ble_edits(dev, body, reg, ble)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)

    secret_error = ""
    if edits:
        old_parent = dev.link_with
        for key, value in edits.items():
            setattr(dev, key, value)
        ble.save()
        log.info("BLE %d: %s changed by the owner", dev.petkit_id, ", ".join(sorted(edits)))
        if edits.get("direct") and ctw3_secret_hex(dev.secret) is None:
            secret_error = await _fetch_secret(request, dev)
        direct = request.app.get(BLE_DIRECT)
        if direct is not None and dev.direct and {"direct", "mac", "secret"} & edits.keys():
            # Tried at once: the owner is waiting to see whether it works.
            direct.request(dev)
        if "link_with" in edits and old_parent:
            # The parent it leaves goes on scanning for it until it is told.
            if dev.ble_type == "k3":
                await _send_k3_link(request, old_parent, 0)
            else:
                await _nudge_relay_list(request, old_parent)
        if _RELAYED_FIELDS & edits.keys():
            await _announce_pairing(request, dev)
        else:
            publisher = request.app.get(HA_PUBLISHER)
            if publisher is not None:
                await publisher.publish_ble_discovery(dev)
    return web.json_response({"accessories": _ble_views(request),
                              **({"secret_error": secret_error} if secret_error else {})})


async def api_ble_delete(request: web.Request) -> web.Response:
    """Unpair an accessory.

    The parent simply stops being told to scan for it on its next
    `dev_ble_device`; there is no revoke command. Its Home Assistant entities
    are left behind — nothing here publishes an empty discovery payload — so
    the answer says so rather than letting the user think HA has been tidied.
    """
    ble = request.app[BLE_REGISTRY]
    if ble is None:
        return web.json_response({"error": "no BLE registry"}, status=503)
    did = _path_id(request)
    dev = ble.get(did)
    was_k3 = dev is not None and dev.ble_type == "k3"
    parent_id = dev.link_with if dev is not None else 0
    if not ble.remove(did):
        return web.json_response({"error": "not found"}, status=404)
    if was_k3 and parent_id:
        await _send_k3_link(request, parent_id, 0)
    elif parent_id:
        # Unpairing is the same event from the parent's side: its list is one
        # shorter, and until it refetches it keeps scanning for a MAC we have
        # stopped serving.
        await _nudge_relay_list(request, parent_id)
    return web.json_response({
        "ok": True,
        "accessories": _ble_views(request),
        "note": "Home Assistant keeps the entities until you delete the device there.",
    })
