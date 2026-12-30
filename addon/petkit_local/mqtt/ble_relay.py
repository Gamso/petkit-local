"""The BLE relay: accessories talked to through the WiFi device that relays
for them.

A K3 spray or an EverSweet fountain has no network of its own (`devices/ble/`).
It pairs to a mains-powered litter box or feeder, and everything it says
arrives inside that parent's MQTT traffic — as `ble_response` frames, or
piggybacked on the parent's own `property/post`. Next to nothing arrives
unprompted (a T4 opens a session by itself every four hours): a reading comes
when the server asks the parent for a session with `thing/service/connect`,
which is why this both polls and decodes.

A session that is open is not yet a reading. The parent reports the link up
(`ble_relay_over`, `action 1, result 0`), and a fountain may then say nothing
of its own: a CTW3 behind a T4 sent one 252 and fell silent on every link-up
observed. So each link-up is followed by reads of the fountain's status and
settings (`codes.BLE_LINK_UP_READS`), once, into the session already open.

A CTW3 that answered them is then asked for its drink history (212,
`codes.BLE_HISTORY_SYNC_CMD`), at most once per session and once per
`HISTORY_SYNC_INTERVAL_SECONDS`, and every record that comes back is stored as
a drinking row on the ACCESSORY's own id. Only the request is ever sent: the
rest of PetKit's history stream needs values this side of a relay cannot know
(`codes.BLE_OPCODES` 67-82 say which, and why).

It owns no broker connection. Every frame goes out through the bridge
(`mqtt/bridge.py`), which holds the one client to the embedded broker, and
every path here checks that connection first — a session opened for a publish
that cannot leave costs a sequence number and a throttle slot and delivers
nothing.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from petkit_local.devices.ble import (
    CMD_DEVICE_STATUS, CMD_GET_CONFIG, CMD_GET_STATE, CMD_STREAM_END, CTW3_RECORD_LEN,
    HistoryFrames, announce_drinks, ble_command_frame, ble_read_frame, history_cursor,
    parse_ctw3_history, parser_for, record_alerts, store_drink_records,
)
from petkit_local.devices.ble.framing import _iter_ble_frames
from petkit_local.events.codes import (
    BLE_HISTORY_SYNC_CMD, BLE_HISTORY_SYNC_TYPES, BLE_LINK_NOTICES, ble_link_up_reads,
    ble_opcode_label,
)
from petkit_local.utils.coerce import to_float, to_int
from petkit_local.utils.dicts import dig

if TYPE_CHECKING:
    from petkit_local.devices.base import Device
    from petkit_local.devices.ble import BLEDevice, BLERegistry
    from petkit_local.devices.registry import DeviceRegistry
    from petkit_local.events.store import EventStore
    from petkit_local.ha.publisher import HAPublisher
    from petkit_local.mqtt.bridge import MQTTBridge
    from petkit_local.web.hub import EventHub

log = logging.getLogger(__name__)

#: Seconds to ask a parent to hold a BLE relay session open (`connect.time`).
#: Confirmed working at 30 on a CTW3 behind a D4SH; the unit is inferred.
BLE_SESSION_HOLD_SECONDS = 30

#: Seconds a write waits for the parent to report the accessory linked before
#: its frame goes out anyway.
#:
#: The parent acknowledges `connect` as soon as it STARTS connecting
#: (`ble_relay_start action 1`); only `ble_relay_over action 1, result 0` (or
#: the accessory's own 251/252, which shares its `event_id`) means the radio
#: has actually reached the accessory. A frame published before that is
#: forwarded into nothing, and the parent acks it all the same -- reads look
#: healthy because a poll sends no frame. Field-verified by a third party on a
#: W5 and a CTW3 behind a D4SH (alex-so-3/petkit-local#60), where a sleeping
#: CTW3 took ~14 s to link: 20 covers that and still ends inside the session
#: the `connect` asks the parent to hold.
BLE_LINK_WAIT_SECONDS = 20.0

#: Where an accessory's relay link stands, as far as the parent has said.
_LINK_PENDING = "pending"   # a connect is out (or a hang-up) and nothing settled it
_LINK_UP = "up"             # relay_over result 0, or a 251/252
_LINK_FAILED = "failed"     # relay_over action 1 with a non-zero result
_LINK_ENDED = "ended"       # the parent's relay_over action 0: the session is gone

#: Two link-up reports for one accessory this close together are one link-up.
#:
#: The parent reports a link twice over — `ble_relay_over` and, ~0.3 s later, a
#: 252 sharing its `event_id` — and either may arrive alone. The `event_id`
#: settles it when both carry one; this window is for when they do not, and is
#: far shorter than any poll interval, so it never swallows the next session.
LINK_UP_DEDUP_SECONDS = 10.0

#: How long a relay session is taken to hold its parent when nothing says it
#: ended. The parent ends one with `ble_relay_over action 0`, and a T4 asked to
#: hold for `BLE_SESSION_HOLD_SECONDS` held one 133 s (`relay.start` to
#: `relay.over_closed` in `tests/fixtures/t4_ble_relay_and_data_get.json`),
#: others 100-130 s. 180 is clearly past that and far under
#: `DEFAULT_POLL_SECONDS`, so a lost `action 0` does not cost the next poll.
BLE_SESSION_TIMEOUT_SECONDS = 180.0

#: How often a CTW3 is asked for its drink history, at most. The first link-up
#: after it is due asks; every other one does not. Under
#: `DEFAULT_POLL_SECONDS`, so by default every poll brings the drinks in; it
#: bounds an owner's faster `poll_seconds` and repeated "Read now", where a
#: fountain whose history arrives in a form nothing here reads (a reply
#: announcing bytes, then no records) would cost a held session each time.
HISTORY_SYNC_INTERVAL_SECONDS = 900.0

#: Records stored from one relay session, at most. A record is 6 bytes and
#: PetKit's app takes a stream in batches of 32 packets, so a real session
#: carries tens to hundreds; this is far above that and only bounds what a
#: stream of garbage could write.
HISTORY_MAX_RECORDS_PER_SESSION = 5000


@dataclass
class _HistorySync:
    """One relay session's drink-history exchange with one accessory."""

    #: The cursor when this session began: a record at or before it is one a
    #: previous session already stored. Snapshotted, not live, because records
    #: of one session can arrive out of order (a resent packet).
    since: float
    #: The byte count the 212 reply announced; None until one has.
    pending: int | None = None
    received: int = 0
    stored: int = 0
    duplicates: int = 0
    skipped: int = 0
    rejected: int = 0
    #: The accessory said the stream is over (69).
    ended: bool = False
    #: Stream control the accessory sent and nothing here answers.
    control: tuple[int, ...] = ()

    @property
    def streaming(self) -> bool:
        """Records announced and not all in yet: the session is not done."""
        return bool(self.pending) and self.received < (self.pending or 0) and not self.ended


