"""HAPublisher — the add-on's one connection to Home Assistant's MQTT broker.

Everything Home Assistant ever sees about a PetKit device passes through here:
retained discovery configs, retained state and availability, momentary event
entities, per-pet virtual devices, and the reverse direction — HA's writes on
`petkit-local/+/cmd/+`, routed back to the device.

Note the two distinct brokers this codebase talks to. The EMBEDDED broker
(`mqtt/broker.py`) is where the physical device connects with its Aliyun
credentials; the HA broker addressed here is usually Mosquitto in a separate
add-on. They are never the same connection, which is why a device command may
have to travel HA broker -> this class -> `mqtt/bridge.py` -> embedded broker.

The connection is treated as unreliable by design: `start()` reconnects
forever, and because a reconnect costs a full rediscovery of every entity of
every device, a single bad command must not be allowed to cause one (see
`ha/command_router.py`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from petkit_local.devices import defaults
from petkit_local.devices.base import Device
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.ha.categories import get_entities_for_device, get_retired_entities_for_device
from petkit_local.ha.command_router import CommandRouter
from petkit_local.ha.entities.ble import get_ble_entities
from petkit_local.ha.entities.pet import PET_SENSORS
from petkit_local.ha.discovery import (STATUS_TOPIC, EntityDef, build_discovery_payload,
                                       discovery_topic)
from petkit_local.devices.state_parsers import apply_consumable_state
from petkit_local.events.normalize import (MQTT_ENVELOPE_KEYS, apply_feed_plan_state,
                                           roll_feed_state_day)
from petkit_local.ha.commands import LOCAL_DEFAULTS, ai_state, multi_config_texts
from petkit_local.ha.compact_feed import feed_schedule_text
from petkit_local.utils.const import DEVICE_NAMES
from petkit_local.utils.jsonio import read_bytes

if TYPE_CHECKING:
    from petkit_local.ai.pets import PetRegistry
    from petkit_local.devices.ble import BLEDevice, BLERegistry
    from petkit_local.events.store import EventStore
    from petkit_local.mqtt.bridge import MQTTBridge
    from petkit_local.web.hub import EventHub

log = logging.getLogger(__name__)


#: How long shutdown waits for the broker to take the final `offline`.
STOP_PUBLISH_TIMEOUT_SECONDS = 3.0


def ha_model(device: Device) -> str:
    """The HA device `model` for a device: its product name, generation included.

    Empty for a codename with no product name, which `build_discovery_payload`
    turns into the upper-cased codename, as every device showed before.
    """
    return device.model_name if device.device_type in DEVICE_NAMES else ""


def ha_ble_model(ble_dev: BLEDevice) -> str:
    """`ha_model` for a Bluetooth accessory: "EverSweet Max 2" once its
    generation is known (`BLEDevice.generation`), its codename's name before."""
    return ble_dev.model_name if ble_dev.ble_type in DEVICE_NAMES else ""


