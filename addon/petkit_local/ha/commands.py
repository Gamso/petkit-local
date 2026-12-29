"""Translate HA entity commands into device commands.

Routing is driven by the entity definition (its `component` and `value_path`),
not by parsing an opaque payload. Every command that should reach the device
returns ``(service_suffix, mqtt_envelope)`` — the caller publishes it to
``/sys/{pk}/{dn}/thing/service/{suffix}`` (or falls back to the heartbeat queue
if the MQTT bridge is down). This matches the reference localkit stack, which
delivers ALL real-time control over MQTT `thing/service/*` topics, not heartbeat.

- **button**  -> a named action (litter start/end, feed, …).
- **switch/number/select** -> a settings write via `property.set`, with an
  optimistic local update so the HA entity reflects it immediately. The
  exception is an `ACTION_SWITCHES` entry, whose ON and OFF are two services.
- **text** (schedules) -> raw JSON written to device config, served by
  dev_schedule_get / dev_feed_get.

Action codes and envelopes are cross-checked against pypetkitapi `LBCommand`
and localkit `ServiceStart/End/FeedRealtime/PropertySet`.
"""
from __future__ import annotations

import json
import logging
import math
import time
from typing import Any

from petkit_local import ptz
from petkit_local.devices.base import Device, Refused, encode_multi_range
from petkit_local.devices.defaults import multi_config_ranges
from petkit_local.devices.state_parsers import record_consumable_reset
from petkit_local.events import codes
from petkit_local.ha.compact_feed import is_dual, looks_like_json, parse_compact_feed
from petkit_local.ha.discovery import EntityDef
from petkit_local.utils.coerce import to_bool, to_float, to_int
from petkit_local.utils.const import DEVICE_TYPES_FEEDER_DUAL, DEVICE_TYPES_FEEDER_NEXT_GEN
from petkit_local.http.handlers.feed import feed_push
from petkit_local.utils.timeutil import local_day_start

log = logging.getLogger(__name__)

# What every routed command looks like: the thing/service topic suffix to
# publish under, and the Aliyun envelope to publish there.
Command = tuple[str, dict[str, Any] | str]


PROPERTY_SET_SUFFIX = "property/set"

# Media capability toggles (ha/entities/switches.py::CAPABILITY_SWITCHES) route
# here instead of the generic settings.<field> path below: they don't push
# anything to the device — the STS response (dev_oss_sts_info_new_v2) is the
# control point, and the device picks the change up on its next poll.
CAPABILITY_VALUE_PREFIX = "capabilities."

# The facial-recognition switch (ha/entities/switches.py::AI_SWITCHES): stored
# here, nothing pushed. The device learns it at its next `dev_discern_pic`.
AI_VALUE_PREFIX = "ai."

# Controls that exist only here. `local.<field>` is stored in
# `device.config["local"]` and NEVER sent anywhere: the per-hopper portion
# counts a dual-hopper feed reads are our intent, not a device setting.
#
# The distinction is load-bearing rather than tidy. `payloads.to_device_info`
# serves `config["settings"]` straight back to the device, so a value parked
# there is not a local default — it is pushed to hardware as a setting the
# feeder never had and cannot be talked out of.
LOCAL_VALUE_PREFIX = "local."

# Do-not-disturb windows (`*MultiRange`) edited from HA as text. The value lives
# in `config["multi_config"]`, the store `dev_multi_config` is served from (see
# `devices/defaults.py::multi_config_ranges`), not in settings, and it is pushed
# with `property.set` in the JSON-string shape every range field takes.
MULTI_RANGE_VALUE_PREFIX = "multi_config."

#: Minutes in a day. A range runs 0..1440 inclusive; 1440 is the end of the day.
DAY_MINUTES = 24 * 60

# `surplusControl` value -> the `surplusStandard` level it pairs with, from a
# live D4SH capture of the app's own writes (2026-08-08). `0` (off) has no
# entry: the app left `surplusStandard` untouched when switching off.
SURPLUS_CONTROL_TO_STANDARD = {30: 1, 60: 2, 80: 3}

#: Starting values for the `local.` controls, so their entities render a number
#: instead of "unknown" before anyone touches them. Both are 1 because that is
#: what PetKit's app sends for its own default manual feed on a Dual-Hopper,
#: captured through proxy mode in issue #2 as
#: `{"amount1": 1, "amount2": 1, "id": "r_20260801_72849_72849-1"}`.
#:
#: `feedScheduleActive` is the pause on a feeder's recurring meals
#: (`Device.feed_schedule_active`). It is local for the same reason: the
#: firmware has no "schedule enabled" field, so parked in settings it would be
#: served to the device as one.
LOCAL_DEFAULTS: dict[str, Any] = {"feedAmount1": 1, "feedAmount2": 1,
                                  "feedScheduleActive": True}

#: The switch that pauses the feeding plan without deleting it.
FEED_SCHEDULE_SWITCH = "feeding_schedule_active"


def _envelope(method: str, params: dict, ms_id: bool = False) -> dict[str, Any]:
    """Wrap `params` in the Aliyun IoT service envelope.

    Args:
        ms_id: Use a millisecond timestamp as the message id instead of a
            second one. Only litter `start` does this, matching localkit —
            two starts within the same second would otherwise share an id.

    Returns:
        ``{"method": ..., "id": "<epoch>", "params": {...},
        "version": "1.0.0"}``.
    """
    # Aliyun's `id` is a decimal string, and every id the real cloud sends stays
    # within SIGNED int32 — observed 47214543 to 2144539517, always < 2**31,
    # never the 2**31..2**32-1 half. A raw millisecond timestamp (~1.79e12)
    # overshoots, so wrap it into that same signed-int32 range rather than into
    # full uint32: if the firmware parses `id` with a signed atoi, a value above
    # 2**31 would read negative, which the cloud is never seen to do. Wrapping
    # keeps the sub-second uniqueness `ms_id` exists for; the ~24.9-day period is
    # far longer than any window in which two ids could be confused.
    raw = int(time.time() * 1000) if ms_id else int(time.time())
    return {
        "method": method,
        "id": str(raw % 2**31),
        "params": params,
        "version": "1.0.0",
    }


def make_mqtt_property_set(params: dict) -> dict[str, Any]:
    """Envelope for a settings write: `params` is `{field: value}`."""
    return _envelope("thing.service.property.set", params)


