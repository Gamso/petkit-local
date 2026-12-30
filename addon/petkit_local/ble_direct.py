"""Reading a fountain over the SERVER's own Bluetooth, with no phone and no parent.

A CTW3 keeps its drink history to itself: its parent's relay never passes it
on (#140), so until now only a phone standing next to it could fetch it
(#141). A server with a Bluetooth adapter in range can run the same session
(`devices/ble/session.py`) and store the records down the same path
(`devices/ble/history.py`).

**Off until the owner asks for it**, per accessory (`BLEDevice.direct`): a
fountain takes one connection at a time, so while this holds it neither its
parent nor a phone can. One accessory is read at a time, for some ten seconds.

**It needs the host's Bluetooth service.** `bleak` talks to BlueZ over the
system D-Bus, and nothing else reaches the adapter from a container: Linux
refuses Bluetooth sockets outside the host's network namespace. DOCS.md, "The
server's own Bluetooth", says what to share. `bleak` is imported when it is
first needed and not before, so an install without it, or without an adapter,
runs exactly as it always has and says why this one thing cannot.

Nothing here reaches PetKit.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from petkit_local.devices.ble import (
    announce_drinks, ctw3_secret_hex, parser_for, record_alerts, store_drink_records,
)
from petkit_local.devices.ble.session import Ctw3Session, SessionError, SessionResult
from petkit_local.events.codes import (
    BLE_GATT_NOTIFY, BLE_GATT_SERVICE, BLE_GATT_WRITE, BLE_HISTORY_SYNC_TYPES,
)

if TYPE_CHECKING:
    from petkit_local.devices.ble import BLEDevice, BLERegistry
    from petkit_local.events.store import EventStore
    from petkit_local.ha.publisher import HAPublisher
    from petkit_local.web.hub import EventHub

log = logging.getLogger(__name__)

#: What a stored drink says it came from, beside the app's `phone-ble`.
SOURCE_SERVER_BLE = "server-ble"

#: The least time between two readings, whatever the accessory's own interval.
MIN_INTERVAL_SECONDS = 900.0
#: The wait after a failed reading, doubled each time up to the interval. A
#: relay session holds a fountain for two minutes or so, and it does not
#: advertise meanwhile, so "not found" is often over by the next try.
RETRY_SECONDS = 300.0
#: How often the loop looks for an accessory that is due.
TICK_SECONDS = 30.0
#: Listening for the fountain, then connecting to it.
SCAN_SECONDS = 45.0
CONNECT_SECONDS = 30.0
#: The whole reading. Everything inside has its own limit; this is for the
#: Bluetooth service itself hanging.
READ_SECONDS = 150.0

#: How long a relay session is waited out before looking for the fountain, a
#: little over the longest one can last (`mqtt/ble_relay.py::
#: BLE_SESSION_TIMEOUT_SECONDS`), and how often it is looked at meanwhile.
RELAY_WAIT_SECONDS = 185.0
RELAY_TICK_SECONDS = 1.0

#: The ATT MTU a link has when nothing larger was agreed, and the largest
#: PetKit's app asks for.
_DEFAULT_MTU = 23
_MAX_MTU = 255


class RadioError(Exception):
    """The Bluetooth link could not be had. Message and `code` as `SessionError`'s."""

    def __init__(self, message: str, code: str = "bluetooth_unavailable") -> None:
        super().__init__(message)
        self.code = code


class Link(Protocol):
    """An open link to one accessory."""

    mtu: int

    async def write(self, data: bytes) -> None:
        """Send one frame."""


#: What a link does with a notification, and when it closes.
Feed = Callable[[bytes], None]
Closed = Callable[[], None]


class Radio(Protocol):
    """What reaches an accessory by its address."""

    def link(self, address: str, feed: Feed, closed: Closed,
             ) -> AbstractAsyncContextManager[Link]:
        """An open link, notifications flowing; closed on the way out."""