class HAPublisher:
    """Publishes devices to Home Assistant over MQTT and applies HA's commands.

    One instance per process, owning one aiomqtt connection to the HA broker.
    Every `publish_*` method is a no-op while that connection is down — losing
    a state update is harmless (the next report re-publishes it, and everything
    that matters is published retained), whereas raising would propagate into
    HTTP handlers and the MQTT bridge that call these from their own paths.

    The other direction — what HA writes back — is `ha/command_router.py`,
    which this class owns, subscribes for and hands its messages to.
    """

    def __init__(self, registry: DeviceRegistry, config: dict[str, Any],
                 ble_registry: BLERegistry | None = None,
                 hub: EventHub | None = None) -> None:
        """Capture the HA broker settings; nothing connects until `start()`.

        Args:
            config: The add-on options dict. Read here: `ha_mqtt_host` (empty
                disables HA publishing entirely), `ha_mqtt_port`,
                `ha_mqtt_user`, `ha_mqtt_pass`, `ha_discovery_prefix` and
                `media_root`. Every key is optional and defaulted, so a bare
                `{}` yields a publisher that starts and immediately opts out.
            ble_registry: Omit when the install has no BLE accessories — the
                BLE `publish_*` methods then simply do nothing.
            hub: Web-panel event hub, notified when the watchdog takes a device
                offline. Optional so the publisher works headless.
        """
        self._registry = registry
        self._ble_registry = ble_registry
        self._hub = hub
        #: The camera sidecar, assigned by `main.py` once both exist. Public and
        #: optional rather than a constructor argument, because the publisher is
        #: built before it and works fine headless — with no sidecar the Camera
        #: Stream URL sensor simply stays empty.
        self.go2rtc: Any | None = None
        self._host = config.get("ha_mqtt_host", "localhost")
        self._port = config.get("ha_mqtt_port", 1883)
        self._user = config.get("ha_mqtt_user", "")
        self._password = config.get("ha_mqtt_pass", "")
        self._prefix = config.get("ha_discovery_prefix", "homeassistant")
        self._media_root = config.get("media_root", "/media/petkit")
        self._client = None
        self._connected = False
        self._commands = CommandRouter(self, registry, ble_registry)
        self._pets: PetRegistry | None = None
        self._pet_store: EventStore | None = None
        #: The HA device model each device was last announced with. A model
        #: learned or chosen later (`Device.generation`) changes only text in
        #: the discovery configs, so `publish_state` compares against this and
        #: re-announces, rather than every place that can learn one having to.
        self._announced_model: dict[int, str] = {}
        #: Device id -> the entities its last discovery announced, by
        #: `(component, key)`. Most of a device's set is fixed by its model,
        #: but not all of it: a T4's `k3_light` exists only while a K3 is
        #: linked (`categories.has_linked_k3`), which a state report can change
        #: at any time. `publish_state` re-announces when the set moved, and
        #: `publish_discovery` clears what dropped out of it.
        self._announced_entities: dict[int, dict[tuple[str, str], EntityDef]] = {}

    @property
    def connected(self) -> bool:
        """Whether entities are actually reaching Home Assistant right now.

        Public because the panel reports it, and it has to be THIS client that
        it reports: the DEVICE-facing bridge's client is up whenever the
        embedded broker is, so an indicator reading that one and labelled
        "Bridge -> HA" answers a different question and stays green with HA
        publishing switched off entirely.
        """
        return bool(self._client and self._connected)

    def set_command_sink(self, sink: MQTTBridge) -> None:
        """Wire the MQTT bridge so HA setting changes reach the device in real time."""
        self._commands.set_command_sink(sink)

    def set_pet_source(self, pets: PetRegistry, store: EventStore) -> None:
        """Wire the pet registry and event store, so every pet can be replayed
        on (re)connect without waiting for one of its events."""
        self._pets = pets
        self._pet_store = store

    async def start(self) -> None:
        """Connect to the HA broker and serve commands, reconnecting forever.

        Returns (instead of looping) only when publishing is disabled outright:
        no `ha_mqtt_host` configured, or aiomqtt missing.
        """
        if not self._host:
            # WARNING, not INFO. Getting this far means HA publishing was wanted
            # — `--no-ha` never constructs a publisher at all — so an empty host
            # is a misconfiguration, and its symptom is the confusing one: the
            # device works, the panel works, and Home Assistant shows nothing.
            # It is the one thing an install with a non-Mosquitto broker has to
            # set, and at INFO it was lost in the startup noise.
            log.warning("No HA MQTT broker configured, so NOTHING will appear in Home "
                        "Assistant. Set the ha_mqtt_host option (plus ha_mqtt_user / "
                        "ha_mqtt_pass if your broker needs them). The Mosquitto add-on "
                        "is detected automatically; any other broker has to be named.")
            return
        try:
            import aiomqtt  # noqa: PLC0415 - optional dependency, probed at use
        except ImportError:
            log.warning("aiomqtt not installed - HA MQTT publishing disabled")
            return

        fails = 0
        while True:
            try:
                async with aiomqtt.Client(
                    hostname=self._host,
                    port=self._port,
                    username=self._user or None,
                    password=self._password or None,
                    identifier="petkit-local",
                    # A crash, a kill or a lost network sends no DISCONNECT, so
                    # only the broker can say we are gone. `stop()` covers the
                    # clean exit, where a will is by definition not published.
                    will=aiomqtt.Will(STATUS_TOPIC, "offline", qos=1, retain=True),
                ) as client:
                    self._client = client
                    self._connected = True
                    fails = 0
                    log.info("Connected to HA MQTT broker at %s:%d", self._host, self._port)

                    # Before discovery: every entity requires this topic to
                    # read online, and the will may have left it at offline.
                    await self._emit(STATUS_TOPIC, "online", retain=True)

                    await self._publish_all_discovery()

                    await client.subscribe("petkit-local/+/cmd/+")
                    log.info("Subscribed to petkit-local/+/cmd/+")

                    # aiomqtt signals a lost connection by raising MqttError out
                    # of the message iterator — that one must reach the handler
                    # below, unlike a per-command failure.
                    await self._commands.consume_commands(client.messages,
                                                          (aiomqtt.MqttError,))

            except Exception as e:
                self._connected = False
                fails += 1
                delay = min(60, 5 * fails)
                # Log the first couple failures, then only occasionally — no spam.
                if fails <= 2 or fails % 6 == 0:
                    log.warning("HA MQTT (%s:%d) not reachable (%s); retrying every %ds. "
                                "Check the ha_mqtt_host/user/pass options.",
                                self._host, self._port, e, delay)
                await asyncio.sleep(delay)

    async def stop(self) -> None:
        """Tell HA the add-on is going away. Call before cancelling `start()`.

        A clean DISCONNECT suppresses the last will, so without this a normal
        stop or restart left every entity looking live on retained state. Never
        raises and never waits long: it runs during shutdown, and a broker that
        is already gone must not hold the process open.
        """
        client = self._client
        if not client or not self._connected:
            return
        try:
            await asyncio.wait_for(
                client.publish(STATUS_TOPIC, "offline", qos=1, retain=True),
                STOP_PUBLISH_TIMEOUT_SECONDS)
        except Exception as e:  # noqa: BLE001
            log.warning("Could not tell HA the add-on is stopping (%s)", e)

    async def _publish_all_discovery(self) -> None:
        """Re-announce every known device and BLE accessory after a connect.

        HA discards its MQTT entity registry when the broker link drops, so a
        reconnect has to replay all of it — this is why one malformed command
        must never be allowed to force a reconnect.
        """
        for device in self._registry.all():
            await self.publish_discovery(device)
            await self.publish_availability(device)
        if self._ble_registry:
            for ble_dev in self._ble_registry.all():
                await self.publish_ble_discovery(ble_dev)
                await self.publish_ble_state(ble_dev)
        await self.publish_all_pets()

    async def publish_all_pets(self) -> None:
        """Re-announce every pet and republish its state.

        A pet's state is otherwise published only when one of its events
        lands, so after a restart -- or a broker that lost its retained
        messages -- every pet sensor read `unknown` until the cat next used
        the box. Never raises: a store hiccup here must not trip the reconnect
        backoff `start()` applies to exceptions.
        """
        if self._pets is None or self._pet_store is None:
            return
        try:
            for pet in await self._pets.all():
                await self.publish_pet_discovery(pet)
                await self.publish_pet_state(pet, self._pet_store)
        except Exception:
            log.warning("Republishing the pets failed", exc_info=True)

    async def publish_discovery(self, device: Device) -> None:
        """Announce every entity of `device` and rebuild its command index."""
        if not self._client or not self._connected:
            return

        entities = get_entities_for_device(device)
        state_topic = f"petkit-local/{device.petkit_id}/state"
        device_name = f"PetKit {device.device_type.upper()} {device.serial_number}"
        model = ha_model(device)

        # Rebuild the command-routing index for this device.
        self._commands.set_entities(device.petkit_id, entities)

        for entity in entities:
            topic = discovery_topic(entity, device.petkit_id, self._prefix)
            payload = build_discovery_payload(
                entity=entity,
                device_id=device.petkit_id,
                device_type=device.device_type,
                device_name=device_name,
                serial_number=device.serial_number,
                state_topic=state_topic,
                model=model,
            )
            await self._emit(topic, json.dumps(payload), retain=True)
        self._announced_model[device.petkit_id] = model
        now = {(e.component, e.key): e for e in entities}
        before = self._announced_entities.get(device.petkit_id, {})
        self._announced_entities[device.petkit_id] = now

        # An empty retained config is how HA is told an entity is gone; leaving
        # an entity out of the list above only stops announcing it. Both the
        # ones this model retired for good and the ones that were announced a
        # moment ago and no longer apply (an unlinked K3's light).
        dropped = [e for ident, e in before.items() if ident not in now]
        retired = get_retired_entities_for_device(device) + dropped
        for entity in retired:
            await self._emit(discovery_topic(entity, device.petkit_id, self._prefix),
                             "", retain=True)

        log.info("Published %d discovery configs for %s (id=%d), cleared %d retired",
                 len(entities), device.device_type, device.petkit_id, len(retired))

    async def unpublish_discovery(self, device: Device) -> None:
        """Remove every HA entity of `device` by publishing empty payloads."""
        if not self._client or not self._connected:
            return

        entities = get_entities_for_device(device)
        self._commands.clear_entities(device.petkit_id)
        self._announced_model.pop(device.petkit_id, None)
        self._announced_entities.pop(device.petkit_id, None)

        for entity in entities:
            topic = discovery_topic(entity, device.petkit_id, self._prefix)
            await self._emit(topic, "", retain=True)

        for suffix in ("state", "availability"):
            await self._emit(f"petkit-local/{device.petkit_id}/{suffix}", "", retain=True)

        log.info("Unpublished %d discovery configs for %s (id=%d)",
                 len(entities), device.device_type, device.petkit_id)

    async def _emit(self, topic: str, payload: Any, *, retain: bool = True) -> bool:
        """Publish one message, never raising. Returns whether it went out.

        Every `publish_*` guards with `if not self._client or not self._connected`
        and then awaited the publish directly, which is a check-then-act: the
        broker can drop between the two. `_connected` is only cleared after
        aiomqtt raises out of the message iterator and `start()`'s `async with`
        unwinds, so there is a real window where the client looks live and the
        publish raises `MqttError`. Restart the Mosquitto add-on and a
        `dev_event_report` arriving in that window reached `publish_state` and
        turned into an HTTP 500 at the DEVICE, which then retried forever —
        exactly what this class's docstring promises cannot happen.

        A failure also drops `_connected` here, so the rest of a fan-out (a
        discovery pass is one publish per entity) stops immediately instead of
        raising once per entity; `start()`'s retry loop owns reconnection.
        """
        client = self._client
        if not client or not self._connected:
            return False
        try:
            await client.publish(topic, payload, retain=retain)
            return True
        except Exception as e:
            self._connected = False
            log.warning("HA MQTT publish to %s failed (%s); pausing until reconnect", topic, e)
            return False

    async def publish_state(self, device: Device) -> None:
        """Publish the device's full state document (retained, one topic).

        A device announced under a model it no longer has -- its generation was
        learned or chosen since (`Device.generation`) -- is announced again
        first, so Home Assistant names it "Pura Max 2" without a restart.
        """
        if not self._client or not self._connected:
            return

        announced = self._announced_model.get(device.petkit_id)
        if announced is not None and (
                announced != ha_model(device)
                or self._entity_set_changed(device)):
            await self.publish_discovery(device)

        state_topic = f"petkit-local/{device.petkit_id}/state"
        state_data = self._build_state(device)
        await self._emit(state_topic, json.dumps(state_data), retain=True)

    def _entity_set_changed(self, device: Device) -> bool:
        """Whether `device` now publishes other entities than were announced."""
        announced = self._announced_entities.get(device.petkit_id)
        if announced is None:
            return False
        return {(e.component, e.key)
                for e in get_entities_for_device(device)} != set(announced)

    async def publish_availability(self, device: Device) -> None:
        """Publish `online`/`offline` for every entity of the device.

        Also the `on_offline` hook of `devices/liveness.py::offline_watchdog`,
        which decides a device is gone whether or not HA publishing is on.
        """
        if not self._client or not self._connected:
            return

        topic = f"petkit-local/{device.petkit_id}/availability"
        payload = "online" if device.online else "offline"
        await self._emit(topic, payload, retain=True)

    async def publish_event(self, device: Device, entity_suffix: str, event_type: str,
                            attrs: dict | None = None) -> None:
        """Fire an HA `event` entity (momentary, so explicitly NOT retained).

        A retained event would re-fire on every HA restart, which for a toilet
        visit or an error would look like the thing just happened again.

        HA's event platform reads the payload as a JSON object: `event_type`
        is validated against the discovery config's `event_types`, and every
        OTHER key becomes an attribute of the fired event, visible in the
        logbook and stored by the recorder. So `attrs` should be the event's
        decoded `content` (weight, error text, ...), never the raw MQTT
        `params`: those carry the transport envelope, including `XDevice`, the
        signed request credential. The envelope is stripped here as well —
        same rule as merging `params` into `device.state`, enforced at the one
        place the payload is built.
        """
        if not self._client or not self._connected:
            return
        topic = f"petkit-local/{device.petkit_id}/event/{entity_suffix}"
        doc = {k: v for k, v in (attrs or {}).items()
               if k not in MQTT_ENVELOPE_KEYS}
        # Written last: a device-supplied content key named `event_type` must
        # not override the type HA validates.
        doc["event_type"] = event_type
        await self._emit(topic, json.dumps(doc), retain=False)

    async def publish_media_ready(self, device: Device, media: dict | None) -> None:
        """Push a freshly-processed file (media/pipeline.py) to HA: the raw
        JPEG bytes for a snapshot (`image` entity, self-contained — no
        reachable-URL scheme needed), and/or the media path (relative to the
        HA media root) for a clip (`sensor` state).

        Args:
            media: An EventStore media row, or None. Anything that isn't a
                `ready` row with a `media_path` is ignored, so callers can pass
                a pipeline result straight through without pre-checking it.
        """
        if not self._client or not self._connected or not media:
            return
        if media.get("status") != "ready" or not media.get("media_path"):
            return

        path = media["media_path"]
        category = media.get("category")

        # Categories are media *roles* (see events/ingest.py). Snapshot roles
        # are the still images: the per-event poster and the waste gallery.
        if category in ("eventImage", "wasteCheck"):
            # Snapshots run to a few MB and arrive in bursts (the waste gallery
            # is ~5 photos per cleaning), so the read goes off the event loop.
            try:
                data = await asyncio.to_thread(read_bytes, path)
            except OSError as e:
                log.warning("Could not read media file for HA snapshot push (%s): %s", path, e)
            else:
                topic = f"petkit-local/{device.petkit_id}/last_snapshot"
                await self._emit(topic, data, retain=True)

        # ...and the clip roles are the playable videos. `cloudDouble` is
        # excluded on purpose: it's a low-res duplicate of fullVideo, so it
        # would keep overwriting Last Clip with the worse copy.
        if category in ("fullVideo", "dynamicVideo", "highLight"):
            device.state["lastClipPath"] = self._relative_media_path(path)
            await self.publish_state(device)

    # --- per-pet virtual devices -------------------------------------------

    def _pet_identifiers(self, pet_id: int) -> list[str]:
        """HA device identity for a pet — a namespace of its own.

        Pet ids and device ids are independent counters, so `petkit_1` could
        mean either; the `petkit_pet_` prefix keeps them from colliding.
        """
        return [f"petkit_pet_{pet_id}"]

    async def publish_pet_discovery(self, pet: dict) -> None:
        """Announce a pet as its own virtual HA device (see ai/pets.py)."""
        if not self._client or not self._connected:
            return
        identifiers = self._pet_identifiers(pet["id"])
        state_topic = f"petkit-local/pet/{pet['id']}/state"
        avail_topic = f"petkit-local/pet/{pet['id']}/availability"

        for entity in PET_SENSORS:
            topic = discovery_topic(entity, pet["id"], self._prefix, identifiers=identifiers)
            payload = build_discovery_payload(
                entity=entity, device_id=pet["id"], device_type="pet",
                device_name=pet["name"], serial_number=f"pet-{pet['id']}",
                state_topic=state_topic, identifiers=identifiers,
                availability_topic=avail_topic,
            )
            await self._emit(topic, json.dumps(payload), retain=True)

        await self._emit(avail_topic, "online", retain=True)
        log.info("Published %d discovery configs for pet %r (id=%d)",
                 len(PET_SENSORS), pet["name"], pet["id"])

    async def publish_pet_state(self, pet: dict, store: EventStore) -> None:
        """Publish a pet's visit statistics, derived from the event store.

        Unlike a device, a pet has no state of its own — every value here is
        recomputed from recorded events, so this has to be called whenever a
        pet-attributed event lands.
        """
        if not self._client or not self._connected:
            return
        stats = await store.pet_visit_stats(pet["id"])

        last_device_used = ""
        if stats.get("last_device_id") is not None:
            dev = self._registry.get(stats["last_device_id"])
            if dev:
                last_device_used = f"{dev.device_type.upper()} {dev.serial_number}".strip()

        last_visit_iso = None
        if stats.get("last_visit_ts"):
            last_visit_iso = datetime.fromtimestamp(stats["last_visit_ts"], tz=timezone.utc).isoformat()

        state = {
            "state": {
                "lastVisit": last_visit_iso,
                "visitsToday": stats.get("visits_today", 0),
                "lastVisitWeight": stats.get("last_visit_weight"),
                "weight": stats.get("weight"),
                "lastVisitDuration": stats.get("last_visit_duration"),
                "lastDeviceUsed": last_device_used,
            }
        }
        topic = f"petkit-local/pet/{pet['id']}/state"
        await self._emit(topic, json.dumps(state), retain=True)

    def _relative_media_path(self, path: str) -> str:
        """Path as HA's media browser addresses it: relative to the media root.

        Falls back to the absolute path when the two live on different drives
        (`relpath` raises ValueError on Windows in that case) — a wrong-looking
        sensor value beats an exception on the media pipeline's path.
        """
        try:
            return os.path.relpath(path, self._media_root)
        except ValueError:
            return path

    # --- BLE accessories (K3 Pura Air spray, W5 fountain) -----------------

    async def publish_ble_discovery(self, ble_dev: BLEDevice) -> None:
        """Announce a BLE accessory as its own HA device.

        A BLE accessory has no MQTT session of its own — its data is relayed by
        the WiFi device it is linked to — but it gets a separate HA device so
        its battery/consumables don't masquerade as the parent's.
        """
        if not self._client or not self._connected:
            return
        entities = get_ble_entities(ble_dev.ble_type)
        # Same routing table a real device gets. Without it every command
        # published to an accessory's topic was dropped as "unknown entity",
        # which is how the accessories stayed read-only long after they had
        # switches.
        self._commands.set_entities(ble_dev.petkit_id, entities)
        state_topic = f"petkit-local/{ble_dev.petkit_id}/state"
        device_name = f"PetKit {ble_dev.ble_type.upper()} {ble_dev.serial_number}".strip()
        model = ha_ble_model(ble_dev)
        for entity in entities:
            topic = discovery_topic(entity, ble_dev.petkit_id, self._prefix)
            payload = build_discovery_payload(
                entity=entity,
                device_id=ble_dev.petkit_id,
                device_type=ble_dev.ble_type,
                device_name=device_name,
                serial_number=ble_dev.serial_number,
                state_topic=state_topic,
                model=model,
            )
            await self._emit(topic, json.dumps(payload), retain=True)
        self._announced_model[ble_dev.petkit_id] = model
        if entities:
            await self._emit(f"petkit-local/{ble_dev.petkit_id}/availability", "online", retain=True)
            log.info("Published %d discovery configs for BLE %s (id=%d)",
                     len(entities), ble_dev.ble_type, ble_dev.petkit_id)

    async def publish_ble_state(self, ble_dev: BLEDevice) -> None:
        """Publish a BLE accessory's state document (retained).

        Like `publish_state`, an accessory announced under a model it no longer
        has (`BLEDevice.generation` chosen since) is announced again first.
        """
        if not self._client or not self._connected:
            return
        announced = self._announced_model.get(ble_dev.petkit_id)
        if announced is not None and announced != ha_ble_model(ble_dev):
            await self.publish_ble_discovery(ble_dev)
        topic = f"petkit-local/{ble_dev.petkit_id}/state"
        await self._emit(topic, json.dumps(ble_dev.state or {}), retain=True)

    def _build_state(self, device: Device) -> dict[str, Any]:
        """Assemble the one state document every entity template reads.

        Returns:
            ``{"state": {...device telemetry...}, "settings": {...},
            "schedule": "<json string>", "feed_schedule": "<json string>",
            "capabilities": {name: bool}, "ai": {"enabled": bool}, "local": {...},
            "multi_config": {field: "HH:MM-HH:MM, ..."}}``. The two schedules
            are JSON *strings* on purpose: they back `text` entities, whose
            value is a string. The top-level keys are exactly the first segment
            of every EntityDef.value_path.

    `local` holds the controls that never leave this add-on -- today the
    per-hopper portion counts a dual-hopper feed reads
    (`ha/commands.py::LOCAL_VALUE_PREFIX`). It is published like anything else
    because an HA `number` has to read its own value back; what makes it
    different is only that nothing writes it to the device.

    A consumable countdown is recomputed HERE rather than only when a report
    arrives, for two reasons: it decrements with the calendar, so a device that
    goes quiet for three days would otherwise serve a three-day-stale number,
    and the N50's countdown has no device input at all -- it would read unknown
    until the next contact even though the date is sitting in config.
        """
        apply_consumable_state(device)
        # Today's planned portions, for the same reason: they follow the
        # weekday and the stored schedule, and no report announces either. The
        # day's dispensed totals likewise start again at the device's midnight.
        roll_feed_state_day(device)
        apply_feed_plan_state(device)
        state = device.state or {}
        # Derived here for the same reason the consumable countdown is: it
        # depends on things no state report carries — the device's IP, whether it
        # is actually serving a stream, and whether the sidecar is up — so
        # computing it only when a report arrives would leave it stale after any
        # of them changed.
        #
        # This is the RTSP URL and never the device's own FLV one. Home Assistant
        # opens whatever it is given with PyAV, and the FLV segfaults libav and
        # restarts the whole of HA (see `media/go2rtc.py`). Handing that address
        # to an HA entity would be handing over the crash.
        rtsp = self.go2rtc.stream_url_for(device) if self.go2rtc else ""
        if rtsp:
            state["streamUrl"] = rtsp
        else:
            state.pop("streamUrl", None)
        # Defaults MERGED UNDER what is stored, not substituted for it. A
        # settings write records only the field it changed, so substituting
        # made the first change to any setting the moment every OTHER
        # switch/number/select on that device went "unknown" — the stored dict
        # had exactly one key and the defaults were no longer consulted.
        settings = {**defaults.default_settings(device),
                    **(device.config.get("settings") or {})}
        # `schedule` backs the raw-JSON text entity; `feed_schedule` is compact
        # when the plan allows (`ha/compact_feed.py`), as HA drops a state over
        # 255 characters.
        enabled = device.enabled_capabilities()
        return {
            "state": state,
            "settings": settings,
            "schedule": json.dumps(device.config.get("schedule", [])),
            "feed_schedule": feed_schedule_text(device),
            "capabilities": {ct: (ct in enabled) for ct in Device.CAPABILITY_TYPES},
            "ai": ai_state(device),
            "local": {**LOCAL_DEFAULTS, **(device.config.get("local") or {})},
            # The `*MultiRange` windows as `HH:MM-HH:MM`, for the range `text`
            # entities (`ha/entities/text.py::FOUNTAIN_W7H_RANGE_TEXT`).
            "multi_config": multi_config_texts(device),
        }