# --- litter: MQTT thing/service/start|end with LBCommand codes ---------------
# LBCommand (pypetkitapi command.py, confirmed by localkit PetkitPuraMax.php):
#   CLEANING=0 DUMPING=1 ODOR_REMOVAL=2 RESETTING=3 LEVELING=4 CALIBRATING=5
#   RESET_DEODOR=6 LIGHT=7 RESET_N50_DEODOR=8 MAINTENANCE=9 RESET_N60_DEODOR=10
#
# Code 10 is CONFIRMED against the real cloud on a T5: an N60 reset issued from
# PetKit's app arrived as, byte for byte in shape, what `_litter_start(10)`
# builds --
#   topic   /sys/{pk}/{dn}/thing/service/start
#   payload {"method":"thing.service.start","id":"1732816215",
#            "params":{"start_action":10},"version":"1.0.0"}
# -- and the device answered within a second with `work_start` (content
# `action:10`, `reason:2`) then `liquid_reset_over`, its `sprayResetTime`
# becoming the moment of the reset. So the N60 countdown is `sprayResetTime`:
# the event is named for the liquid while the field is named for the spray.
#
# Code 8 is CONTRADICTED for the N50, and `reset_n50` is very likely a no-op.
# Resetting the N50 from PetKit's app was watched on the wire twice: the cloud
# sent ONLY `thing.service.errState {"show":1,"err_state":1}` -- never a `start`,
# never code 8 -- and the box answered nothing. Code 8 sent by us to the same box
# also drew no reply, where code 10 produced two events in a second. PetKit's own
# `dev_device_info` carries no N50 field at all, so that replacement date lives
# in their account database and the box is only told what to display. The button
# stays exposed because the enum comes from pypetkitapi, which models PetKit's
# CLOUD api where an N50 reset is a real call -- but on the device protocol it
# has no evidenced counterpart. Do not read its silence as a delivery failure,
# and do not build the N50 countdown on it.

#: Button key -> the consumable whose replacement date it stamps. Both still
#: send their device command as well; this only adds the record we keep.
CONSUMABLE_BUTTONS = {"reset_n50": "n50", "reset_n60": "n60",
                      "reset_desiccant": "desiccant"}


def _litter_start(code: int) -> Command:
    """Begin an LBCommand action on a litter box."""
    return ("start", _envelope("thing.service.start", {"start_action": code}, ms_id=True))


def _litter_end(code: int) -> Command:
    """End an LBCommand action on a litter box."""
    return ("end", _envelope("thing.service.end", {"end_action": code}))


def _finish_t4_litter_calibration(device: Device) -> Command:
    """Confirm the current MAX fill after the owner has double-pressed OK."""
    if device.device_type.lower() != "t4":
        raise Refused("Litter level calibration is verified only for T4")
    if (not device.online or device.state.get("workingState") != -1
            or device.state.get("petInTime") != 0):
        raise Refused("Wait until the device is online, idle and no cat is inside")
    return _litter_start(codes.T4_LITTER_CALIBRATION_ACTION)


#: One button press is five internal steps. A single step (70 encoder counts)
#: is nearly imperceptible at 480px, so the panel/HA press repeats the helper
#: rather than exposing a second "big step" button. The flip is always one shot.
CAMERA_STEPS_PER_PRESS = 5


def _ptz(device: Device, kind: str) -> Command:
    """Move the T6 camera five small steps, or flip it 180 degrees.

    The device exposes no HTTP service for this: the only entry is internal
    message 4100 on ``/msg_dispatch_2``. A 464-byte MIPS helper is staged behind
    the existing ``/patcher/download`` route and run from ``/tmp`` by a
    ``run_cmd``, so nothing persists on the device and no new LAN listener is
    opened.

    Refuses before staging when the device is offline, busy, or locked into
    privacy mode with the camera turned inward: the firmware would answer
    status 7 and the user would see nothing move.
    """
    if device.device_type != "t6" or not device.is_camera:
        raise Refused("camera movement is only available on T6 models")
    if not device.online:
        raise Refused("device is offline")
    if str(device.firmware) not in ("951", "929"):
        raise Refused(f"camera movement is not verified on firmware {device.firmware!r}")
    working = (device.state or {}).get("workingState")
    if working is not None and working != -1:
        raise Refused("device is busy; wait until it is idle")
    settings = device.config.get("settings") or {}
    if to_bool(settings.get("homeMode"), False) and to_bool(settings.get("cameraInward"), False):
        raise Refused("privacy mode with the camera inward locks movement")
    try:
        filename = ptz.stage(kind, device.petkit_id)
        url = ptz.staged_url(filename, device.petkit_id)
    except Exception as exc:  # noqa: BLE001 - staging failure is a refusal, not a 500
        raise Refused(f"cannot stage the camera helper: {exc}") from exc
    if kind == "flip":
        move = "/tmp/ptz.bin"
    else:
        # One mqueue message per step; the short pause lets ctrl drain the
        # queue (msgsize 544, msg_max 10) before the next send.
        indices = " ".join(str(n) for n in range(1, CAMERA_STEPS_PER_PRESS + 1))
        move = f"for i in {indices}; do /tmp/ptz.bin; usleep 200000; done"
    cmd = (
        f"wget -q -O /tmp/ptz.bin {url} && "
        f"chmod +x /tmp/ptz.bin && {move}; "
        f"rm -f /tmp/ptz.bin"
    )
    ptz.release_later(filename, device.petkit_id)
    return ("user/get", json.dumps({"msgType": 0, "user_cmd": {"run_cmd": cmd}}))


def _reset_bagbox(_device: Device) -> Command:
    """Reset the T6 waste-bag NFC use counter through its native service.

    Verified on both T6 firmware 929 and 951: after this command the device
    reported ``packageCount`` zero, retained zero across a normal reboot, and
    incremented it to one after a real pack cycle. The action is deliberately
    a service of its own, not a ``start_action`` code or settings write.
    """
    return (
        "reset_bagbox",
        _envelope("thing.service.reset_bagbox", {}, ms_id=True),
    )


def _t4_k3_light(device: Device, on: bool) -> Command:
    """Switch the light of the K3 linked to a T4 on or off (issue #133).

    ON is `start_action` 7 and OFF `end_action` 7, exactly what PetKit's cloud
    sent for the owner's toggles (`codes.T4_K3_LIGHT_COMMANDS`): one switch,
    two services. The T4's next report carries `k3LightSwitch`; until then the
    state is set here, optimistically, as a settings write would be -- and for
    OFF it is the only confirmation there may be, since no property echo of
    an OFF has been captured.
    """
    if device.device_type.lower() != "t4":
        raise Refused("The K3 light is driven through a T4 only")
    device.state["k3LightSwitch"] = int(on)
    builder = _litter_start if on else _litter_end
    return builder(codes.T4_K3_LIGHT_ACTION)


#: Switches that start and end a device ACTION instead of writing a setting:
#: entity key -> `(device, on) -> Command`. Routed ahead of every settings
#: path in `handle_ha_command`, because their `value_path` is the device's own
#: report (`state.`) and the generic path would otherwise park the value in
#: `settings`, which `to_device_info` serves back to the device.
ACTION_SWITCHES = {
    "k3_light": _t4_k3_light,
}