def _pick(characteristics: list[Any], preferred: str, wanted: set[str]) -> Any | None:
    """The characteristic to use: the documented one if it can, else the first that can.

    Which of the two writes and which notifies is not the same on every
    fountain, so what each says it can do decides.
    """
    able = [c for c in characteristics if wanted & set(c.properties)]
    named = [c for c in able if str(c.uuid).lower() == preferred]
    return next(iter(named or able), None)


@dataclass
class _BleakLink:
    """`Link` over a connected `BleakClient`."""

    client: Any
    characteristic: Any
    mtu: int

    async def write(self, data: bytes) -> None:
        with_reply = "write" in self.characteristic.properties
        await self.client.write_gatt_char(self.characteristic, data, response=with_reply)


class BleakRadio:
    """`Radio` over the machine's own adapter, through `bleak`."""

    @asynccontextmanager
    async def link(self, address: str, feed: Feed, closed: Closed) -> AsyncIterator[Link]:
        """See `Radio.link`.

        Raises:
            RadioError: no library, no Bluetooth service, or no such accessory
                in range.
        """
        # In a container the user id we see is not the one the host's D-Bus
        # sees, and stating the wrong one is refused. -1 is dbus-fast's
        # `UID_NOT_SPECIFIED`: state none, and be known by what the kernel says.
        os.environ.setdefault("BLEAK_DBUS_AUTH_UID", "-1")
        try:
            from bleak import BleakClient, BleakScanner  # noqa: PLC0415 - optional, see above
            from bleak.exc import BleakError  # noqa: PLC0415
        except ImportError:
            raise RadioError("this installation has no Bluetooth library (bleak)") from None
        try:
            found = await BleakScanner.find_device_by_address(address, timeout=SCAN_SECONDS)
        except (FileNotFoundError, ConnectionError, PermissionError) as e:
            raise RadioError("the host's Bluetooth service cannot be reached: share its "
                             f"D-Bus socket with petkit-local ({e})") from e
        except (BleakError, OSError) as e:
            raise RadioError(f"Bluetooth: {e or type(e).__name__}") from e
        if found is None:
            raise RadioError("the fountain is not in range, or its parent or a phone is "
                             "connected to it", "not_found")
        try:
            async with BleakClient(found, disconnected_callback=lambda _client: closed(),
                                   timeout=CONNECT_SECONDS) as client:
                service = next((s for s in client.services
                                if str(s.uuid).lower() == BLE_GATT_SERVICE), None)
                offered = list(service.characteristics) if service is not None else []
                tx = _pick(offered, BLE_GATT_WRITE, {"write", "write-without-response"})
                rx = _pick(offered, BLE_GATT_NOTIFY, {"notify", "indicate"})
                if tx is None or rx is None:
                    raise RadioError("this accessory does not offer PetKit's Bluetooth "
                                     "service", "link_lost")
                await client.start_notify(rx, lambda _char, data: feed(bytes(data)))
                room = getattr(tx, "max_write_without_response_size", _DEFAULT_MTU - 3)
                yield _BleakLink(client, tx, min(max(room + 3, _DEFAULT_MTU), _MAX_MTU))
        except (BleakError, OSError) as e:
            raise RadioError(f"Bluetooth: {e or type(e).__name__}", "link_lost") from e


@dataclass
class ReadStatus:
    """How an accessory's direct readings are going. Not persisted."""

    #: Unix times of the last try and the last that worked; 0.0 for never.
    tried_at: float = 0.0
    ok_at: float = 0.0
    #: Why the last try failed, for the owner and as a code; "" once one works.
    error: str = ""
    error_code: str = ""
    #: Drinks the last reading that worked stored for the first time.
    new_drinks: int = 0
    #: Failures in a row.
    failures: int = 0
    #: When the next is due (Unix); 0.0 for now.
    due_at: float = 0.0
    reading: bool = False
    #: Somebody asked for one that has not started yet.
    requested: bool = False

    def view(self) -> dict[str, Any]:
        """As the panel and the app API serve it (`ServerSync`)."""
        return {"pending": self.reading or self.requested,
                "tried_at": int(self.tried_at) or None, "ok_at": int(self.ok_at) or None,
                "error": self.error or None, "error_code": self.error_code or None,
                "new_drinks": self.new_drinks}


