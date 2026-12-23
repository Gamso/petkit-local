"""Which cycle a litter box is running, since when, and how the last one ended.

The box reports starts, pauses, resumes and ends, each as an event, and never a
progress. What the phone is shown (`app_api/serializers.py`) is therefore kept
here, on `Device.litter_cycle`, from those events and from the work state that
travels in every report. Both transports feed it through the one `observe`.

Four rules, each paid for by a real trace (a Pura Max 2, T4 fw 1.652 over MQTT,
2026-12-23, issue #197):

* **Times are the server's.** That box's clock was 3508 s behind. Its own
  `start_time`/`over_time` are used for their difference only.
* **A work state never says a cycle is over, and is not believed after one.**
  The T4 goes on sending `work_mode` 1, `work_process` 10 once `dump_over` has
  closed the dump. So the end is an event's, and after it a work state of the
  same mode opens nothing until the box has been seen idle.
* **Only the cycle's own completion closes it.** A `smooth_over` (canceled) came
  in the middle of a paused dump, which then went on.
* **An event is not deduplicated by the store's rule.** `event_id` names the
  whole cycle, so the second pause of a dump has the `event_id + event_type` of
  the first and reads as a retry (`is_new` False). Pauses and resumes are
  applied whatever it says; they set a phase, so applying one twice is harmless.

A cycle whose end never comes is closed as `unknown`, by whichever is first:

* the box says it is idle, or doing something else, for `DOUBT_SEC` without
  going back on it. The wait is for the completion, which may arrive just after
  the idle report. This one applies to maintenance too: it is the box's report;
* nothing about the cycle for `SILENCE_SEC`. Never for maintenance, which has
  no usual length and can stay silent for hours.

Both are settled when the record is next read or written, so no task is needed:
the app's feed re-reads every device twice a minute.

A server started, or reconnected, in the middle of a cycle takes it from the
next report that carries a work state or a step, with `started_at` None: the
start was not seen, and the first report's time would be passed off as it.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from petkit_local.devices.state_tables import SNAPSHOT_MARKER
from petkit_local.events import codes
from petkit_local.utils.coerce import to_float, to_int

if TYPE_CHECKING:
    from petkit_local.devices.base import Device

#: How long the box may report being idle, or in another mode, before a cycle
#: still open is taken to have ended without saying so.
DOUBT_SEC = 60.0
#: How long a cycle may go without a word before it is given up. A T4 ran 337 s
#: of a dump without one message, and its work state carries `stop_time: 600`,
#: which reads as the longest it stays paused: this is above both together.
SILENCE_SEC = 20 * 60.0
#: How far the box's own measure of a cycle may be from the server's before
#: neither is trusted: its clock was corrected on the way, or the events were
#: held back and arrived together.
CLOCK_TOLERANCE_SEC = 60.0
#: The longest cycle believed on the box's word alone, when the start was missed.
MAX_UNSEEN_SEC = 30 * 60.0

#: `content` keys of a completion's own start and end, on the box's clock.
_START_KEYS = ("start_time", "startTime")
_OVER_KEYS = ("over_time", "overTime")

#: The numeric fields of a stored cycle, for `restored`.
_NUMBERS = frozenset({"mode", "started_at", "opened_at", "seen_at", "ended_at", "doubt_at",
                      "duration_sec", "paused_since", "paused_sec", "quiet_since"})


def restored(raw: Any, now: float | None = None) -> dict[str, Any]:
    """`Device.litter_cycle` as read back from `devices.json`; junk is dropped.

    A cycle that was open keeps its `started_at`. Two things change for it: the
    silence counts from now, since it was the server that was not listening, and
    it is marked `gap`, because a pause may have come and gone meanwhile and its
    length is then no measure of a cycle without pauses.
    """
    if not isinstance(raw, dict):
        return {}
    record: dict[str, Any] = {}
    for key in ("cycle", "next"):
        cycle = _checked(raw.get(key), "seen_at")
        if cycle is not None and cycle.get("phase") in codes.WORK_PROCESS_PHASE.values():
            cycle.setdefault("opened_at", cycle["seen_at"])
            record[key] = {**cycle, "gap": True,
                           "quiet_since": time.time() if now is None else now}
    ended = _checked(raw.get("last"), "ended_at")
    if ended is not None:
        record["last"] = ended
    typical = raw.get("typical")
    if isinstance(typical, dict):
        record["typical"] = {str(k): n for k, v in typical.items()
                             if (n := to_int(v, None)) is not None and n > 0}
    if raw.get("await_idle"):
        record["await_idle"] = True
    return record


def _checked(raw: Any, needed: str) -> dict[str, Any] | None:
    """A stored cycle with every number in it a number, None if it lacks `needed`."""
    if not isinstance(raw, dict):
        return None
    out = {k: v for k, v in raw.items() if k not in _NUMBERS}
    for key in _NUMBERS & raw.keys():
        value = to_float(raw[key], None)
        if value is not None:
            out[key] = int(value) if key in ("mode", "duration_sec") else value
    return out if "mode" in out and needed in out else None


# --- reading -------------------------------------------------------------------

def current(device: Device, now: float | None = None) -> dict[str, Any] | None:
    """The cycle this box is running, None when it is idle or says nothing of it."""
    record = device.litter_cycle
    _settle(record, time.time() if now is None else now)
    cycle = record.get("cycle")
    if cycle is None:
        return None
    mode = cycle["mode"]
    paused = cycle["phase"] == codes.PHASE_PAUSED
    return {
        "mode": _label(device, mode),
        "phase": cycle["phase"],
        "pause_reason": cycle.get("reason") if paused else None,
        "started_at": cycle.get("started_at"),
        "typical_duration_sec": (record.get("typical") or {}).get(str(mode)),
    }


def last(device: Device, now: float | None = None) -> dict[str, Any] | None:
    """How the last cycle ended, None when no end is known."""
    record = device.litter_cycle
    _settle(record, time.time() if now is None else now)
    ended = record.get("last")
    if ended is None:
        return None
    return {
        "mode": _label(device, ended["mode"]),
        "result": ended.get("result") or codes.CYCLE_UNKNOWN,
        "started_at": ended.get("started_at"),
        "ended_at": ended["ended_at"],
        "duration_sec": ended.get("duration_sec"),
    }


def _label(device: Device, mode: int) -> str:
    return codes.work_modes_for(device.device_type).get(mode, f"mode {mode}")


# --- writing -------------------------------------------------------------------

def observe(device: Device, event_type: str, content: dict[str, Any],
            report: dict[str, Any], *, event_id: str | None = None,
            is_new: bool = True, now: float | None = None) -> None:
    """Follow the cycle through one message, whichever transport it came by.

    Args:
        event_type: The HTTP code or MQTT name; "" for a plain state report.
        content: The event's own content.
        report: The state this very message carried, never `device.state`, whose
            work state outlives the cycle.
        event_id: The episode the event belongs to, shared by a whole cycle.
        is_new: False for a retry of an event already stored.
        now: When the server received it.
    """
    if not device.is_litter:
        return
    now = time.time() if now is None else now
    record = device.litter_cycle
    _settle(record, now)
    code = codes.lookup(event_type, device.device_type) if event_type else None

    if code is not None and code.role == codes.ROLE_START and code.mode_from:
        mode = to_int(content.get(code.mode_from), None)
        if is_new and mode in codes.litter_cycle_modes(device.device_type):
            _start(record, mode, event_id, now)
    elif code is not None and code.done_word in codes.LITTER_CYCLE_DONE:
        if _done(device, record, code, content, report, event_id, is_new, now):
            # This report still carries the finished cycle's work state.
            return
    phase = codes.LITTER_STEP_PHASE.get(event_type)
    _apply_report(device, record, report, phase, event_id, now)


def _open(mode: int, phase: str, now: float, *, started_at: float | None = None,
          event_id: str | None = None) -> dict[str, Any]:
    return {"mode": mode, "phase": phase, "started_at": started_at,
            "event_id": event_id, "opened_at": now, "seen_at": now}


def _start(record: dict[str, Any], mode: int, event_id: str | None, now: float) -> None:
    cycle = record.get("cycle")
    opened = _open(mode, codes.PHASE_ACTIVE, now, started_at=now, event_id=event_id)
    if cycle is None:
        record["cycle"] = opened
    elif cycle["mode"] != mode:
        # The box may be refusing it while its cycle goes on (a leveling asked
        # for during a paused dump). It takes over if the box says so.
        record["next"] = opened
    elif event_id and cycle.get("event_id") == event_id:
        return
    elif cycle.get("started_at") is None and now - cycle["opened_at"] <= DOUBT_SEC:
        # A state report overtook the start it belongs to.
        cycle.update(started_at=now, event_id=event_id, seen_at=now)
    else:
        _end_unreported(record, cycle["seen_at"])
        record["cycle"] = opened


def _done(device: Device, record: dict[str, Any], code: codes.EventCode,
          content: dict[str, Any], report: dict[str, Any], event_id: str | None,
          is_new: bool, now: float) -> bool:
    """Close the cycle this completion belongs to. False if it closed nothing."""
    modes = codes.LITTER_CYCLE_DONE[code.done_word]
    cycle, ended = record.get("cycle"), record.get("last")
    late = (ended is not None and ended["mode"] in modes and ended.get("unreported")
            and (cycle is None or (event_id and ended.get("event_id") == event_id)))
    if late:
        # Its end was given up on, and here it is. The pauses since are not
        # known, so it teaches nothing about the usual length.
        ended = _ended(device, ended, content, now)
        record["last"] = ended
        return cycle is None
    if not is_new:
        return ended is not None and ended.get("event_id") == event_id
    if cycle is not None and cycle["mode"] in modes:
        _phase(cycle, codes.PHASE_ACTIVE, now)  # closes a pause still open
        ended = _ended(device, cycle, content, now)
        _learn(record, cycle, ended)
        record["last"] = ended
        record["cycle"] = record.pop("next", None)
        record["await_idle"] = True
        return True
    if cycle is not None:
        waiting = record.get("next")
        if waiting is not None and waiting["mode"] in modes:
            del record["next"]
        return False
    # The start was missed. `reset_over` ends two modes: the report says which.
    stated = _work_state(report)
    mode = stated[0] if stated and stated[0] in modes else (
        next(iter(modes)) if len(modes) == 1 else None)
    if mode is None or mode not in codes.litter_cycle_modes(device.device_type):
        return False
    record["last"] = _ended(device, {"mode": mode, "event_id": event_id}, content, now)
    record["await_idle"] = True
    return True


def _ended(device: Device, cycle: dict[str, Any], content: dict[str, Any],
           now: float) -> dict[str, Any]:
    started_at = cycle.get("started_at")
    return {
        "mode": cycle["mode"],
        "result": codes.litter_cycle_result(cycle["mode"], content.get("result"),
                                            device.device_type),
        "started_at": started_at,
        "ended_at": now,
        "duration_sec": _duration(content, started_at, now),
        "event_id": cycle.get("event_id"),
    }


def _duration(content: dict[str, Any], started_at: float | None,
              now: float) -> int | None:
    """Start to end, pauses included; None when nothing says it reliably."""
    begun = next((to_float(content[k], None) for k in _START_KEYS if k in content), None)
    over = next((to_float(content[k], None) for k in _OVER_KEYS if k in content), None)
    box = over - begun if begun and over and over >= begun else None
    if started_at is None:
        return round(box) if box is not None and box <= MAX_UNSEEN_SEC else None
    seen = max(0.0, now - started_at)
    if box is None:
        return round(seen)
    if abs(box - seen) <= CLOCK_TOLERANCE_SEC:
        return round(box)
    # Shorter than what was watched: its `start_time` is not the start of the
    # cycle. Longer: one of the two clocks cannot be right.
    return round(seen) if box < seen else None


def _learn(record: dict[str, Any], cycle: dict[str, Any], ended: dict[str, Any]) -> None:
    """Keep how long this mode takes, from a cycle watched from start to end."""
    if (ended["result"] != codes.CYCLE_COMPLETED or cycle.get("started_at") is None
            or cycle.get("gap") or cycle["mode"] == codes.MAINTENANCE_MODE
            or ended["duration_sec"] is None):
        return
    running = round(ended["duration_sec"] - cycle.get("paused_sec", 0.0))
    if running > 0:
        record.setdefault("typical", {})[str(cycle["mode"])] = running


def _work_state(report: dict[str, Any]) -> tuple[int | None, int | None, int | None] | None:
    """`(mode, process, safe warning)` of a report's work state; None without one."""
    ws = report.get("work_state", report.get("workState"))
    if not isinstance(ws, dict):
        return None
    return (to_int(ws.get("work_mode", ws.get("workMode")), None),
            to_int(ws.get("work_process", ws.get("workProcess")), None),
            to_int(ws.get("safe_warn", ws.get("safeWarn")), None))