def _litter_ctrl(action_key: str, code: int) -> Command:
    """Interrupt a running litter action (pause/resume).

    Delivered over the `start` service with a different params key, because
    pause/resume have no localkit reference to copy — best-effort verbs.
    """
    return ("start", _envelope("thing.service.start", {action_key: code}))


def _device_power(on: bool) -> Command:
    """Turn the device itself off or on.

    A SERVICE, not a setting, and it must not be turned back into one: `power`
    is not among the W7H's `property.set` handlers, so `{"power": 0|1}` written
    that way is delivered, accepted by the broker and dropped without a word.
    `parse_service_invoke_msg` does accept a `power` service carrying
    `power_action`, on a code path of its own — that is this.

    Confirmed on a T6 by a capture of the app (`{"power_action": 0}` / `1`), and
    present as an accepted service name in the D4SH and W7H `ctrl` binaries. The
    litter boxes without cameras are NOT given the buttons: nothing has been
    read for that generation, and a power-off is not a command to guess at.
    """
    return ("power", _envelope("thing.service.power", {"power_action": int(on)}))


def _reboot(_device: Device) -> Command:
    """Restart an embedded-Linux device: `reboot` through `user_cmd.run_cmd`.

    The same `msgType` envelope the patchers and the camera helper use
    (`patchers/common.py::build_run_cmd`), so it goes out over MQTT on
    `/{pk}/{dn}/user/get` or, with no session, on the next heartbeat: both
    carry it, and `run_cmd` has no uptime guard. Busybox `reboot` stops the
    processes and syncs before restarting, which a power cut does not.

    `ctrl` also reads a `{"type": "devreboot"}` frame on `user/get`
    (`server_cmd_parse.c`, D4SH fw 916): it runs `reboot -f`, unsynced, and
    only past 60 s of uptime. It reaches the device over MQTT only, hence
    `run_cmd` here.
    """
    return ("user/get", {"msgType": 0, "user_cmd": {"run_cmd": "reboot"}})


#: Actions that are not one family's. Merged into `ALL_ACTIONS` alongside the
#: per-category tables. Only the camera litter boxes publish the power ones
#: today: the W7H had them too, until the official app turned out to offer no
#: power control (capture 2026-10-04). `reboot` is every embedded-Linux
#: model's (`ha/categories.py::get_entities_for_device`).
SHARED_ACTIONS = {
    "power_off": lambda device: _device_power(False),
    "power_on": lambda device: _device_power(True),
    "reboot": _reboot,
}

LITTER_ACTIONS = {
    "finish_litter_calibration": _finish_t4_litter_calibration,
    # reference-confirmed (localkit PetkitPuraMax dispatchSync codes)
    "cleaning_start": lambda device: _litter_start(0),
    "dump_litter": lambda device: _litter_start(1),
    "deodorize": lambda device: _litter_start(2),
    "maintenance_start": lambda device: _litter_start(9),
    "maintenance_stop": lambda device: _litter_end(9),
    # enum-consistent (pypetkitapi codes; delivery via start, best-effort)
    "level_litter": lambda device: _litter_start(4),
    "reset_n50": lambda device: _litter_start(8),
    "reset_n60": lambda device: _litter_start(10),
    # Confirmed by isolated taps in the app on a T6 (`codes.LITTER_START_ACTIONS`).
    # `pack_waste` and `light` send values the enum above also claims — 8 is
    # RESET_N50_DEODOR to pypetkitapi and Pack to the T6, 7 agrees with it — so
    # only the T6 gets a Pack button, and only the models that have the
    # illuminator get a Light one. `open_sealed_door` is that box's own door.
    "light": lambda device: _litter_start(7),
    "pack_waste": lambda device: _litter_start(8),
    "open_sealed_door": lambda device: _litter_start(11),
    # T6 camera movement through internal message 4100 (see ptz.py).
    "ptz_left": lambda device: _ptz(device, "left"),
    "ptz_right": lambda device: _ptz(device, "right"),
    "ptz_flip": lambda device: _ptz(device, "flip"),
    "reset_bagbox": _reset_bagbox,
    # no localkit reference; best-effort control verbs
    "pause": lambda device: _litter_ctrl("stop_action", 0),
    "resume": lambda device: _litter_ctrl("continue_action", 0),
    "reset": lambda device: _litter_end(0),
}


def _save_compact_feed(device: Device, entity: EntityDef, payload: str) -> Command:
    """Store a ``07:00=10, 18:30=10`` save as the plan's meals, then push it.

    Only ``schedule`` is replaced: the stored plan keeps its one-off feeds and
    everything else (`ha/compact_feed.py`). A malformed or empty save is
    refused rather than stored, so a blank field cannot wipe the plan.

    Raises:
        Refused: not a feeding schedule in either form.
    """
    dual = is_dual(device)
    groups = parse_compact_feed(payload, dual)
    if groups is None:
        example = "07:00=1+0, 18:30=0+1" if dual else "07:00=10, 18:30=10"
        raise Refused(f"{entity.name} must be HH:MM=amount pairs, comma separated "
                      f"(e.g. {example}), none for no meals, or JSON")
    for group in groups:
        group["itemJsonString"] = json.dumps(group["it"], separators=(",", ":"),
                                             sort_keys=True)
    stored = device.config.get("feed_schedule")
    plan = dict(stored) if isinstance(stored, dict) else {}
    plan["schedule"] = groups
    plan["v"] = 2
    device.config["feed_schedule"] = plan
    log.info("Set config[feed_schedule] for device %d (compact)", device.petkit_id)
    return feed_schedule_command(device)


def feed_schedule_command(device: Device) -> Command:
    """Hand the device the plan it is to run now, over both transports.

    A `feed_get: 1` on the heartbeat queue has a device on HTTP fetch
    `dev_feed_get` again; the `property.set{feed}` is the same plan for one on
    the broker. Both read `Device.feed_schedule_active`, so a paused device is
    told it has no meals whichever way it listens.
    """
    device.command_queue.append({"msgType": 1,
                                 "payload": {"feed_get": "1"},
                                 "timestamp": int(time.time())})
    return (PROPERTY_SET_SUFFIX, make_mqtt_property_set(
        {"feed": json.dumps(feed_push(device), separators=(",", ":"))}))


