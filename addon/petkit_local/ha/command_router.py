"""CommandRouter — the direction Home Assistant writes in.

Everything Home Assistant publishes to `petkit-local/{device_id}/cmd/{suffix}`
lands here: it is resolved to the entity that was discovered under that suffix,
turned into a device command (`ha/commands.py`), and delivered — over MQTT when
the device holds a session, else queued for its next HTTP heartbeat. A BLE
accessory has an HA identity of its own but no session at all, so its writes go
out as frames through the WiFi device that relays for it.

It publishes nothing itself. The one connection to HA's broker belongs to
`ha/publisher.py`, which owns this router, feeds it the messages off its own
subscription, and is called back for the optimistic state that keeps a control
from snapping back before the device confirms.
"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, AsyncIterable, Iterable

from petkit_local.devices.ble import ble_command_for
from petkit_local.ha.commands import Refused, check_number_bounds, handle_ha_command
from petkit_local.utils.coerce import to_int
from petkit_local.utils.logtext import excerpt

if TYPE_CHECKING:
    from petkit_local.devices.base import Device
    from petkit_local.devices.ble import BLEDevice, BLERegistry
    from petkit_local.devices.registry import DeviceRegistry
    from petkit_local.ha.publisher import HAPublisher
    from petkit_local.mqtt.bridge import MQTTBridge

log = logging.getLogger(__name__)

# A retained command payload can be arbitrarily large — bound what is logged.
PAYLOAD_LOG_CHARS = 120


def ble_command_value(entity: Any, payload: str) -> int | None:
    """An HA command payload as the integer an accessory's frame carries.

    Switches arrive as ON/OFF, selects as one of their labels, numbers as a
    decimal string. Anything else returns None rather than a default: a write
    to a fountain is not worth guessing at.

    A button has no value at all — HA publishes the entity key as its
    `payload_press` — so it is answered with 0, which the command builder for a
    button never reads.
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
        if text in (entity.options or []):
            index = list(entity.options).index(text)
            values = entity.option_values or list(range(len(entity.options)))
            # `option_values` are not necessarily numbers — the W7H's voice
            # language maps its labels to "en_US"/"zh_CN" — and an accessory
            # frame carries a byte. No Bluetooth model publishes such a select
            # today; coercing rather than `int()` keeps that a None instead of
            # an exception mid-publish if one ever does.
            return to_int(values[index], None)
        return None
    return to_int(text, None)


def build_ble_command(ble_dev: BLEDevice, entity: Any, value: int) -> tuple[int, bytes]:
    """`(cmd, payload)` for one accessory entity, its declared bounds checked first.

    The one way an entity write becomes a frame — Home Assistant's, the panel's
    and the phone app's — so all three refuse the same values: a number outside
    its `min_value`/`max_value` (a CTW3's battery times are PetKit's own
    ranges), then whatever `ble_command_for` refuses (a block never reported, a
    CTW3 mode write on battery).

    Raises:
        Refused: as above; nothing is sent.
    """
    if entity.component == "number":
        check_number_bounds(entity, value)
    return ble_command_for(ble_dev, entity.key, value)


def reflect_ble_write(ble_dev: BLEDevice, entity: Any, value: int) -> None:
    """Show a write an accessory was sent as its state, before it confirms it.

    Optimistic, like a real device's: the accessory acknowledges the write but
    its next status is what actually confirms it, and that is a poll away.
    Reflecting immediately keeps the control from snapping back. Home
    Assistant's writes and the phone app's both land here.

    A button has no state to reflect — and no `value_path`, so writing one
    anyway would file it under the empty string. The leading segment names the
    block the accessory's parser fills (`states` or `consumables`, see
    devices/ble/), so the reflection has to land in that one; an unsectioned
    path is a `states` field.
    """
    if entity.value_path:
        section, _, field = entity.value_path.rpartition(".")
        ble_dev.state.setdefault(section or "states", {})[field] = value


#: What `deliver_command` did with a command.
DELIVERED_MQTT = "mqtt"
DELIVERED_QUEUED = "queued"


async def deliver_command(device: Device, suffix: str, envelope: Any,
                          sink: MQTTBridge | None) -> str:
    """Deliver one built command: real-time over MQTT if the device has a
    session, else queued for its next HTTP heartbeat poll.

    Home Assistant's writes and the phone app's take this one path. A failed
    publish falls back to the queue rather than failing the write — the device
    picks the command up either way — so the answer is what actually happened:
    `DELIVERED_MQTT` (published to the broker) or `DELIVERED_QUEUED`.
    """
    if sink is not None and device.mqtt_connected:
        try:
            await sink.publish_to_device(device, suffix, envelope)
            return DELIVERED_MQTT
        except Exception as e:
            log.warning("MQTT delivery failed for device %d, queuing for heartbeat: %s",
                        device.petkit_id, e)
    else:
        log.info("Device %d not on MQTT, queuing command for HTTP heartbeat", device.petkit_id)
    device.queue_command(envelope, suffix)
    return DELIVERED_QUEUED