def _apply_report(device: Device, record: dict[str, Any], report: dict[str, Any],
                  step: str | None, event_id: str | None, now: float) -> None:
    """Take the phase from what this message says, and open a cycle nobody saw start.

    `step` is the phase the event itself means (`codes.LITTER_STEP_PHASE`), used
    when the message carries no work state.
    """
    cycle, ended = record.get("cycle"), record.get("last")
    stated = _work_state(report)
    if stated is None:
        if cycle is None:
            if _is_idle(report):
                record.pop("await_idle", None)
        elif step is not None:
            known = cycle.get("event_id")
            if not (known and event_id and known != event_id):
                _phase(cycle, step, now)
                _confirm(record, cycle, now)
        elif _is_idle(report) and cycle.get("stated"):
            # Only for a box that does say what it is doing: another one's
            # report without a work state means nothing.
            cycle.setdefault("doubt_at", now)
        return

    mode, process, warning = stated
    phase = codes.work_process_phase(process) or step
    if mode not in codes.litter_cycle_modes(device.device_type) or phase is None:
        return
    if cycle is None:
        same = bool(event_id) and ended is not None and ended.get("event_id") == event_id
        if same and step and ended.get("unreported") and ended["mode"] == mode:
            # Given up on too soon: it is the same cycle, and its start is known.
            cycle = _open(mode, phase, now, started_at=ended.get("started_at"),
                          event_id=event_id)
            cycle["gap"] = True
            del record["last"]
        elif same or (record.get("await_idle") and ended is not None
                      and ended["mode"] == mode and not (step and event_id)):
            return
        else:
            cycle = _open(mode, phase, now, event_id=event_id if step else None)
        record["cycle"] = cycle
    elif cycle["mode"] != mode:
        cycle.setdefault("doubt_at", now)
        waiting = record.get("next")
        if waiting is not None and waiting["mode"] == mode:
            _phase(waiting, phase, now, codes.pause_reason(process, warning))
            waiting.update(stated=True, seen_at=now)
        return
    cycle["stated"] = True
    _phase(cycle, phase, now, codes.pause_reason(process, warning))
    _confirm(record, cycle, now)