def _feed_id(now: float | None = None) -> str:
    """The feed's own identifier, which is not the envelope id.

    Shape `r_{yyyymmdd}_{n}_{n}-1`, and the number appears TWICE:
    `r_20260802_882_882-1` and `r_20260802_4057_4057-1` off PetKit's cloud
    talking to a D4 (PR #10), `r_20260801_72849_72849-1` and
    `r_20260801_72906_72906-1` off it talking to a D4SH (issue #2). localkit's
    `FeedRealtime` has the number once; four captures across two models settle
    the doubling against a reimplementation.

    `n` is SECONDS SINCE LOCAL MIDNIGHT, which those same captures give away:
    72849 s is 20:14:09 and the log line beside it is timestamped 8:14:09 PM,
    72906 s is 20:15:06 against 8:15:06 PM. It is the same clock the device
    puts in its own `feed_over` content as `time`, next to a `day` of
    `20260801` — so both halves of the id are local, and a UTC one would
    disagree with the device's own reading of the same feed for most of the
    world.
    """
    now = time.time() if now is None else now
    n = int(now - local_day_start(now))
    return f"r_{time.strftime('%Y%m%d', time.localtime(now))}_{n}_{n}-1"


DISCERN_SUFFIX = "discern"


def discern_refresh() -> Command:
    """Ask a camera to fetch the faces it recognises again, now (issue #174).

    `thing.service.discern {"discern_get": 1}` is what PetKit's cloud sends
    after a pet changes (reported upstream on a W7H, alex-so-3/petkit-local#8).
    Verified here on a D4SH, fw 916, on 2026-12-13: sent twice over MQTT, it
    was followed each time by `GET dev_discern_pic` 13-14 ms later. Without it
    a camera re-reads its faces only at boot and about hourly.
    """
    return (DISCERN_SUFFIX, _envelope("thing.service.discern", {"discern_get": 1}))


def _feed(device: Device, amount1: int, amount2: int = 0) -> Command:
    """Dispense now, from one hopper or from both.

    Which field carries the portion is per model, and getting it wrong is
    silent — the device accepts the command, runs a feed cycle and dispenses
    nothing. A live D4S on firmware 1.198 dispensed one portion from hopper 1
    with `amount1: 1, amount2: 0`. From `parse_service_invoke_msg` in a D4SH
    867 `ctrl`:

    - it compares its own model string against `"D4SH"`, and that branch reads
      `amount1` and `amount2` verbatim, one per hopper, no scaling. PetKit's
      app sends `1` for a single portion, so the unit here is PORTIONS;
    - the next branch compares `"D4H"` and reads `amount`, then DIVIDES it by a
      constant held in the device's own configuration. So `amount` is not in
      portions, and the 10 the single-hopper path has always sent is a value
      that path is entitled to — it stays untouched;
    - a model matching neither reads no portion field at all.

    Both are stored with `sb`, a single byte, so anything above 255 wraps on
    the device. `amount1`/`amount2` are clamped here rather than sent as-is:
    the panel and HA bound their own controls, but neither binds a raw API
    call, and a wrapped byte would dispense a quantity nobody asked for.
    """
    if device.device_type.lower() in DEVICE_TYPES_FEEDER_DUAL:
        params = {"amount1": _clamp_byte(amount1), "amount2": _clamp_byte(amount2)}
    else:
        params = {"amount": _clamp_byte(amount1)}
    feed_id = _feed_id()
    # Remembered so `feed_realtime_cancel` has something to name. Nothing else
    # knows it: the device echoes it back in `feed_start`/`feed_over`, but a
    # cancel is wanted precisely when neither has arrived yet.
    device.config.setdefault("local", {})["lastFeedId"] = feed_id
    return ("feed_realtime", _envelope("thing.service.feed_realtime", {
        **params,
        "id": feed_id,
    }))


def _clamp_byte(value: int) -> int:
    """0..255, the range the device's own `sb` store can hold."""
    return max(0, min(255, int(value)))


def _feed_amounts(device: Device) -> tuple[int, int]:
    """The per-hopper portion counts the two `number` entities hold.

    Defaults are 1 and 1 because that is what PetKit's app sends for its own
    default manual feed (issue #2, captured through proxy mode). They live in
    `config["local"]`, NOT in `config["settings"]` — `to_device_info` serves
    settings straight back to the device, so a value parked there would be
    pushed to hardware as a setting the feeder never had.
    """
    local = device.config.get("local") or {}
    return (to_int(local.get("feedAmount1"), LOCAL_DEFAULTS["feedAmount1"]),
            to_int(local.get("feedAmount2"), LOCAL_DEFAULTS["feedAmount2"]))


def _cancel_feed(device: Device) -> Command:
    """Cancel a manual feed.

    `feed_realtime_cancel` is its own service in the same dispatch that handles
    `feed_realtime`, and it reads `id`, `amount1` and `amount2` with NO model
    check — so it is the cancel on both hoppered shapes. We send the id of the
    last feed we issued, which is the only one we could be cancelling.

    Gated on the models whose firmware we have actually read. The ESP32 feeders
    run something else entirely, and for them this stays what it always was:
    `feed_realtime` with a zero amount, which is localkit's cancel and the only
    evidence covering those models.
    """
    if device.device_type.lower() not in DEVICE_TYPES_FEEDER_NEXT_GEN:
        return ("feed_realtime", _envelope("thing.service.feed_realtime", {
            "amount": 0,
            "id": _feed_id(),
        }))
    last = (device.config.get("local") or {}).get("lastFeedId") or _feed_id()
    return ("feed_realtime_cancel", _envelope("thing.service.feed_realtime_cancel", {
        "id": last,
        "amount1": 0,
        "amount2": 0,
    }))


#: What the single-hopper path has always sent, and must keep sending.
#:
#: NOT one portion. A D4H divides `amount` by a constant held in its own
#: configuration before using it, so the unit here is whatever that constant is
#: denominated in -- unknown to us, and not the portions a Dual-Hopper counts.
#: The value comes from localkit, whose feeders fall back to 10 when the
#: device's own settings carry no amount. Nothing in issue #2 speaks to it: the
#: reporter has a Dual-Hopper, which never reads this field at all. Changing it
#: would silently change the meal size on somebody's working feeder.
SINGLE_HOPPER_AMOUNT = 10


def _feed_both(device: Device) -> Command:
    """The plain Feed button: every hopper this feeder has."""
    if device.device_type.lower() in DEVICE_TYPES_FEEDER_DUAL:
        n1, n2 = _feed_amounts(device)
        return _feed(device, n1, n2)
    return _feed(device, SINGLE_HOPPER_AMOUNT)


def _feed_hopper(device: Device, which: int) -> Command:
    """Dispense from one hopper by asking the other for zero.

    Exactly what PetKit's app does: its single-hopper feed was captured as
    `{"amount1": 0, "amount2": 1}` (issue #2), not as a different service.
    """
    n1, n2 = _feed_amounts(device)
    return _feed(device, n1, 0) if which == 1 else _feed(device, 0, n2)