def _relay_content(params: object) -> dict:
    """The decoded `content` of a relay event, or {} for anything unreadable.

    Device input: a `content` that is not a JSON object is treated as empty
    rather than raised on.
    """
    content = params.get("content", {}) if isinstance(params, dict) else {}
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except (ValueError, TypeError):
            content = {}
    return content if isinstance(content, dict) else {}


def _event_id(params: object) -> str:
    """The `event_id` a relay event carries, as text, or "" when it has none."""
    value = params.get("event_id") if isinstance(params, dict) else None
    return value if isinstance(value, str) else ""


def update_linked_k3(device: "Device", params: dict,
                     ble_registry: "BLERegistry | None") -> "BLEDevice | None":
    """Merge K3 consumable fields piggybacked on the parent's state report.

    Transport-agnostic: the K3 spray is BLE-only and never posts anything of
    its own, so its `battery` and `liquid` ride along on the parent litter
    box's continuous state — MQTT `property/post`, HTTP `dev_state_report`,
    and the embedded `state` block of every `dev_event_report`. All three
    carry the same top-level keys, so ONE extractor covers every transport,
    for the reason `_extract_feeder_next_gen` records: a mapping added to
    only one of them works on whichever frames happen to carry it and
    silently does nothing on the other.

    A reading that arrives here is the K3's reading, so it moves the K3's own
    `last_seen` — the only clock it has, since it never sends a frame of its own
    and so is never "heard" (`BLEDevice.reports_via_parent`).

    Returns:
        The K3 BLEDevice if anything changed (the caller re-publishes it to
        HA), else None.
    """
    if not ble_registry:
        return None
    k3 = ble_registry.get_linked_k3(device.petkit_id)
    if not k3:
        return None

    updated = False
    if "battery" in params:
        k3.state.setdefault("consumables", {})["battery"] = params["battery"]
        updated = True
    if "liquid" in params:
        k3.state.setdefault("consumables", {})["liquid"] = params["liquid"]
        updated = True

    if not updated:
        return None
    k3.last_seen = time.time()
    ble_registry.mark_dirty()
    log.info("Updated K3 (id=%d) from parent device %d: battery=%s liquid=%s",
             k3.petkit_id, device.petkit_id,
             params.get("battery", "?"), params.get("liquid", "?"))
    return k3