def _is_idle(report: dict[str, Any]) -> bool:
    """A whole report with no work state: the box sends one only while working."""
    return (SNAPSHOT_MARKER in report
            and report.get("work_state", report.get("workState")) is None)


def _phase(cycle: dict[str, Any], phase: str, now: float, reason: str | None = None) -> None:
    since = cycle.get("paused_since")
    if phase == codes.PHASE_PAUSED:
        if since is None:
            cycle["paused_since"] = now
    elif since is not None:
        cycle["paused_sec"] = cycle.get("paused_sec", 0.0) + max(0.0, now - since)
        del cycle["paused_since"]
    cycle["phase"] = phase
    cycle["reason"] = reason


def _confirm(record: dict[str, Any], cycle: dict[str, Any], now: float) -> None:
    """The box is in this cycle now, so it is not in the one that was asked for."""
    cycle["seen_at"] = now
    cycle.pop("doubt_at", None)
    cycle.pop("quiet_since", None)
    record.pop("next", None)


def _settle(record: dict[str, Any], now: float) -> None:
    """Close a cycle whose end was never reported. See the module docstring."""
    # Twice: the cycle that was waiting may itself be long gone.
    for _ in range(2):
        cycle = record.get("cycle")
        if cycle is None:
            break
        doubt = cycle.get("doubt_at")
        if doubt is not None and now - doubt >= DOUBT_SEC:
            _end_unreported(record, doubt)
        elif (cycle["mode"] != codes.MAINTENANCE_MODE
              and now - cycle.get("quiet_since", cycle["seen_at"]) >= SILENCE_SEC):
            _end_unreported(record, cycle["seen_at"])
        else:
            break
        record["cycle"] = record.pop("next", None)
    if record.get("cycle") is None:
        record.pop("cycle", None)


def _end_unreported(record: dict[str, Any], ended_at: float) -> None:
    cycle = record["cycle"]
    record["last"] = {
        "mode": cycle["mode"], "result": codes.CYCLE_UNKNOWN,
        "started_at": cycle.get("started_at"), "ended_at": ended_at,
        "duration_sec": None, "event_id": cycle.get("event_id"), "unreported": True,
    }
    record.pop("await_idle", None)