#: How long a second "Food Replenished" press does not dispense again.
#:
#: The hopper's flag clears only once the feeder reports the feed, and a feeder
#: on HTTP takes the command at its next poll, so an impatient second press
#: still sees an empty hopper. A minute covers both, and is also how long a
#: queued feed stays wanted (`ACTION_TTL_SECONDS`, `http/handlers/heartbeat.py`).
REPLENISH_REPEAT_SECONDS = 60


def _food_replenished(device: Device) -> Command:
    """Dispense one portion from each hopper the feeder calls empty.

    A D4SH's `food1`/`food2` follow what its dispenser delivers, not a sensor
    in the hopper: refilled, it goes on calling the hopper empty, and beeping,
    until a feed from it puts out all it was asked for (issue #167). One portion
    asked and served was enough on fw 916 (`food1` 0 -> 2, issue #215).

    With no hopper reported empty nothing is dispensed: this is then the
    `property.set` it always was, with no effect known on any model. That is
    also every feeder without a per-hopper flag. A D4H has one hopper and says
    `food`, but the unit of its `amount` is unknown (`SINGLE_HOPPER_AMOUNT`)
    and nobody has seen what clears it.
    """
    acknowledge = (PROPERTY_SET_SUFFIX, make_mqtt_property_set({"food": 1}))
    if device.device_type.lower() not in DEVICE_TYPES_FEEDER_DUAL:
        return acknowledge
    empty = [to_int(device.state.get(key), None) == 0 for key in ("food1", "food2")]
    if not any(empty):
        return acknowledge
    local = device.config.setdefault("local", {})
    now = time.time()
    if 0 <= now - to_float(local.get("replenishFeedAt"), 0) < REPLENISH_REPEAT_SECONDS:
        return acknowledge
    local["replenishFeedAt"] = now
    return _feed(device, *(int(e) for e in empty))


FEEDER_ACTIONS = {
    "feed": _feed_both,
    "feed_hopper_1": lambda device: _feed_hopper(device, 1),
    "feed_hopper_2": lambda device: _feed_hopper(device, 2),
    "cancel_manual_feed": _cancel_feed,
    # HTTP endpoints in the cloud API; delivered as property.set locally (best-effort)
    "reset_desiccant": lambda device: (
        PROPERTY_SET_SUFFIX, make_mqtt_property_set({"desiccantTime": 0})),
    "food_replenished": _food_replenished,
    "play_sound": lambda device: (
        "play_sound",
        _envelope("thing.service.play_sound", {
            "soundId": (device.config.get("settings") or {}).get("selectedSound", -1),
        })),
}


def _fountain_reset_cycle_pump() -> Command:
    """Clear a W7H's latched circulation-pump fault (`err.cycM`).

    A SERVICE of its own, like `power`: captured from the official app's "I've
    cleaned it. Start circulating" as
    `{"method":"thing.service.reset_cycle_pump","params":{"reset_cycle_pump":1}}`
    on `thing/service/reset_cycle_pump`. A failed deep clean latches cycM, a
    reboot does not clear it, and while it is set every `start_action` 4 is
    refused in the same second (`disinfect_over` result 2). Harmless when no
    fault is latched.
    """
    return ("reset_cycle_pump",
            _envelope("thing.service.reset_cycle_pump", {"reset_cycle_pump": 1}))


def _fountain_start(code: int) -> Command:
    """Begin a water-treatment job on a W7H.

    The same `thing.service.start` envelope a litter box uses -- one service,
    one `start_action`, and the device tells them apart by which model it is.
    The values are NOT the litter ones; 2 is "refill" here and "deodorize" on
    a Purobot.

    Only the values the official app sends can be built
    (`codes.FOUNTAIN_W7H_APP_ACTIONS`). Being on the firmware's accept list is
    not enough: 5 is on it, and it crashes the device
    (`codes.FOUNTAIN_W7H_START_ACTIONS_CRASH`).
    """
    if code in codes.FOUNTAIN_W7H_START_ACTIONS_CRASH:
        raise ValueError(f"start_action {code} crashes the W7H and is never sent")
    if code not in codes.FOUNTAIN_W7H_START_ACTIONS:
        raise ValueError(f"start_action {code} is not one the W7H accepts")
    if code not in codes.FOUNTAIN_W7H_APP_ACTIONS:
        raise ValueError(f"start_action {code} is not one the official app sends")
    return ("start", _envelope("thing.service.start", {"start_action": code}, ms_id=True))


FOUNTAIN_ACTIONS = {
    "reset_filter": lambda device: (PROPERTY_SET_SUFFIX, make_mqtt_property_set({"filterPercent": 100})),
    "pause_fountain": lambda device: (PROPERTY_SET_SUFFIX, make_mqtt_property_set({"power": 0})),
    "resume_fountain": lambda device: (PROPERTY_SET_SUFFIX, make_mqtt_property_set({"power": 1})),
    # W7H only; no other fountain publishes these buttons. The values are the
    # app's (`codes.FOUNTAIN_W7H_APP_ACTIONS`). There is deliberately no
    # `fountain_water_change`: it sent 5, which the app never sends and which
    # crashed the device every time it was pressed.
    "fountain_flush": lambda device: _fountain_start(1),
    "fountain_refill": lambda device: _fountain_start(2),
    "fountain_drain": lambda device: _fountain_start(3),
    "fountain_deep_clean": lambda device: _fountain_start(4),
    "fountain_reset_circulation_pump": lambda device: _fountain_reset_cycle_pump(),
}

ALL_ACTIONS = {**LITTER_ACTIONS, **FEEDER_ACTIONS, **FOUNTAIN_ACTIONS, **SHARED_ACTIONS}

# Actions that COST something you cannot get back — the panel colours these
# red, confirms before sending, and sorts them last so a mis-click lands on a
# safe button; the phone app API refuses them without an explicit confirmation.
# The line is "spends a consumable or takes the box out of service", not
# "moves the motor":
#
#   * `dump_litter` throws away the litter that is in the drum;
#   * `maintenance_start` stops the box serving the cat until someone ends it;
#   * the consumable resets overwrite a replacement date, and for the N50 that
#     date exists NOWHERE else (see devices/state_parsers.py) — press it by
#     accident and the real replacement date is gone.
#
# `reset` and `maintenance_stop` were in here and are not disruptive at all:
# both are `thing.service.end`, i.e. the verbs that STOP whatever is running
# and put the box back in service. Colouring the recovery button the same red
# as the one you are recovering from is exactly backwards.
#   * `fountain_drain` empties a W7H and leaves its FlowLift module raised
#     until somebody runs Refill.
#   * `fountain_deep_clean` started with nobody there to pour boiling water in
#     aborts and latches a pump fault that refuses every later deep clean until
#     it is reset by hand.
DESTRUCTIVE_ACTIONS = frozenset({
    # Takes the device off line for a minute or so, mid-meal or mid-clean if
    # one is running.
    "reboot",
    "dump_litter", "maintenance_start", "reset_n50", "reset_n60", "reset_desiccant",
    "fountain_drain", "fountain_deep_clean", "reset_bagbox",
    # The 180-degree flip repositions the camera; the small left/right steps do
    # not warrant a confirmation on every press.
    "ptz_flip",
    # A Bluetooth fountain's filter counter: a consumable reset like the
    # desiccant's, sent through the parent that relays for it.
    "w5_reset_filter", "ctw3_reset_filter",
})


