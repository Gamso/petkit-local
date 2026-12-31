"""Tell a camera its faces changed, so it fetches them now (issue #174).

A camera reads the faces it recognises (`dev_discern_pic`) on its own at boot,
and some models about hourly after that. Until this module, a pet or a photo
added, moved or removed in the panel or the app reached it only then.
`ha/commands.py::discern_refresh` is the command that makes it ask at once; this
module decides when to send it.

Two rules:

* **Over either transport.** Published to a device on MQTT, queued for the next
  heartbeat of one on HTTP. A YumShare Solo 2 on HTTP (D4H, fw 876) had still
  not fetched a new pet's photos after two days, and asked for them 58 ms after
  the heartbeat that carried this (issue #300). A device that does no recognition is skipped.
* **Once per burst.** A cloud import adds several pets and photos in a row, and
  every nudge makes the device download all its photos again. Requests are
  gathered for `DEBOUNCE_SECONDS` and each device is sent one.

`PetRegistry` reports which devices a change touched
(`PetRegistry.set_change_listener`); the Facial Recognition switch sends its
own nudge, as its command, from `ha/commands.py`.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from petkit_local.ha.command_router import deliver_command
from petkit_local.ha.commands import discern_refresh

if TYPE_CHECKING:
    from petkit_local.devices.base import Device
    from petkit_local.devices.registry import DeviceRegistry
    from petkit_local.web.hub import EventHub

log = logging.getLogger(__name__)

#: How long requests are gathered before one nudge per device is sent.
DEBOUNCE_SECONDS = 2.0


async def nudge_now(device: Device, sink: Any, hub: EventHub | None = None) -> bool:
    """Send one device the nudge. False when it does no recognition.

    `sink` is the MQTT bridge (`publish_to_device`), or None when MQTT is off.
    Never raises, since a nudge must not fail a pet edit: `deliver_command`
    queues what it could not publish.
    """
    if not device.supports_ai:
        return False
    suffix, envelope = discern_refresh()
    delivered = await deliver_command(device, suffix, envelope, sink)
    if hub is not None:
        hub.record_command(device.petkit_id, delivered, f"{suffix} discern_get=1")
    return True


class DiscernNudger:
    """Gathers the devices a pet change touched and nudges each one once."""

    def __init__(self, registry: DeviceRegistry, sink: Any,
                 hub: EventHub | None = None,
                 delay: float = DEBOUNCE_SECONDS) -> None:
        self._registry = registry
        self._sink = sink
        self._hub = hub
        self._delay = delay
        self._pending: set[int] = set()
        self._task: asyncio.Task | None = None

    def request(self, device_ids: Iterable[int]) -> None:
        """Ask for these devices to be nudged after the debounce delay.

        Synchronous, so `PetRegistry` can call it from inside a write without
        waiting on the broker. Outside a running loop it does nothing.
        """
        self._pending.update(device_ids)
        if not self._pending or (self._task is not None and not self._task.done()):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._pending.clear()
            return
        self._task = loop.create_task(self._flush_later())

    async def _flush_later(self) -> None:
        # Looped: a request that lands while `flush` awaits the broker finds
        # this task still running and schedules nothing of its own.
        while self._pending:
            await asyncio.sleep(self._delay)
            await self.flush()

    async def flush(self) -> int:
        """Nudge every pending device now. Returns how many were sent one."""
        ids, self._pending = self._pending, set()
        sent = 0
        for device_id in sorted(ids):
            device = self._registry.get(device_id)
            if device is not None and await nudge_now(device, self._sink, self._hub):
                sent += 1
        if sent:
            log.info("Asked %d device(s) to fetch their faces again", sent)
        return sent
