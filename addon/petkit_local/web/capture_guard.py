"""Stop a forgotten traffic capture: after so long, or at so many megabytes.

A capture is written verbatim and never pruned (`utils/capture.py`): left on, it
fills the disk, and it holds secrets. So it ends by itself at whichever of the
owner's two limits comes first. It only ever stops recording. The files stay,
because they are what the capture was turned on for.

The limits are live settings (`web/api/settings.py`). When the recording began
and why it last stopped are kept here, in a file of their own: they are facts,
not settings somebody may write, and the clock must survive a restart.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

from petkit_local.config import save_panel_overrides
from petkit_local.utils.capture import CAPTURE_LIMITS, capture_limit, captured_bytes
from petkit_local.utils.coerce import to_float
from petkit_local.utils.jsonio import atomic_write_json, read_json

log = logging.getLogger(__name__)

STATE_FILENAME = "capture_state.json"

#: How often a running capture is measured. What passes the size limit in
#: between is a few seconds of traffic.
CHECK_SECONDS = 10.0

MIB = 1024 * 1024


class CaptureGuard:
    """Watches the live `capture` switch, and turns it off when a limit is met."""

    def __init__(self, live: dict[str, Any], capture_dir: str, state_path: str | Path,
                 settings_path: str | Path) -> None:
        """`live` is the dict every capturing handler reads: turning `capture`
        off in it stops them all at once."""
        self._live = live
        self._dir = capture_dir
        self._state_path = Path(state_path)
        self._settings_path = settings_path
        stored = read_json(self._state_path, {})
        if not isinstance(stored, dict):
            stored = {}
        self._since: float | None = to_float(stored.get("since"), None)
        stopped = stored.get("stopped")
        self._stopped: dict[str, Any] | None = stopped if isinstance(stopped, dict) else None

    def _limit(self, key: str) -> int:
        """The limit in force; 0 is none."""
        value = capture_limit(key, self._live.get(key))
        return CAPTURE_LIMITS[key].default if value is None else value

    def view(self) -> dict[str, Any]:
        """What the panel shows: when the recording ends, or why it ended."""
        recording = bool(self._live.get("capture"))
        hours = self._limit("capture_max_hours")
        ends = self._since + hours * 3600 if recording and self._since and hours else None
        return {"ends_at": ends, "stopped": None if recording else self._stopped}

    def begin(self) -> None:
        """The owner turned the capture on: the clock starts now."""
        self._since, self._stopped = time.time(), None
        self._save()

    def end(self) -> None:
        """The owner turned it off: there is nothing to explain."""
        self._since = self._stopped = None
        self._save()

    async def bytes_if_full(self, max_mb: int | None = None) -> int:
        """The size of the capture files if it has reached the limit, else 0.

        Args:
            max_mb: a limit about to be set, instead of the one in force.
        """
        limit = self._limit("capture_max_mb") if max_mb is None else max_mb
        if not limit:
            return 0
        used = await asyncio.to_thread(captured_bytes, self._dir)
        return used if used >= limit * MIB else 0

    async def enforce(self) -> None:
        """Stop the capture if it is on and has met one of its limits."""
        if not self._live.get("capture"):
            return
        now = time.time()
        # No start on record (an install that was recording before the limits
        # existed), or one in the future (the clock was wrong): count from now.
        if self._since is None or self._since > now:
            self._since, self._stopped = now, None
            self._save()
        hours = self._limit("capture_max_hours")
        if hours and now - self._since >= hours * 3600:
            self._stop("time", hours)
        # Read again: the owner may have turned it off during the measurement.
        elif await self.bytes_if_full() and self._live.get("capture"):
            self._stop("size", self._limit("capture_max_mb"))

    def _stop(self, reason: str, limit: int) -> None:
        self._live["capture"] = False
        self._since = None
        self._stopped = {"reason": reason, "limit": limit, "at": time.time()}
        log.warning("Traffic capture stopped by itself: it reached its limit of %d %s. "
                    "The files are kept.", limit, "hours" if reason == "time" else "MB")
        try:
            save_panel_overrides(self._settings_path, {"capture": False})
        except OSError as e:
            log.warning("could not save that the capture is off: %s", e)
        self._save()

    def _save(self) -> None:
        try:
            atomic_write_json(self._state_path, {"since": self._since, "stopped": self._stopped})
        except OSError as e:
            log.warning("could not save the capture's state: %s", e)

    async def run(self) -> None:
        """Enforce the limits until cancelled. One failure does not end the watch."""
        while True:
            try:
                await self.enforce()
            except Exception:
                log.exception("could not check the traffic capture's limits")
            await asyncio.sleep(CHECK_SECONDS)