def device_actions(entities: list[EntityDef]) -> list[EntityDef]:
    """The buttons of a device that run a real command: what may be pressed.

    A button Home Assistant shows for this model AND an entry in `ALL_ACTIONS`.
    The panel's action row and the phone app API both ask this one question, so
    neither can offer a press the other would refuse — and neither can reach an
    action this model does not expose (a W7H must never be sent a litter
    `start_action`; see `codes.FOUNTAIN_W7H_START_ACTIONS_CRASH`).
    """
    return [e for e in entities if e.component == "button" and e.key in ALL_ACTIONS]


def _coerce_switch(payload: str) -> int:
    """Coerce an HA switch payload ("ON"/"OFF") to the device's 0/1 form.

    Returns an `int`, not a `bool`: the value goes straight into a
    `property.set` params dict, and the device's settings fields are integers.
    An unrecognised payload is treated as OFF rather than rejected — a switch
    has no third state, so `default=False` reproduces the previous behaviour.
    """
    return int(to_bool(payload, False))


def _coerce_number(payload: str) -> int | float | None:
    """Coerce an HA number/select payload to the numeric form the device wants.

    Deliberately polymorphic: an integral value comes back as an `int` so the
    JSON reaching the device reads `{"volume": 7}` and not `{"volume": 7.0}`.
    A non-integral one stays a `float`.

    Returns:
        None for anything non-numeric — the caller logs and drops the command.
        Infinities and NaN count as non-numeric here, though bare `float()`
        accepts them: they serialise as bare `Infinity`/`NaN`, which is not
        valid JSON, and no setpoint the device understands is non-finite.
    """
    number = to_float(payload, None)
    if number is None:
        return None
    return int(number) if number.is_integer() else number


#: Seconds in a day. A time-of-day setting is `0 <= v < DAY_SECONDS`.
DAY_SECONDS = 24 * 60 * 60


def _coerce_time(payload: str) -> int | None:
    """Coerce HA's `HH:MM:SS` clock to the seconds-since-midnight the device wants.

    HA's MQTT time platform always publishes all three fields, but seconds are
    accepted as optional so a value typed by hand in the web panel — or pasted
    from the app's own `13:00` — is not rejected for a formatting detail.

    Returns:
        None for anything that is not a time, so the caller logs and drops the
        command rather than writing a number to somebody's fountain. `24:00:00`
        is refused too: it is the one value that looks valid, reads as
        `DAY_SECONDS`, and would be a schedule the device can never reach.
    """
    parts = str(payload).strip().split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hours, minutes = int(parts[0]), int(parts[1])
        seconds = int(parts[2]) if len(parts) == 3 else 0
    except ValueError:
        return None
    if not (0 <= minutes < 60 and 0 <= seconds < 60):
        return None
    total = hours * 3600 + minutes * 60 + seconds
    return total if 0 <= total < DAY_SECONDS else None