def _command_target(topic: str) -> tuple[int, str] | None:
    """`(device_id, suffix)` of a `petkit-local/{id}/cmd/{suffix}` topic, else None."""
    parts = topic.split("/")
    if len(parts) != 4 or parts[0] != "petkit-local" or parts[2] != "cmd":
        return None
    device_id = to_int(parts[1], None)
    if device_id is None:
        return None
    return device_id, parts[3]


class CommandRouter:
    """Applies Home Assistant's writes to devices and BLE accessories.

    `_entity_index` is the routing table for the reverse direction: it is
    rebuilt by `publish_discovery`, so an entity that has never been published
    cannot be commanded — which is the intended behaviour, since HA cannot show
    a control it was never told about.
    """

    def __init__(self, publisher: HAPublisher, registry: DeviceRegistry,
                 ble_registry: BLERegistry | None = None) -> None:
        """Wire the router to the publisher that owns it.

        Args:
            publisher: Called back for the optimistic state publish that
                follows an applied command.
            registry: Resolves a command's device id; a topic naming an id it
                does not hold is an accessory's.
            ble_registry: Omit when the install has no BLE accessories — a
                command for one is then logged and dropped.
        """
        self._publisher = publisher
        self._registry = registry
        self._ble_registry = ble_registry
        # device_id -> {entity.unique_id_suffix: EntityDef}, for routing commands
        self._entity_index: dict[int, dict] = {}
        # Optional real-time downstream sink (the MQTT bridge). Used to push
        # settings changes to the device as Aliyun property.set messages.
        self._command_sink: MQTTBridge | None = None
        #: BLE writes in flight off `consume_commands`, held so none is
        #: garbage-collected mid-wait, and one lock per accessory so two writes
        #: to it still go out in the order HA sent them (#161).
        self._ble_tasks: set[asyncio.Task[None]] = set()
        self._ble_locks: dict[int, asyncio.Lock] = {}

    def set_command_sink(self, sink: MQTTBridge) -> None:
        """Wire the MQTT bridge so HA setting changes reach the device in real time."""
        self._command_sink = sink

    def clear_entities(self, device_id: int) -> None:
        """Drop a device's command-routing index, e.g. on device deletion."""
        self._entity_index.pop(device_id, None)

    def set_entities(self, device_id: int, entities: Iterable[Any]) -> None:
        """Record which of a device's entities can be written to, by suffix.

        Called from the publisher's discovery passes, which is what makes the
        index track exactly what Home Assistant has been told about.
        """
        self._entity_index[device_id] = {
            e.unique_id_suffix: e for e in entities if e.is_settable}

    async def consume_commands(self, messages: AsyncIterable[Any],
                               fatal: tuple[type[BaseException], ...] = ()) -> None:
        """Dispatch HA commands, surviving a failure on any single one.

        Reconnecting costs a full rediscovery of every entity of every device,
        so one unparseable command payload must not be allowed to trigger it.

        Args:
            messages: Async iterable of aiomqtt messages.
            fatal: Exception types that mean the connection itself is gone and
                must therefore propagate to the reconnect handler.
        """
        async for message in messages:
            ble_id = self._ble_target(message)
            if ble_id is not None:
                self._dispatch_ble_write(ble_id, message)
                continue
            try:
                await self.handle_command(message)
            except asyncio.CancelledError:
                raise  # shutdown, not a bad command
            except fatal:
                raise
            except Exception:
                log.exception("Dropped HA command on %s: %s", message.topic,
                              excerpt(getattr(message, "payload", b""), PAYLOAD_LOG_CHARS))

    def _ble_target(self, message: Any) -> int | None:
        """The accessory id a command is for, or None for anything else.

        An id the device registry does not hold is an accessory's (see
        `handle_command`); an unknown one is still dispatched as one, and
        `handle_command` logs it there.
        """
        target = _command_target(str(message.topic))
        if target is None or self._registry.get(target[0]) is not None:
            return None
        return target[0]

    def _dispatch_ble_write(self, ble_id: int, message: Any) -> None:
        """Run one accessory command off the consume loop.

        A BLE write waits for its parent to report the accessory linked
        (`mqtt/ble_relay.py::BLE_LINK_WAIT_SECONDS`, up to 20 s), and awaited
        inline that wait held up every HA command behind it, for every device.
        Tasks for one accessory take its lock in the order they were created
        (asyncio runs new tasks FIFO and `Lock` wakes waiters FIFO), so its
        writes still leave in order; other accessories and devices do not wait.
        """
        lock = self._ble_locks.setdefault(ble_id, asyncio.Lock())
        task = asyncio.create_task(self._run_ble_write(lock, message),
                                   name=f"ble-write-{ble_id}")
        self._ble_tasks.add(task)
        task.add_done_callback(self._ble_tasks.discard)

    async def _run_ble_write(self, lock: asyncio.Lock, message: Any) -> None:
        """One dispatched accessory command; never lets an exception escape."""
        async with lock:
            try:
                await self.handle_command(message)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Dropped HA command on %s: %s", message.topic,
                              excerpt(getattr(message, "payload", b""), PAYLOAD_LOG_CHARS))

    async def drain_ble_writes(self) -> None:
        """Wait for every dispatched accessory command to finish."""
        while self._ble_tasks:
            await asyncio.gather(*list(self._ble_tasks), return_exceptions=True)

    async def _handle_ble_command(self, ble_id: int, entity: Any, message: Any) -> None:
        """Apply one HA command to a BLE accessory, through its parent.

        Three things have to line up and any of them can be absent: the
        accessory must still be paired, the parent it is relayed by must be a
        registered device, and the accessory must have reported enough of its
        own state for the frame to be built (every write restates a whole
        block). Each is logged by name rather than collapsed into one failure,
        because from Home Assistant they look identical: the switch flips back
        and nothing happens.
        """
        ble_dev = self._ble_registry.get(ble_id) if self._ble_registry else None
        if ble_dev is None:
            log.warning("Command for unknown accessory %d", ble_id)
            return
        parent = self._registry.get(ble_dev.link_with)
        if parent is None:
            log.warning("Accessory %d has no registered parent (link_with=%s)",
                        ble_id, ble_dev.link_with)
            return
        if self._command_sink is None:
            log.warning("No MQTT bridge; cannot reach accessory %d", ble_id)
            return

        raw = message.payload
        payload = raw.decode(errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        value = ble_command_value(entity, payload)
        if value is None:
            log.warning("Unusable value %r for %s on accessory %d",
                        payload, entity.key, ble_id)
            return

        try:
            cmd, frame_payload = build_ble_command(ble_dev, entity, value)
        except Refused as exc:
            log.warning("Refused %s on accessory %d: %s", entity.key, ble_id, exc)
            return

        sent = await self._command_sink.publish_ble_command(
            parent, ble_dev, cmd, frame_payload)
        if not sent:
            return
        reflect_ble_write(ble_dev, entity, value)
        if self._ble_registry:
            self._ble_registry.mark_dirty()
        await self._publisher.publish_ble_state(ble_dev)

    async def handle_command(self, message: Any) -> None:
        """Apply one HA command published to petkit-local/{device_id}/cmd/{suffix}.

        A topic that doesn't fit that shape is dropped without a word (the
        wildcard subscription can match anything), while an unknown device or
        entity is logged — that one means HA and the registry disagree.
        """
        topic = str(message.topic)
        target = _command_target(topic)
        if target is None:
            return
        device_id, suffix = target

        device = self._registry.get(device_id)
        entity = self._entity_index.get(device_id, {}).get(suffix)
        if entity is None:
            log.warning("Command for unknown entity '%s' on device %d", suffix, device_id)
            return

        if device is None:
            # Not a real device: an accessory has an HA identity of its own but
            # lives in the BLE registry, and its commands travel through the
            # parent that relays for it.
            await self._handle_ble_command(device_id, entity, message)
            return

        raw = message.payload
        try:
            payload = raw.decode() if isinstance(raw, (bytes, bytearray)) else str(raw)
        except UnicodeDecodeError:
            # Not mojibake-repaired on purpose: a `text` entity would persist the
            # replacement characters into device config and serve them back.
            log.warning("Ignoring non-UTF-8 HA command on %s: %s", topic,
                        excerpt(raw, PAYLOAD_LOG_CHARS))
            return
        log.info("HA command %s=%s for device %d", suffix,
                 excerpt(payload, PAYLOAD_LOG_CHARS), device_id)

        try:
            result = handle_ha_command(device, entity, payload)
        except Refused as exc:
            # HA bounds its own number controls, so this is a command that came
            # from somewhere else on the topic. Log and drop: the entity keeps
            # its old value and the next state publish puts HA back in step.
            log.warning("Refused HA command on %s: %s", topic, exc)
            return

        if result:
            await deliver_command(device, *result, self._command_sink)

        # Reflect optimistic state and persist.
        self._registry.mark_dirty()
        await self._publisher.publish_state(device)
