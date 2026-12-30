"""PetKit's own session with a CTW3 over a DIRECT Bluetooth link.

What the phone app runs over its link (#141), run from here over the server's
(`ble_direct.py`): wake the fountain, prove the pairing with its secret, set
its clock, read its version and status, then its drink history. The relay
cannot do this: a parent passes reads on and nothing else (#140).

This module is the conversation and nothing of the radio: it is handed
something to write to, and fed what the fountain notifies. The commands and
what each is known from are graded in `events/codes.py::BLE_OPCODES`.

**What it leaves on the fountain.** The history is one queue shared by every
reader, PetKit's app and ours included, and the answer to the 69 that ends the
stream is what empties it (measured by sakirsek/petkit-eversweet-ble-gateway,
MIT). So a history that fits in one 512-byte chunk is read and left there. A
longer one has to be taken whole and then retired, or the oldest chunk is all
anybody would ever be shown again; `acknowledge` does that, and only the
caller knows when the records are safely stored.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from petkit_local.devices.ble.ctw3 import (
    CTW3_CLOCK_EPOCH, DrinkRecord, decode_ctw3_records, decode_ctw3_sync_reply,
)
from petkit_local.devices.ble.framing import (
    BLE_FRAME_HEADER, BLE_FRAME_HEADER_LEN, BLE_FRAME_TRAILER, BLE_STREAM_HEADER,
    BLE_STREAM_HEADER_LEN, BLE_TYPE_REQUEST, BLE_TYPE_RESPONSE, CMD_DEVICE_STATUS,
    CMD_GET_STATE, CMD_GET_VERSION, CMD_SECURITY_CHECK, CMD_STREAM_CHECK, CMD_STREAM_END,
    CMD_STREAM_SETTING, CMD_SYNC_HISTORY, CMD_SYNC_TIME, ble_frame,
)
from petkit_local.events.codes import (
    BLE_HISTORY_DATA, CTW3_HISTORY_CHUNK_BYTES, CTW3_SESSION_STEPS, CTW3_STREAM_BATCH,
)

log = logging.getLogger(__name__)

#: Longer than anything a fountain sends: a length past it is noise, not a
#: frame to wait for.
MAX_FRAME_DATA = 4096

#: Seconds for one reply, and how often a request is sent before the fountain
#: is taken to have stopped answering. The fountain closes a link by itself
#: after some 29 s, so more patience than this buys nothing.
REPLY_TIMEOUT = 3.0
ATTEMPTS = 3
#: How long the history may go quiet. The fountain repeats its 67 every 3 s.
STREAM_IDLE = 7.0

_OK = b"\x01"


class SessionError(Exception):
    """The session cannot go on.

    The message is for the owner; `code` is the same thing for the phone app,
    which says it in its own language (`ServerSync.error_code` in
    `app_api/openapi.yaml` lists them).
    """

    def __init__(self, message: str, code: str = "failed") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Frame:
    """One frame, either kind: `seq` is a stream packet's index in its batch."""

    cmd: int
    kind: int
    seq: int
    data: bytes
    stream: bool = False
    total: int = 0


class FrameAssembler:
    """Gathers notifications into whole frames.

    One notification is normally one frame, but nothing in GATT promises it: a
    frame may be cut across several, or two may share one. Bytes before a
    header are skipped, a trailer included.
    """

    def __init__(self) -> None:
        self._buffer = b""

    def feed(self, chunk: bytes) -> list[Frame]:
        """Add what arrived; every frame it completes, in order."""
        self._buffer += bytes(chunk)
        frames = []
        while True:
            starts = [i for i in (self._buffer.find(BLE_FRAME_HEADER),
                                  self._buffer.find(BLE_STREAM_HEADER)) if i >= 0]
            if not starts:
                # The last two bytes may begin the next header.
                self._buffer = self._buffer[-2:]
                return frames
            buf = self._buffer = self._buffer[min(starts):]
            stream = buf.startswith(BLE_STREAM_HEADER)
            head = BLE_STREAM_HEADER_LEN if stream else BLE_FRAME_HEADER_LEN
            if len(buf) < head:
                return frames
            length = int.from_bytes(buf[head - 2:head], "little")
            if length > MAX_FRAME_DATA:
                self._buffer = buf[1:]
                continue
            end = head + length
            if len(buf) < end:
                return frames
            frames.append(Frame(buf[3], buf[4], buf[5], buf[head:end], stream,
                                buf[6] if stream else 0))
            self._buffer = buf[end + 1:] if buf[end:end + 1] == bytes([BLE_FRAME_TRAILER]) \
                else buf[end:]