def _format_minute(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def format_ranges(value: Any) -> str | None:
    """`[[start, end], ...]` in minutes as `HH:MM-HH:MM, HH:MM-HH:MM`.

    The text an HA `text` entity shows for a `*MultiRange`. `[[1140, 660]]` is
    `19:00-11:00`: an end below its start crosses midnight, exactly as the app
    writes it. The end of the day is `24:00`, because that is what 1440 is.

    Returns:
        None for anything that is not a list of minute pairs — the weekly
        object form a camera window takes, or a hand-edited `devices.json` —
        so the caller can leave that field out rather than render nonsense.
    """
    if not isinstance(value, list):
        return None
    parts = []
    for pair in value:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return None
        start, end = to_int(pair[0], None), to_int(pair[1], None)
        if start is None or end is None or not (
                0 <= start <= DAY_MINUTES and 0 <= end <= DAY_MINUTES):
            return None
        parts.append(f"{_format_minute(start)}-{_format_minute(end)}")
    return ", ".join(parts)


def multi_config_texts(device: Device) -> dict[str, str]:
    """Every `*MultiRange` this device has, as the text `format_ranges` gives.

    Resolved the way `dev_multi_config` serves them (`multi_config_ranges`), so
    what HA and the panel show is what the device is told. A weekly-shaped
    window (`cameraMultiRange`) has no text form and is left out.
    """
    return {key: text for key, value in multi_config_ranges(device).items()
            if (text := format_ranges(value)) is not None}


def _parse_minute(text: str) -> int | None:
    hours, sep, minutes = text.strip().partition(":")
    # ASCII digits only: `isdigit()` accepts "²", which `int()` then rejects.
    if (not sep or not (hours.isascii() and hours.isdecimal() and len(hours) <= 2)
            or not (minutes.isascii() and minutes.isdecimal()) or len(minutes) != 2):
        return None
    total = int(hours) * 60 + int(minutes)
    return total if int(minutes) < 60 and total <= DAY_MINUTES else None


def parse_ranges(payload: str) -> list[list[int]] | None:
    """The inverse of `format_ranges`: `19:00-11:00, 00:00-06:00` -> minutes.

    Empty text is an empty list — no window, which for a do-not-disturb means
    nothing is silenced. Like the panel's schedule editor, this is strict about
    the shape and permissive about the content: a range crossing midnight, a
    one-minute range and several ranges are all things the app itself writes.

    A range that starts where it ends is refused. Nothing says whether the
    firmware reads `[[0, 0]]` as no time or as the whole day — the app writes
    `[[0, 1440]]` for the whole day — so it is not something to send.

    Returns:
        None for anything that is not ranges of `HH:MM`, so the caller refuses
        it instead of pushing a schedule nobody wrote.
    """
    text = str(payload).strip()
    if not text:
        return []
    ranges: list[list[int]] = []
    for part in text.split(","):
        start_text, sep, end_text = part.partition("-")
        start, end = _parse_minute(start_text), _parse_minute(end_text)
        if not sep or start is None or end is None or start == end:
            return None
        ranges.append([start, end])
    return ranges


def _select_value(entity: EntityDef, payload: str) -> int | float | str | None:
    """Map an HA select LABEL back to the value the device expects.

    HA always sends a label, since that is what it was given as `options` (see
    ha/discovery.py::_select_value_template). The numeric fallback exists for
    an option list that was later renamed while HA still holds the old retained
    command payload, and for anyone publishing a raw value by hand.

    Returns:
        The `option_values` entry for the label, or its index when the entity
        has none; None if the payload is neither a known label nor a number.
    """
    label = str(payload).strip()
    if label in entity.options:
        idx = entity.options.index(label)
        if entity.option_values:
            return entity.option_values[idx]
        return idx
    return _coerce_number(label)


def _within_bounds(entity: EntityDef, value: float) -> bool:
    """True unless `value` breaks a bound the entity actually declared.

    An undeclared bound is not a bound. `min_value`/`max_value` are None until
    an EntityDef names them, and a `number` may legitimately have only one side
    or neither — a range invented here is enforced as a refusal below, so it
    would reject values the device accepts.
    """
    if entity.min_value is not None and value < entity.min_value:
        return False
    return not (entity.max_value is not None and value > entity.max_value)


def _bounds_text(entity: EntityDef) -> str:
    """The range clause of a refusal, worded for the bounds that exist."""
    if entity.min_value is not None and entity.max_value is not None:
        return f"between {entity.min_value} and {entity.max_value}"
    if entity.min_value is not None:
        return f"at least {entity.min_value}"
    return f"at most {entity.max_value}"


def check_number_bounds(entity: EntityDef, value: float) -> None:
    """Refuse a `number` value outside the bounds `entity` declares.

    The device path checks this inside `handle_ha_command`. A Bluetooth
    accessory's write never goes through there (`ha/command_router.py::
    build_ble_command`), and its frame packs the value into a byte or a
    big-endian short — so an unchecked one is a nonsense setting at best and,
    past 65535 or below 0, an exception mid-request.

    Raises:
        Refused: the value is outside a declared bound.
    """
    if not _within_bounds(entity, value):
        raise Refused(f"{entity.name} must be {_bounds_text(entity)}")


#: Longest text a `text` entity takes — HA's own ceiling for the platform.
TEXT_MAX_LENGTH = 255


def payload_for(entity: EntityDef, value: Any) -> str:
    """A TYPED value as the payload Home Assistant would publish for `entity`.

    For a caller that speaks JSON rather than HA's strings (the phone app API):
    a switch takes a boolean, a number a finite number, a select one of its
    labels, a time `HH:MM[:SS]`, a text a string. Anything else is refused HERE,
    because `handle_ha_command` treats an uncoercible payload as nothing to send
    and answers None — which a caller would report as success. The bounds of a
    number, and the shape of a time window, are still checked by
    `handle_ha_command` itself, so the two paths cannot validate differently.

    Raises:
        Refused: the value is of the wrong type for this entity, or the entity
            takes no value at all.
    """
    comp = entity.component
    if comp == "switch":
        if not isinstance(value, bool):
            raise Refused(f"{entity.name} takes true or false")
        return "ON" if value else "OFF"
    if comp == "number":
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            raise Refused(f"{entity.name} takes a number")
        return str(value)
    if comp == "select":
        if not isinstance(value, str) or value not in entity.options:
            raise Refused(f"{entity.name} must be one of: {', '.join(entity.options)}")
        return value
    if comp == "time":
        if not isinstance(value, str) or _coerce_time(value) is None:
            raise Refused(f"{entity.name} must be a time of day, HH:MM or HH:MM:SS")
        return value
    if comp == "text":
        if not isinstance(value, str):
            raise Refused(f"{entity.name} takes a string")
        if len(value) > TEXT_MAX_LENGTH:
            raise Refused(f"{entity.name} takes at most {TEXT_MAX_LENGTH} characters")
        return value
    raise Refused(f"{entity.name} cannot be set")


def store_setting(device: Device, field: str, value: Any) -> None:
    """Record one `settings` field as the device's current value.

    The optimistic write every settings control makes, and the one proxy mode's
    observer makes for a value the official app sent (`ha/learn.py`): both are
    a value the device has just been told, so both land where
    `to_device_info` and the HA entities read it.
    """
    device.config.setdefault("settings", {})[field] = value


def store_multi_range(device: Device, target: str, value: list) -> None:
    """Record one `*MultiRange` window where `dev_multi_config` serves it from.

    `config["multi_config"]`, not settings — see
    `devices/defaults.py::multi_config_ranges`. The panel's schedule editor and
    `ha/learn.py` both write through here, so both show the same window.
    """
    device.config.setdefault("multi_config", {})[target] = value


def ai_state(device: Device) -> dict[str, bool]:
    """The `ai` block of the state document: recognition on, as the panel stores it.

    On by default, as `dev_discern_pic` serves faces unless told otherwise.
    """
    return {"enabled": bool(device.config.get("ai_enabled", True))}


def handle_ha_command(device: Device, entity: EntityDef, payload: str) -> Command | None:
    """Route one HA command for `entity`, mutating `device` where it applies.

    Settings writes are applied to `device.config` optimistically BEFORE the
    device confirms anything, so the HA control stops bouncing back to its old
    position while the command is in flight; the device's next property post
    overwrites it either way.

    Returns:
        ``(service_suffix, envelope)`` for the caller to deliver to the device,
        or None when nothing needs to be sent — because the command was handled
        entirely locally (capability toggles, schedule text) or because it
        could not be routed at all (unknown action, uncoercible payload, an
        entity with no settings field). Both are logged; neither raises.
    """
    if entity is None:
        return None

    comp = entity.component

    if comp == "switch" and entity.key in ACTION_SWITCHES:
        on = bool(_coerce_switch(payload))
        log.info("Switch '%s' %s for device %d", entity.key, "on" if on else "off",
                 device.petkit_id)
        return ACTION_SWITCHES[entity.key](device, on)

    if comp == "switch" and entity.value_path.startswith(CAPABILITY_VALUE_PREFIX):
        cap = entity.value_path[len(CAPABILITY_VALUE_PREFIX):]
        value = bool(_coerce_switch(payload))
        device.config.setdefault("capabilities", {})[cap] = value
        log.info("Capability %s=%s for device %d (STS is the control point - "
                "takes effect on the next dev_oss_sts_info_new_v2 poll)",
                cap, value, device.petkit_id)
        return None

    if comp == "switch" and entity.value_path.startswith(AI_VALUE_PREFIX):
        value = bool(_coerce_switch(payload))
        device.config["ai_enabled"] = value
        log.info("Facial recognition %s for device %d (applied at its next "
                 "dev_discern_pic)", "on" if value else "off", device.petkit_id)
        # `ai_enabled` is enforced in what `dev_discern_pic` serves, so a
        # device on MQTT is asked to fetch it now. One on HTTP gets nothing:
        # it is not polling for this, and its own request comes soon enough.
        return discern_refresh() if device.mqtt_connected else None

    if comp == "button":
        # A consumable reset is recorded HERE, not inferred from the device's
        # answer, because for the N50 there will never be one: it has no field
        # in any report and PetKit keeps its replacement date in their own
        # account database. Being the cloud is the point of this add-on, and
        # this is where that has to mean remembering something ourselves. The
        # device command is still sent where one exists -- on the N60 it really
        # does reset the box's own stamp.
        which = CONSUMABLE_BUTTONS.get(entity.key)
        if which:
            ts = record_consumable_reset(device, which)
            log.info("Recorded %s replacement for device %d at %s",
                     which.upper(), device.petkit_id, ts)

        action = ALL_ACTIONS.get(entity.key)
        if not action:
            log.warning("Unknown button action '%s' for device %d", entity.key, device.petkit_id)
            return None
        log.info("Action '%s' for device %d", entity.key, device.petkit_id)
        # Every action takes the device, whether or not it reads it: which
        # field a feed puts its portion in is per model, and a table of
        # zero-argument lambdas is exactly what made that impossible to express.
        return action(device)

    if comp == "text" and entity.value_path.startswith(MULTI_RANGE_VALUE_PREFIX):
        target = entity.value_path[len(MULTI_RANGE_VALUE_PREFIX):]
        # Only a window this model is served, and only one in pair form: a
        # camera window is the weekly OBJECT shape, and pairs written over it
        # would reach a parser that reads `rpt`/`time` off each element.
        if format_ranges(multi_config_ranges(device).get(target)) is None:
            log.warning("Entity '%s' targets %s, which is not a pair-form window "
                        "of this device", entity.key, target)
            return None
        ranges = parse_ranges(payload)
        if ranges is None:
            raise Refused(f"{entity.name} must be HH:MM-HH:MM ranges, comma separated "
                          f"(e.g. 22:00-07:00), or empty for none")
        device.config.setdefault("multi_config", {})[target] = ranges
        log.info("Setting %s=%s for device %d (stored + MQTT)",
                 target, ranges, device.petkit_id)
        return (PROPERTY_SET_SUFFIX, make_mqtt_property_set(
            {target: encode_multi_range(target, ranges)}))

    if comp == "text":
        key = entity.value_path
        if not key:
            return None
        if key == "feed_schedule" and not looks_like_json(payload):
            return _save_compact_feed(device, entity, payload)
        try:
            parsed = json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            log.warning("text '%s' payload is not valid JSON - storing raw", entity.key)
            parsed = payload
        device.config[key] = parsed
        log.info("Set config[%s] for device %d", key, device.petkit_id)
        if key == "feed_schedule" and isinstance(parsed, dict):
            # A raw save is current-format by definition — the stamp keeps the
            # one-time minute migration (feed.migrate_minute_schedule) off it.
            parsed["v"] = 2
            return feed_schedule_command(device)
        if key == "schedule" and isinstance(parsed, (dict, list)):
            return (PROPERTY_SET_SUFFIX, make_mqtt_property_set(
                {"schedule": json.dumps(parsed, separators=(",", ":"))}))
        return None

    if comp == "switch" and entity.key == FEED_SCHEDULE_SWITCH:
        # Ahead of the generic `local.` branch below, which stores and sends
        # nothing: this one is stored the same way but has to reach the device,
        # as the plan with its meals taken out or put back.
        active = bool(_coerce_switch(payload))
        device.config.setdefault("local", {})[entity.setting_field] = active
        log.info("Feeding schedule %s for device %d",
                 "resumed" if active else "paused", device.petkit_id)
        return feed_schedule_command(device)

    if comp not in ("switch", "number", "select", "time"):
        return None

    field = entity.setting_field
    if not field:
        log.warning("Entity '%s' has no settings field (value_path=%r)", entity.key, entity.value_path)
        return None

    if entity.value_path.startswith(LOCAL_VALUE_PREFIX):
        value = _coerce_number(payload) if comp != "switch" else _coerce_switch(payload)
        if value is None:
            log.warning("Could not coerce payload %r for entity '%s'", payload, entity.key)
            return None
        if comp == "number" and not _within_bounds(entity, value):
            raise Refused(f"{entity.name} must be {_bounds_text(entity)}")
        device.config.setdefault("local", {})[field] = value
        log.info("Local %s=%s for device %d (no device command)",
                 field, value, device.petkit_id)
        return None

    # `surplus_level` writes a PAIR, not a single field: `surplusControl`
    # carries on/off and level together (0/30/60/80), `surplusStandard`
    # mirrors the level (1/2/3) and is left untouched when switching off —
    # see ha/entities/selects.py::FEEDER_SELECTS.
    if comp == "select" and entity.key == "surplus_level":
        value = _select_value(entity, payload)
        if value is None:
            log.warning("Could not coerce payload %r for entity '%s'", payload, entity.key)
            return None
        settings = device.config.setdefault("settings", {})
        settings["surplusControl"] = value
        params = {"surplusControl": value}
        level = SURPLUS_CONTROL_TO_STANDARD.get(value)
        if level is not None:
            settings["surplusStandard"] = level
            params["surplusStandard"] = level
        log.info("Setting surplusControl=%s (surplusStandard=%s) for device %d",
                 value, level, device.petkit_id)
        return (PROPERTY_SET_SUFFIX, make_mqtt_property_set(params))

    if comp == "switch":
        value = _coerce_switch(payload)
    elif comp == "number":
        value = _coerce_number(payload)
        # REFUSED, not clamped. `min_value`/`max_value` bound HA's own control
        # and the panel's spinner, but neither binds a raw API call, and the
        # accepted value does not just render: it is stored in
        # `config["settings"]`, which `to_device_info` serves straight back to
        # the device. So an out-of-range number would be pushed to hardware.
        #
        # Clamping would silently write a value nobody asked for, which is the
        # thing this project does not do anywhere else. Refusing leaves the
        # setting as it was and says why.
        if value is not None and not _within_bounds(entity, value):
            log.warning("Refusing %s=%s for device %d: not %s",
                        field, value, device.petkit_id, _bounds_text(entity))
            raise Refused(f"{entity.name} must be {_bounds_text(entity)}")
    elif comp == "time":
        # No range check of its own: `_coerce_time` already refuses anything
        # that is not a time within the day, and `min_value`/`max_value` on a
        # `time` entity mean nothing (HA publishes no bounds for the platform).
        value = _coerce_time(payload)
    else:
        value = _select_value(entity, payload)

    if value is None:
        log.warning("Could not coerce payload %r for entity '%s'", payload, entity.key)
        return None

    store_setting(device, field, value)
    log.info("Setting %s=%s for device %d (optimistic + MQTT)", field, value, device.petkit_id)
    return (PROPERTY_SET_SUFFIX, make_mqtt_property_set({field: value}))