class BLERelay:
    """Reads and writes BLE accessories through their parent's MQTT session.

    Constructed with the bridge rather than with a broker client, because both
    of the things it needs from that connection change over its lifetime: the
    client is rebound on every reconnect, and whether there is one at all
    decides whether a method does anything before it does it.

    The BLE registry and the HA publisher are both optional and both checked
    before use — an install can have no accessories and no Home Assistant.
    """

    def __init__(self, bridge: MQTTBridge, registry: DeviceRegistry,
                 ble_registry: BLERegistry | None = None,
                 ha_publisher: HAPublisher | None = None,
                 event_store: EventStore | None = None,
                 hub: EventHub | None = None,
                 link_wait_seconds: float = BLE_LINK_WAIT_SECONDS) -> None:
        self._bridge = bridge
        self._registry = registry
        self._ble_registry = ble_registry
        self._ha_publisher = ha_publisher
        #: Where a CTW3's drink records go; None stores nothing (and asks for
        #: nothing -- a history with nowhere to go is not worth a session).
        self._event_store = event_store
        self._hub = hub
        #: Per accessory, the history exchange of the session open now.
        self._history: dict[int, _HistorySync] = {}
        self._ble_poll_ts: dict[int, float] = {}
        #: Per-accessory BLE frame sequence, wrapping at a byte.
        self._ble_seq: dict[int, int] = {}
        #: Per accessory, the link-up last read on: `(event_id, when)`.
        self._link_reads: dict[int, tuple[str, float]] = {}
        #: Per accessory, the reads sent on the current link that have not been
        #: answered yet. The session is closed only once this is empty, so a
        #: status reply does not hang up on the settings reply behind it.
        self._pending_reads: dict[int, set[int]] = {}
        #: Per parent, the relay session it holds: `(accessory id, since)`.
        #: One per parent, whichever accessory it is for: see `_open_session`.
        self._sessions: dict[int, tuple[int, float]] = {}
        #: How long a write waits for the link (`BLE_LINK_WAIT_SECONDS`).
        self.link_wait_seconds = link_wait_seconds
        #: Per accessory, the relay link's state (`_LINK_*`) and the event a
        #: write waits on: set whenever the state is anything but pending.
        self._link_state: dict[int, str] = {}
        self._link_settled: dict[int, asyncio.Event] = {}

    # --- the relay link ---------------------------------------------------------

    def _link_event(self, ble_id: int) -> asyncio.Event:
        event = self._link_settled.get(ble_id)
        if event is None:
            event = self._link_settled[ble_id] = asyncio.Event()
        return event

    def _link_pending(self, ble_id: int) -> None:
        """A link attempt (or a hang-up) is under way: writes must wait."""
        self._link_state[ble_id] = _LINK_PENDING
        self._link_event(ble_id).clear()

    def _link_settle(self, ble_id: int, state: str) -> None:
        """The parent said where the link stands: release every waiting write."""
        self._link_state[ble_id] = state
        self._link_event(ble_id).set()

    async def _wait_for_link(self, ble: BLEDevice, deadline: float) -> str:
        """Wait, until `deadline` (loop time), for the link to settle.

        Returns the `_LINK_*` state it settled in, or `_LINK_PENDING` when the
        deadline passed first. A link already settled returns at once: that is
        the session this accessory is in being reused, and the `connect` that
        opened it is what cleared the last one. Never raises.
        """
        event = self._link_event(ble.petkit_id)
        if not event.is_set():
            remaining = deadline - asyncio.get_running_loop().time()
            try:
                await asyncio.wait_for(event.wait(), timeout=max(remaining, 0.0))
            except TimeoutError:
                return _LINK_PENDING
        return self._link_state.get(ble.petkit_id, _LINK_PENDING)

    def _open_session(self, device: Device) -> tuple[int, float] | None:
        """The relay session `device` still holds, as `(accessory id, since)`.

        A `connect` sent while one is open was the last thing a T4 (ESP32,
        1.652) was sent before it re-signed up as after a reboot (#106): the
        poll (every 240 s then) opened a second session on a fountain whose first had never
        been reported closed. That is a suspicion from timing, not a proven
        cause, and whether the firmware takes two sessions at once, for one
        accessory or two, is unknown — so this assumes it takes one.

        A session ends with the parent's `ble_relay_over action 0`, after
        `BLE_SESSION_TIMEOUT_SECONDS` without one, or when the parent has made
        a new MQTT connection since it opened — a reconnect is a restart of the
        whole stack, radio included.
        """
        held = self._sessions.get(device.petkit_id)
        if held is None:
            return None
        _ble_id, since = held
        if (time.time() - since >= BLE_SESSION_TIMEOUT_SECONDS
                or (device.mqtt_connected_at or 0.0) > since):
            del self._sessions[device.petkit_id]
            return None
        return held

    def _next_seq(self, ble: BLEDevice) -> int:
        """This accessory's next frame sequence number, wrapping at a byte."""
        seq = self._ble_seq.get(ble.petkit_id, 0)
        self._ble_seq[ble.petkit_id] = (seq + 1) & 0xFF
        return seq

    async def _publish_frame(self, device: Device, ble: BLEDevice,
                             cmd: int, data: str) -> None:
        """One `thing/service/ble` publish carrying an encoded frame."""
        now = int(time.time())
        envelope = {
            "method": "thing.service.ble",
            "id": str(now),
            "params": {
                "device": {"type": ble.ble_type_int, "mac": ble.wire_mac},
                "payload": {"cmd": cmd, "data": data},
                "timestamp": now,
            },
            "version": "1.0.0",
        }
        await self._bridge.publish_service(device, "ble", envelope)

    async def publish_ble_command(self, device: Device, ble: BLEDevice,
                                 cmd: int, payload: bytes) -> bool:
        """Write one framed command to an accessory, through its parent.

        The mirror of `_handle_ble_response`: `thing/service/ble` carries the
        MQTT `cmd` alongside the same `FA FC FD ... FB` frame the accessory
        answers with. The parent forwards the bytes; it does not interpret them.

        A write needs a session that is already open. Published on its own it is
        accepted by the parent, forwarded, and does nothing — confirmed on a
        CTW3 by @strxno, who saw the same frame acknowledged with a session held
        and silently ignored without one. So the session is opened first, on
        every write, and left for `_handle_ble_response` to close once a reading
        comes back.

        A session the parent already holds for THIS accessory is written into
        as it is: a second `connect` is what `_open_session` exists to prevent.
        One it holds for ANOTHER accessory refuses the write until it ends.

        And the frame waits for the link (#161). The parent acks `connect` when
        it starts connecting, not when the accessory is reached, and a frame
        sent in between is forwarded into nothing and acked anyway. So a write
        waits for `ble_relay_over(result 0)` -- or the 251/252 that stands in
        for it -- at most `link_wait_seconds`, then publishes regardless: a
        parent that reports no link-up is not proven unable to deliver, and a
        write that worked before this wait must not stop working because of it.
        A link this session already confirmed is written into at once; a
        session that ends while the write waits (our own hang-up landing) is
        re-opened once, inside the same deadline. Every way the wait can end
        unconfirmed is logged.

        Returns False when nothing could be sent, so a caller does not report
        success for a command that never left.
        """
        if not self._bridge.connected or not device.mqtt_connected:
            return False
        data = ble_command_frame(cmd, self._next_seq(ble), payload)
        if data is None:
            log.warning("No BLE opcode known for cmd %s (%s id=%d)",
                        cmd, ble.ble_type, ble.petkit_id)
            return False
        deadline = asyncio.get_running_loop().time() + self.link_wait_seconds
        link = _LINK_PENDING
        for _attempt in range(2):
            held = self._open_session(device)
            if held is None:
                if not await self._ble_connect(device, ble, action=1):
                    return False
            elif held[0] != ble.petkit_id:
                log.info("BLE cmd %d -> %s held back: parent %d is still relaying accessory %d",
                         cmd, ble.ble_type, device.petkit_id, held[0])
                return False
            link = await self._wait_for_link(ble, deadline)
            if link != _LINK_ENDED:
                break
        if link == _LINK_PENDING:
            log.warning("BLE link to %s (id=%d) not confirmed by parent %d within %.0f s - "
                        "sending cmd %d anyway", ble.ble_type, ble.petkit_id,
                        device.petkit_id, self.link_wait_seconds, cmd)
        elif link != _LINK_UP:
            log.warning("BLE link to %s (id=%d) %s on parent %d - sending cmd %d anyway",
                        ble.ble_type, ble.petkit_id,
                        "failed" if link == _LINK_FAILED else "ended",
                        device.petkit_id, cmd)
        await self._publish_frame(device, ble, cmd, data)
        log.info("BLE cmd %d -> %s (mac=%s) via parent %d",
                 cmd, ble.ble_type, ble.mac, device.petkit_id)
        return True

    async def publish_ble_read(self, device: Device, ble: BLEDevice, cmd: int) -> bool:
        """Ask an accessory to report, over the session its parent holds NOW.

        The write path's twin with one difference that is the whole point: it
        does NOT open a session first. It is sent because the parent has just
        reported the link up, and a `connect` pushed into that link would ask
        the parent to bring it up again rather than use it.

        Returns False when nothing could be sent (no broker, or `cmd` is not a
        read — `framing.BLE_READABLE`).
        """
        if not self._bridge.connected:
            return False
        data = ble_read_frame(cmd, self._next_seq(ble))
        if data is None:
            log.warning("cmd %s is not a BLE read (%s id=%d)",
                        cmd, ble.ble_type, ble.petkit_id)
            return False
        await self._publish_frame(device, ble, cmd, data)
        log.info("BLE read %s -> %s (mac=%s) via parent %d", ble_opcode_label(cmd),
                 ble.ble_type, ble.mac, device.petkit_id)
        return True

    async def _read_on_link_up(self, device: Device, ble: BLEDevice,
                               event_id: str) -> None:
        """Ask a fountain for its status and its settings, once per link-up.

        A CTW3 is asked for its light and do-not-disturb schedules as well
        (`codes.ble_link_up_reads`).

        Only an accessory with a frame decoder is asked: that is the fountains,
        and a reply nothing here can read would only be logged. Bounded twice —
        a fixed set of reads per link-up and no retry, so a fountain that does
        not answer costs those frames per poll interval rather than a parent's
        radio held busy (see `_handle_ble_response` on why a retry here would
        race the next poll).
        """
        if parser_for(ble.ble_type) is None:
            return
        now = time.time()
        last_event, last_at = self._link_reads.get(ble.petkit_id, ("", 0.0))
        if (event_id and event_id == last_event) or now - last_at < LINK_UP_DEDUP_SECONDS:
            return
        self._link_reads[ble.petkit_id] = (event_id, now)
        # A new link is a new session: whatever the last one left unfinished
        # is reported now rather than carried into this one.
        self._finish_history(ble)
        sent = set()
        for cmd in ble_link_up_reads(ble.ble_type):
            if await self.publish_ble_read(device, ble, cmd):
                sent.add(cmd)
        self._pending_reads[ble.petkit_id] = sent

    def holds(self, ble: BLEDevice) -> bool:
        """Whether this accessory's parent has a session with it now, as far as is known."""
        parent = self._registry.get(ble.link_with) if ble.link_with else None
        held = self._open_session(parent) if parent is not None else None
        return held is not None and held[0] == ble.petkit_id

    async def _handle_relay_over(self, device: Device, params: dict) -> None:
        """React to the parent reporting a BLE link up, failed, or closed.

        `ble_relay_over` is the completion of the CONNECT, not of the data
        exchange (see `_handle_ble_response`): `action 1, result 0` is the link
        up and ready, which is when the reads go out. `result 6` on `action 1`
        is a link that never came up; `action 0` is the session ending, which
        abandons whatever read was still unanswered.
        """
        if not self._ble_registry:
            return
        content = _relay_content(params)
        mac = dig(content, "device", "mac", default="")
        ble_dev = self._ble_registry.get_by_mac(mac) if isinstance(mac, str) and mac else None
        if ble_dev is None:
            return
        action = to_int(content.get("action"), None)
        result = to_int(content.get("result"), None)
        if action == 1 and result == 0:
            self._link_settle(ble_dev.petkit_id, _LINK_UP)
            await self._read_on_link_up(device, ble_dev, _event_id(params))
        elif action == 1:
            self._link_settle(ble_dev.petkit_id, _LINK_FAILED)
            log.info("%s (id=%d): parent %d could not bring the BLE link up (result %s)",
                     ble_dev.ble_type.upper(), ble_dev.petkit_id, device.petkit_id, result)
        elif action == 0:
            self._link_settle(ble_dev.petkit_id, _LINK_ENDED)
            self._pending_reads.pop(ble_dev.petkit_id, None)
            self._finish_history(ble_dev)
            held = self._sessions.get(device.petkit_id)
            if held is not None and held[0] == ble_dev.petkit_id:
                del self._sessions[device.petkit_id]

    async def _handle_relay_start(self, device: Device, params: dict) -> None:
        """Note a relay session the parent reports opening (`action 1`).

        Ours are noted when the `connect` goes out; this also catches one we
        did not ask for (proxy mode relays the real cloud's `connect` down),
        and restarts the clock at the parent's own start.
        """
        if not self._ble_registry:
            return
        content = _relay_content(params)
        if to_int(content.get("action"), None) != 1:
            return
        mac = dig(content, "device", "mac", default="")
        ble_dev = self._ble_registry.get_by_mac(mac) if isinstance(mac, str) and mac else None
        if ble_dev is not None:
            self._sessions[device.petkit_id] = (ble_dev.petkit_id, time.time())
            # Connecting, not connected: a write waits for relay_over.
            self._link_pending(ble_dev.petkit_id)

    async def request_ble_reading(self, device: Device, ble: BLEDevice) -> bool:
        """Ask the parent for a reading from this accessory, right now.

        Bypasses the poll throttle on purpose: this exists for the moment
        somebody is standing in front of the panel asking "is it alive", and
        making them wait up to half an hour for the timer is the opposite of an
        answer. The throttle is then re-armed so the periodic loop does not
        immediately ask again.

        Held to the poll's own rule (`non_k3_for_parent`): only an accessory in
        this parent's relay list is asked for. A K3 is in no relay list — a
        `connect` for one names `type: 0`, a scan for a device the parent was
        never told about — and it reports inside its parent's state anyway.

        And to `_open_session`: a session already open for this accessory is
        the reading on its way, so nothing is sent and the answer is yes; one
        open for another accessory is a no until it ends.
        """
        if not self._bridge.connected or not self._ble_registry or not device.mqtt_connected:
            return False
        relayed = {b.petkit_id for b in self._ble_registry.non_k3_for_parent(device.petkit_id)}
        if ble.petkit_id not in relayed:
            return False
        held = self._open_session(device)
        if held is not None:
            return held[0] == ble.petkit_id
        if not await self._ble_connect(device, ble, action=1):
            return False
        self._ble_poll_ts[ble.petkit_id] = time.time()
        return True

    async def poll_ble_loop(self, period: float = 30.0) -> None:
        """Ask every paired accessory's parent for a reading, forever.

        An accessory reports only while its parent holds a BLE session open.
        A T4 opens one by itself every four hours (`WIRE_INTERVAL`), and no
        other parent has been seen to. Until this existed
        the only thing that asked was the handler for the parent's own
        `property/post`, which meant an accessory paired to a FEEDER never
        reported at all: a feeder does not send that topic. Its owner saw an
        accessory that paired, appeared in Home Assistant, and stayed unknown.

        A timer rather than a reaction, because it is the only trigger that
        does not depend on the parent having something of its own to say. It is
        OURS: PetKit's cloud keeps no such timer, it asked for a session 7
        times in 8 days of capture. So it must stay slow.
        `_poll_ble_accessories` holds each accessory's `poll_every`, so this
        loop can tick often without talking often; `period` is only how finely
        those intervals are honoured.
        """
        while True:
            try:
                await asyncio.sleep(period)
                if not self._bridge.connected or not self._ble_registry:
                    continue
                for ble in self._ble_registry.all():
                    if not ble.link_with:
                        continue
                    parent = self._registry.get(ble.link_with)
                    if parent is not None:
                        await self._poll_ble_accessories(parent)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad poll must not end the loop
                log.exception("BLE poll loop")

    async def _ble_connect(self, device: Device, ble: BLEDevice, action: int) -> bool:
        """Open (`action=1`) or close (`action=0`) the parent's BLE session.

        `thing.service.connect` is the only way to have an accessory report when
        we want it to: a parent left alone opens a session every four hours at
        best (`WIRE_INTERVAL`). Closing matters too — an accessory whose session
        is never ended keeps the parent's radio busy between readings.

        Nothing is sent to a parent that is not on MQTT: it is subscribed to
        nothing, so the publish would vanish. Nor is a session opened while the
        parent still holds one (`_open_session`); closing ours does not end it
        here either — the parent's own `ble_relay_over action 0` does.

        Returns:
            True if the frame went out.
        """
        if not self._bridge.connected or not device.mqtt_connected:
            return False
        if action and self._open_session(device) is not None:
            return False
        now = int(time.time())
        envelope = {
            "method": "thing.service.connect",
            "id": str(now),
            "params": {
                "connect_action": action,
                # How long to HOLD the session open, in seconds. Without it the
                # parent opens the radio and lets it go again before the
                # accessory has said anything useful: a CTW3 answers a bare
                # open with a short 251/252 and only then does its own run-info
                # pass, so the status arrives after the window we were giving
                # it. 30 is what @strxno confirmed on hardware; the unit is
                # inferred from the value working, not from a capture of the
                # field being varied.
                **({"time": BLE_SESSION_HOLD_SECONDS} if action else {}),
                "device": {"type": ble.ble_type_int, "mac": ble.wire_mac},
                "timestamp": now,
            },
            "version": "1.0.0",
        }
        # Before the publish, so a relay_over handled the moment it is out is
        # never cleared by this. A hang-up is pending too: the session is ours
        # to write into again only once the parent's `action 0` says it ended.
        self._link_pending(ble.petkit_id)
        if not await self._bridge.publish_service(device, "connect", envelope):
            return False
        if action:
            self._sessions[device.petkit_id] = (ble.petkit_id, time.time())
        log.info("BLE %s -> %s (mac=%s) via parent %d",
                 "connect" if action else "disconnect",
                 ble.ble_type, ble.mac, device.petkit_id)
        return True

    async def publish_relay_update(self, device: Device) -> bool:
        """Tell a parent its accessory list has changed, so it refetches now.

        `dev_ble_device` answers with `nextTick: 3600`, and the parent honours
        it: pair an accessory and it is an HOUR before that parent knows to scan
        for the MAC. Everything downstream looks broken for that hour — the poll
        pushes `thing/service/connect` for an accessory the parent was never
        told about, and nothing comes back, which is indistinguishable from a
        wrong scan type or a bad MAC.

        `update_action: 1` is the trigger, and any other value (or no field at
        all) is logged by the firmware and ignored. Confirmed on a T5: the
        publish is followed immediately by a `GET /6/t5/dev_ble_device`.
        Reported by @strxno.

        Returns False when nothing could be sent, so a caller does not report a
        refresh that never left.
        """
        if not self._bridge.connected:
            return False
        now = int(time.time())
        envelope = {
            "method": "thing.service.ble_relay_update",
            "id": str(now),
            "params": {"update_action": 1},
            "version": "1.0.0",
        }
        await self._bridge.publish_service(device, "ble_relay_update", envelope)
        log.info("BLE relay list refresh -> parent %d", device.petkit_id)
        return True

    async def _poll_ble_accessories(self, device: Device) -> None:
        """Ask the parent to open a BLE relay session for each linked accessory
        so it starts posting ble_response frames. Without this poll the parent
        never relays W5 data. Throttled per accessory (`BLEDevice.poll_every`).

        Mirrors localkit ServiceConnect (thing/service/connect, connect_action=1).

        An accessory whose `connect` was held back (`_ble_connect`) keeps its
        old timestamp, so the next tick tries again rather than a whole
        interval later.

        One the server reads over its own Bluetooth (`ble_direct.py`) is left
        alone, or the two would keep each other off it: it takes one connection
        at a time and a session here holds it for two minutes. Only once that
        has brought nothing for two intervals is the parent asked again.
        """
        if not self._bridge.connected or not self._ble_registry or not device.mqtt_connected:
            return
        # `non_k3_for_parent`, not `get_linked`: a K3 is never in the relay list
        # at all (it travels inside the parent's own device_info), so asking a
        # parent to open a BLE session for one sent a `connect` with `type: 0`.
        linked = self._ble_registry.non_k3_for_parent(device.petkit_id)
        if not linked:
            return
        now = time.time()
        for ble in linked:
            if now - self._ble_poll_ts.get(ble.petkit_id, 0) < ble.poll_every:
                continue
            if ble.direct and now - ble.last_seen < 2 * ble.poll_every:
                continue
            if await self._ble_connect(device, ble, action=1):
                self._ble_poll_ts[ble.petkit_id] = now

    def _update_linked_k3(self, device: Device, params: dict) -> BLEDevice | None:
        """Merge K3 consumable fields piggybacked on the parent's property post.

        Thin wrapper around :func:`update_linked_k3` — every transport now
        reaches the same helper, this is only kept for the MQTT call site's
        readability. See the free function for the full contract.
        """
        return update_linked_k3(device, params, self._ble_registry)

    async def _handle_ble_response(self, device: Device, params: dict) -> None:
        """Apply one relayed BLE frame to the accessory it came from.

        The accessory is identified by MAC, not by the relaying parent: the
        same W5 can in principle be reachable through more than one WiFi
        device, and the MAC is the only stable key in the frame. That is not
        hypothetical: one D4SH in the 2026-08-11 capture relays two separate
        type-14 fountains.

        TWO THINGS TO KNOW, both visible in that capture:

        * `ble_relay_over` is the completion of the CONNECT, not of the data
          exchange. The order is `connect(1)` -> `ble_relay_start(action=1)`
          -> `ble_relay_over(result=0)` -> and only THEN the response frames.
          Anything that treats `relay_over` as the end of a session would cut
          off everything it was opened for -- and a write sent before it is
          lost, which is why `publish_ble_command` waits for it.
        * A failed write is not retried. `result=6` on `action=1` means the
          link never came up (73 of 1081 attempts), and the one `cmd 221`
          write in that capture hit it: the frame was correct, the session
          died 38 seconds later, and all 237 subsequent reads still showed the
          setting unchanged. Nothing noticed. A retry belongs here, but it has
          to be bounded -- this loop already opens a session per accessory per
          poll, and a retry that races the next poll would leave the parent's
          radio permanently busy.
        """
        if not self._ble_registry:
            return

        content = _relay_content(params)

        ble_mac = dig(content, "device", "mac", default="")

        ble_dev = (self._ble_registry.get_by_mac(ble_mac)
                   if isinstance(ble_mac, str) and ble_mac else None)
        if not ble_dev:
            log.debug("BLE response with no matching accessory (mac=%s)", ble_mac)
            return

        # Heard, whatever it said: the frame came from this MAC through its
        # parent, which is proof of the pairing even when nothing decodes.
        ble_dev.last_heard = time.time()
        self._ble_registry.mark_dirty()

        # Coerced here, once: the JSON `cmd` is device input, and a list there
        # reached a set lookup below and raised for the whole bridge.
        frames = [(to_int(cmd, None), data) for cmd, data in _iter_ble_frames(content)]
        parse = parser_for(ble_dev.ble_type)
        fragment = parse(content) if parse is not None else {}
        history = (parse_ctw3_history(content) if ble_dev.ble_type in BLE_HISTORY_SYNC_TYPES
                   else HistoryFrames())
        if history:
            await self._apply_history(device, ble_dev, history)
        if fragment:
            for section, vals in fragment.items():
                ble_dev.state.setdefault(section, {}).update(vals)
            ble_dev.last_seen = time.time()
            await record_alerts(self._event_store, ble_dev, fragment.get("states"),
                                hub=self._hub, parent_id=device.petkit_id)
            self._ble_registry.mark_dirty()
            log.info("Decoded %s (id=%d) from parent %d: %s",
                     ble_dev.ble_type.upper(), ble_dev.petkit_id,
                     device.petkit_id, json.dumps(fragment)[:120])
        elif not history:
            # Not a status frame, or one we cannot read. Either way, name what
            # came back: a write is answered with a bare `01` on its own cmd,
            # or a short 251/252, and dropping those in silence left "the
            # switch flipped back" as the only symptom of a frame the accessory
            # did not accept.
            replies = [(cmd, bytes(data).hex() or "(empty)") for cmd, data in frames]
            if replies:
                log.info("%s (id=%d) replied: %s", ble_dev.ble_type.upper(),
                         ble_dev.petkit_id,
                         ", ".join(f"{ble_opcode_label(c)} {d}" for c, d in replies))
            else:
                log.info("%s ble_response not decodable yet (id=%d) - turn capture on in the "
                         "panel (Maintenance -> Live traffic) to collect frames",
                         ble_dev.ble_type.upper(), ble_dev.petkit_id)

        # A 251/252 is the accessory's side of a link-up. It shares its
        # `event_id` with the parent's `ble_relay_over`, so whichever of the two
        # arrives first sends the reads and the other is recognised as the same
        # link-up.
        if any(cmd in BLE_LINK_NOTICES for cmd, _ in frames):
            self._link_settle(ble_dev.petkit_id, _LINK_UP)
            await self._read_on_link_up(device, ble_dev, _event_id(params))

        # Hang up only once a reading is actually in. A session is also
        # answered with frames that are not status — a bare `01` write ack, a
        # short 251/252 — and closing on those cut the radio before the
        # accessory got to its run-info pass, which is most of why a CTW3 was so
        # hard to get anything out of. The hold above bounds the session, so
        # leaving it open costs a fixed number of seconds rather than for ever.
        #
        # And not while a read sent on this link is still unanswered: the
        # status and the settings come back as separate replies, and hanging up
        # on the first loses the second. A 230 carries both blocks.
        #
        # A CTW3 whose reads have all been answered on this link is asked for
        # its history before the hang-up, the order PetKit's app asks in; the
        # 212 then becomes the read the session waits on. A reply announcing
        # records keeps the session open until they are in (or the accessory
        # says the stream is over, or the parent hangs up) -- hanging up on the
        # announcement would cut off what it announced.
        pending = self._pending_reads.get(ble_dev.petkit_id)
        answered = {cmd for cmd, _ in frames}
        if pending:
            if fragment:
                pending -= answered
                if CMD_DEVICE_STATUS in answered:
                    # A 230 answers the status and settings reads, and only
                    # those: not the 212 -- a CTW3 pushes one unasked right
                    # after the history request, and clearing everything hung
                    # up 0.3 s after asking, before the reply could come
                    # (#126) -- and not the schedules either.
                    pending -= {CMD_GET_STATE, CMD_GET_CONFIG}
            if history.pending is not None:
                pending.discard(BLE_HISTORY_SYNC_CMD)
        # History progress ends a session only once a 212 reply has said how
        # much to expect. Records nobody here announced are a sync somebody
        # else runs -- the real cloud's, in proxy mode -- and hanging up on
        # those would cut it off halfway.
        sync = self._history.get(ble_dev.petkit_id)
        announced = sync is not None and sync.pending is not None
        progressed = bool(fragment) or (announced and bool(history))
        if progressed and not pending:
            if pending is not None and fragment and await self._ask_history(device, ble_dev):
                pass
            elif sync is not None and sync.streaming:
                pass
            else:
                self._pending_reads.pop(ble_dev.petkit_id, None)
                await self._ble_connect(device, ble_dev, action=0)

        if self._ha_publisher:
            await self._ha_publisher.publish_ble_discovery(ble_dev)
            await self._ha_publisher.publish_ble_state(ble_dev)

    # --- the drink history -----------------------------------------------------

    async def _ask_history(self, device: Device, ble: BLEDevice) -> bool:
        """Send a CTW3 its 212, if this session has not and the interval allows.

        Into the session the link-up reads were sent on, never a new one: the
        fountain has just shown it answers on this link. Bounded three ways --
        one per session (`_history` holds this session's exchange), one per
        `HISTORY_SYNC_INTERVAL_SECONDS` (persisted, so a restart does not ask
        again at once), and none at all with no store to put records in.

        Returns:
            True if the request went out, which makes it the read the session
            now waits on.
        """
        if (ble.ble_type not in BLE_HISTORY_SYNC_TYPES or self._event_store is None
                or ble.petkit_id in self._history):
            return False
        now = time.time()
        history = ble.history if isinstance(ble.history, dict) else {}
        asked_at = to_float(history.get("asked_at"), 0.0) or 0.0
        if 0.0 <= now - asked_at < HISTORY_SYNC_INTERVAL_SECONDS:
            return False
        if not await self.publish_ble_read(device, ble, BLE_HISTORY_SYNC_CMD):
            return False
        self._history[ble.petkit_id] = _HistorySync(since=history_cursor(ble))
        ble.history = {**history, "asked_at": now}
        if self._ble_registry is not None:
            self._ble_registry.mark_dirty()
        self._pending_reads[ble.petkit_id] = {BLE_HISTORY_SYNC_CMD}
        return True

    async def _apply_history(self, device: Device, ble: BLEDevice,
                             frames: HistoryFrames) -> None:
        """Store what one `ble_response` carried of a CTW3's history.

        Records arrive whether or not we asked -- in proxy mode the real cloud
        may run the exchange itself -- and are stored either way: a drink is a
        drink. They go through `devices/ble/history.py::store_drink_records`,
        the path a phone's upload takes too, so a record seen both ways is one
        row: one drinking row on the ACCESSORY's id, deduplicated by the
        fountain's own timestamp. A record at or before the cursor this session
        started from is skipped without a write, and the cursor then moves to
        the newest record stored, never past now.

        Never raises: a store that fails loses this batch, logged, and the
        relay carries on.
        """
        sync = self._history.get(ble.petkit_id)
        if sync is None:
            sync = self._history[ble.petkit_id] = _HistorySync(since=history_cursor(ble))
        name = f"{ble.ble_type.upper()} (id={ble.petkit_id})"

        if frames.pending is not None:
            sync.pending = frames.pending
            ble.history = {**(ble.history or {}), "pending_bytes": frames.pending}
            if self._ble_registry is not None:
                self._ble_registry.mark_dirty()
            log.info("%s: %d bytes of drink history waiting (about %d records)",
                     name, frames.pending, frames.pending // CTW3_RECORD_LEN)
        sync.received += frames.data_bytes
        sync.rejected += frames.rejected
        if frames.control:
            sync.control += tuple(frames.control)
            sync.ended = sync.ended or CMD_STREAM_END in frames.control
            log.info("%s sent history stream control %s, which nothing here answers",
                     name, ", ".join(ble_opcode_label(c) for c in frames.control))

        if not frames.records:
            return
        result = await store_drink_records(
            self._event_store, ble, frames.records, since=sync.since,
            limit=max(HISTORY_MAX_RECORDS_PER_SESSION - sync.stored - sync.duplicates, 0))
        sync.skipped += result.skipped
        if result.dropped:
            log.warning("%s: %d drink records past this session's cap of %d dropped",
                        name, result.dropped, HISTORY_MAX_RECORDS_PER_SESSION)
        if result.failed:
            return
        sync.stored += result.stored
        sync.duplicates += result.duplicates
        if result.cursor_moved and self._ble_registry is not None:
            self._ble_registry.mark_dirty()
        announce_drinks(self._hub, ble, result, parent_id=device.petkit_id)

    def _finish_history(self, ble: BLEDevice) -> None:
        """Close this session's history exchange, saying how it ended.

        The one place a reply announcing records that never came is reported:
        that is a fountain waiting on the rest of the stream, and what a capture
        of this session would show is exactly what finishes the protocol.
        """
        sync = self._history.pop(ble.petkit_id, None)
        if sync is None:
            return
        name = f"{ble.ble_type.upper()} (id={ble.petkit_id})"
        if sync.pending and sync.received < sync.pending and not sync.ended:
            log.warning(
                "%s announced %d bytes of drink history and %d arrived before the "
                "session ended. PetKit's app follows a 212 with a stream setting "
                "(cmd 80) and acknowledges every batch (67, 69); none of that is "
                "sent here. A capture of this session (Maintenance -> Live traffic) is what "
                "would settle it.", name, sync.pending, sync.received)
        elif sync.stored or sync.duplicates or sync.skipped or sync.rejected:
            log.info("%s history session: %d stored, %d already held, %d before the "
                     "cursor, %d rejected", name, sync.stored, sync.duplicates,
                     sync.skipped, sync.rejected)