@dataclass
class SessionResult:
    """What one session brought back."""

    #: The 200's reply, `{"hardware": 1, "firmware": 111}`; None if too short.
    version: dict[str, int] | None = None
    #: Status frames, `(cmd, data)`, as `parse_ctw3_ble_response` reads them.
    status: list[tuple[int, bytes]] = field(default_factory=list)
    #: History bytes the fountain said were waiting, and those that came.
    pending: int = 0
    received: int = 0
    records: list[DrinkRecord] = field(default_factory=list)
    rejected: int = 0

    @property
    def complete(self) -> bool:
        """Every byte announced arrived, so "no drink" means no drink."""
        return self.received >= self.pending


def clock_payload(now: float) -> bytes:
    """The 84's six bytes: `00`, seconds since 2000 UTC, the zone in hours + 12."""
    zone = round((time.localtime(now).tm_gmtoff or 0) / 3600) + 12
    seconds = max(int(now) - CTW3_CLOCK_EPOCH, 0) & 0xFFFFFFFF
    return b"\x00" + seconds.to_bytes(4, "big") + bytes([zone & 0xFF])


class Ctw3Session:
    """One direct session. `feed` it every notification, `run` it once.

    Args:
        write: Sends one frame to the fountain.
        mtu: The link's ATT MTU, which the 80 has to state.
        secret: The 8 bytes of the 86 (`ctw3_secret_hex`). Never logged.
    """

    def __init__(self, write: Callable[[bytes], Awaitable[None]], mtu: int, secret: bytes,
                 *, reply_timeout: float = REPLY_TIMEOUT, stream_idle: float = STREAM_IDLE,
                 ) -> None:
        self._write = write
        self._mtu = mtu
        self._secret = secret
        self._reply_timeout = reply_timeout
        self._stream_idle = stream_idle
        self._assembler = FrameAssembler()
        self._frames: asyncio.Queue[Frame | None] = asyncio.Queue()
        self._seq = 0
        self._end_seq: int | None = None
        self.result = SessionResult()

    def feed(self, chunk: bytes) -> None:
        """What the fountain notified. Never raises: it is device input."""
        for frame in self._assembler.feed(chunk):
            self._frames.put_nowait(frame)

    def closed(self) -> None:
        """The link is gone: whatever waits on it stops waiting."""
        self._frames.put_nowait(None)

    async def run(self) -> SessionResult:
        """Everything up to the last drink.

        Raises:
            SessionError: the fountain refused a step, stopped answering, or
                the link closed.
        """
        payloads = {CMD_SECURITY_CHECK: self._secret}
        for cmd in CTW3_SESSION_STEPS:
            if cmd == CMD_SYNC_TIME:
                payloads[cmd] = clock_payload(time.time())
            reply = await self._request(cmd, payloads.get(cmd, b""))
            if cmd == CMD_SECURITY_CHECK and reply[:1] != _OK:
                raise SessionError("the fountain refused the pairing secret", "secret_refused")
            if cmd == CMD_SYNC_TIME and reply[:1] != _OK:
                raise SessionError("the fountain refused to have its clock set")
            if cmd == CMD_GET_VERSION and len(reply) >= 2:
                self.result.version = {"hardware": reply[0], "firmware": reply[1]}
            if cmd == CMD_GET_STATE:
                self.result.status.append((cmd, reply))
            if cmd == CMD_SYNC_HISTORY:
                pending = decode_ctw3_sync_reply(reply)
                if pending is None:
                    raise SessionError("the fountain's answer about its history is too short")
                self.result.pending = pending
        if self.result.pending:
            setting = CTW3_STREAM_BATCH.to_bytes(4, "big") + self._mtu.to_bytes(4, "big")
            if (await self._request(CMD_STREAM_SETTING, setting))[:1] != _OK:
                raise SessionError("the fountain refused to send its history")
            await self._stream()
        return self.result

    @property
    def must_retire(self) -> bool:
        """Whether this history is too long to be left on the fountain."""
        return self.result.pending > CTW3_HISTORY_CHUNK_BYTES

    async def acknowledge(self) -> bool:
        """Let the fountain forget the history just read. True if it was told.

        Only for one that was too long to leave (`must_retire`), that came
        whole, and that the fountain itself said was over. Call it once the
        records are stored: nothing brings them back afterwards.
        """
        if not self.must_retire or not self.result.complete or self._end_seq is None:
            return False
        await self._write(ble_frame(CMD_STREAM_END, self._end_seq, b"", BLE_TYPE_RESPONSE))
        return True

    async def _next(self, timeout: float) -> Frame | None:
        """The next frame that is not a pushed status; None after `timeout`.

        A pushed 230 is kept, and answered as PetKit's app answers it.

        Raises:
            SessionError: the link closed.
        """
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            try:
                frame = await asyncio.wait_for(self._frames.get(), left)
            except TimeoutError:
                return None
            if frame is None:
                self._frames.put_nowait(None)
                raise SessionError("the Bluetooth link closed before the end", "link_lost")
            if frame.stream or frame.cmd != CMD_DEVICE_STATUS:
                return frame
            self.result.status.append((frame.cmd, frame.data))
            if frame.kind != BLE_TYPE_RESPONSE:
                await self._write(ble_frame(CMD_DEVICE_STATUS, 0, _OK, BLE_TYPE_RESPONSE))
        return None

    async def _request(self, cmd: int, data: bytes = b"") -> bytes:
        """Send one request until its reply comes, matched by cmd and sequence."""
        seq = self._seq
        self._seq = (seq + 1) & 0xFF
        for _ in range(ATTEMPTS):
            await self._write(ble_frame(cmd, seq, data, BLE_TYPE_REQUEST))
            deadline = time.monotonic() + self._reply_timeout
            while frame := await self._next(deadline - time.monotonic()):
                if not frame.stream and (frame.cmd, frame.seq) == (cmd, seq):
                    return frame.data
        raise SessionError(f"the fountain does not answer (command {cmd})", "link_lost")

    async def _stream(self) -> None:
        """The history after an accepted 80: batches of packets, each checked by a 67.

        A history that will be left on the fountain stops as soon as every
        byte announced is in. One that will be retired runs to the fountain's
        own 69, which is the frame `acknowledge` answers.
        """
        batch: dict[int, bytes] = {}
        total = CTW3_STREAM_BATCH

        def commit() -> None:
            for index in sorted(batch):
                records, rejected = decode_ctw3_records(batch[index])
                self.result.records += records
                self.result.rejected += rejected
                if rejected:
                    # Bare times and lengths, and the only trace a drink the
                    # clock dated impossibly will ever leave.
                    log.warning("CTW3 history: %d records with an impossible time or length "
                                "left out of %s", rejected, batch[index].hex())
                self.result.received += len(batch[index])
            batch.clear()

        while True:
            frame = await self._next(self._stream_idle)
            if frame is None:
                commit()
                return
            if frame.stream:
                if frame.cmd in BLE_HISTORY_DATA:
                    if not batch:
                        total = frame.total
                    batch[frame.seq] = frame.data
                    held = self.result.received + sum(map(len, batch.values()))
                    if not self.must_retire and held >= self.result.pending:
                        commit()
                        return
            elif frame.cmd == CMD_STREAM_CHECK and frame.kind == BLE_TYPE_REQUEST:
                held_bits = sum(1 << (31 - i) for i in batch if i < CTW3_STREAM_BATCH)
                expected = total if batch else CTW3_STREAM_BATCH
                if all(i in batch for i in range(min(expected, CTW3_STREAM_BATCH))):
                    commit()
                await self._write(ble_frame(CMD_STREAM_CHECK, frame.seq,
                                            held_bits.to_bytes(4, "big"), BLE_TYPE_RESPONSE))
            elif frame.cmd == CMD_STREAM_END and frame.kind == BLE_TYPE_REQUEST:
                commit()
                self._end_seq = frame.seq
                return