def supports_direct(ble: BLEDevice) -> bool:
    """Whether this kind of accessory has a session we know how to run."""
    return ble.ble_type in BLE_HISTORY_SYNC_TYPES


class DirectReader:
    """Reads every accessory the owner switched to the server's Bluetooth."""

    def __init__(self, registry: BLERegistry, event_store: EventStore | None, *,
                 hub: EventHub | None = None, ha_publisher: HAPublisher | None = None,
                 radio: Radio | None = None,
                 relay_holds: Callable[[BLEDevice], bool] | None = None) -> None:
        self._registry = registry
        self._event_store = event_store
        self._hub = hub
        self._ha_publisher = ha_publisher
        self._radio: Radio = radio if radio is not None else BleakRadio()
        #: Whether the accessory's parent is connected to it now.
        self._relay_holds = relay_holds
        self._status: dict[int, ReadStatus] = {}
        self._wake = asyncio.Event()

    def status(self, ble: BLEDevice) -> ReadStatus:
        """How this accessory's readings are going."""
        return self._status.setdefault(ble.petkit_id, ReadStatus())

    def request(self, ble: BLEDevice) -> None:
        """Read this accessory now rather than when it is next due.

        One being read already is not read again: that reading is the answer.
        """
        status = self.status(ble)
        if not status.reading:
            status.requested = True
            status.due_at = 0.0
            self._wake.set()

    async def run(self) -> None:
        """Read what is due, for as long as the add-on runs."""
        while True:
            self._wake.clear()
            for ble in list(self._registry.all()):
                if self._due(ble, time.time()):
                    await self.read(ble)
            try:
                await asyncio.wait_for(self._wake.wait(), TICK_SECONDS)
            except TimeoutError:
                pass

    def _due(self, ble: BLEDevice, now: float) -> bool:
        return ble.direct and supports_direct(ble) and now >= self.status(ble).due_at

    async def read(self, ble: BLEDevice) -> bool:
        """One reading, start to finish. True if it worked; never raises."""
        status = self.status(ble)
        name = f"{ble.ble_type.upper()} (id={ble.petkit_id})"
        interval = max(float(ble.poll_every), MIN_INTERVAL_SECONDS)
        status.reading, status.requested = True, False
        status.tried_at = time.time()
        error = code = ""
        new = 0
        try:
            await self._wait_for_relay(ble)
            async with asyncio.timeout(READ_SECONDS):
                new = await self._read(ble)
        except (RadioError, SessionError) as e:
            error, code = str(e), e.code
        except TimeoutError:
            error, code = "the Bluetooth service did not answer in time", "bluetooth_unavailable"
        except Exception as e:  # noqa: BLE001 - one bad reading must not end the loop
            log.exception("%s: direct Bluetooth reading failed", name)
            error, code = f"unexpected error ({type(e).__name__})", "failed"
        finally:
            status.reading = False
        now = time.time()
        if error:
            # Said once at warning, then quietly: a fountain out of range fails
            # the same way every time.
            log.log(logging.DEBUG if error == status.error else logging.WARNING,
                    "%s: not read over the server's Bluetooth: %s", name, error)
            status.failures += 1
            status.due_at = now + min(RETRY_SECONDS * 2 ** min(status.failures - 1, 10), interval)
        else:
            status.failures = 0
            status.ok_at = now
            status.new_drinks = new
            status.due_at = now + interval
        status.error, status.error_code = error, code
        if self._hub is not None:
            # What makes the panel and the app's live feed look again.
            self._hub.publish("state", ble.petkit_id,
                              error or "read over the server's Bluetooth")
        return not error

    async def _wait_for_relay(self, ble: BLEDevice) -> None:
        """Let the parent's session end: until it does, the fountain cannot be seen."""
        if self._relay_holds is None:
            return
        deadline = time.monotonic() + RELAY_WAIT_SECONDS
        while self._relay_holds(ble) and time.monotonic() < deadline:
            await asyncio.sleep(RELAY_TICK_SECONDS)

    async def _read(self, ble: BLEDevice) -> int:
        """The reading itself; how many drinks it stored for the first time.

        Raises:
            RadioError, SessionError: said to the owner as they are.
        """
        secret = ctw3_secret_hex(ble.secret)
        if secret is None:
            raise SessionError("no usable pairing secret: import it from PetKit, or enter it "
                               "under Edit the pairing", "secret_unknown")
        address = ble.address
        if not address:
            raise SessionError("its Bluetooth address is not a valid one")

        session: Ctw3Session | None = None
        done = False

        # The link exists before the session that listens to it, and nothing
        # is said on it until the session speaks first.
        def feed(data: bytes) -> None:
            if session is not None:
                session.feed(data)

        def closed() -> None:
            if session is not None:
                session.closed()

        try:
            async with self._radio.link(address, feed, closed) as link:
                session = Ctw3Session(link.write, link.mtu, bytes.fromhex(secret))
                await session.run()
                done = True
                return await self._store(ble, session.result, session.acknowledge)
        except (RadioError, SessionError):
            # What came before the link broke is still true, and a record seen
            # again next time is stored once.
            if session is not None and not done:
                await self._store(ble, session.result, None)
            raise

    async def _store(self, ble: BLEDevice, result: SessionResult,
                     acknowledge: Callable[[], Awaitable[bool]] | None) -> int:
        """Keep everything one session brought back, then let the fountain forget it.

        Returns how many drinks were stored for the first time.

        `acknowledge` is called only once the records are in the store: after
        it the fountain no longer has them.

        Raises:
            SessionError: the history did not come whole, or was not stored.
        """
        name = f"{ble.ble_type.upper()} (id={ble.petkit_id})"
        changed = ble.record_version(result.version)
        parse = parser_for(ble.ble_type)
        fragment = parse({"payload": [{"cmd": cmd, "data": data}
                                      for cmd, data in result.status]}) if parse else {}
        if result.version or result.status:
            ble.last_heard = time.time()
            changed = True
        for section, values in fragment.items():
            if values:
                ble.state.setdefault(section, {}).update(values)
                ble.last_seen = time.time()
        await record_alerts(self._event_store, ble, fragment.get("states"), hub=self._hub,
                            parent_id=ble.link_with or None)
        failed, new = False, 0
        if result.records:
            stored = await store_drink_records(self._event_store, ble, result.records)
            failed = bool(stored.failed) or self._event_store is None
            new = stored.stored
            changed = changed or stored.cursor_moved
            announce_drinks(self._hub, ble, stored, parent_id=ble.link_with or None,
                            source=SOURCE_SERVER_BLE)
        log.info("%s: read over the server's Bluetooth: %d bytes of history waiting, "
                 "%d drinks read, %d new", name, result.pending, len(result.records), new)
        if changed:
            self._registry.mark_dirty()
        if self._ha_publisher is not None and changed:
            await self._ha_publisher.publish_ble_discovery(ble)
            await self._ha_publisher.publish_ble_state(ble)
        if acknowledge is None:
            return new
        if failed:
            raise SessionError("the drinks could not be stored; they are still on the fountain")
        if not result.complete:
            raise SessionError(f"only {result.received} of {result.pending} bytes of history "
                               "came; they are still on the fountain")
        if await acknowledge():
            log.info("%s: %d drink records stored, and retired from the fountain",
                     name, len(result.records))
        return new
