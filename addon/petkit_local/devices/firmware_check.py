"""What PetKit last listed as a firmware, against the one installed.

Only the bookkeeping: the question itself is one signed request, made when
somebody presses the button (`web/api/firmware.py`). It is kept in a WiFi
device's `config` or a Bluetooth accessory's `firmware_listed`, and compared
again every time it is shown, so a device updated since stops being called out
of date.
"""
from __future__ import annotations

import re
import time
from typing import Any

#: The key it is kept under: `{"version": "1.660", "at": 1798622875}`.
CHECK_KEY = "firmware_check"

_VERSION_RE = re.compile(r"^[0-9A-Za-z._-]{1,32}$")

CURRENT = "current"
UPDATE = "update"
#: PetKit lists something older than the device runs.
OLDER = "older"
#: Two versions that cannot be put in order, or a device that never said its own.
DIFFERENT = "different"


def _parts(version: str) -> tuple[int, ...] | None:
    pieces = version.split(".")
    return tuple(int(p) for p in pieces) if all(
        p.isascii() and p.isdigit() for p in pieces) else None


def compare(installed: str, listed: str) -> str:
    """Where `listed` stands against `installed`.

    A T4 says "1.652" and a D4SH "916". Versions are only ordered when they
    are numbered alike: "916" against "1.920" would otherwise read as older.
    """
    if installed == listed:
        return CURRENT
    ours, theirs = _parts(installed), _parts(listed)
    if ours is None or theirs is None or len(ours) != len(theirs):
        return DIFFERENT
    if ours == theirs:
        return CURRENT
    return UPDATE if theirs > ours else OLDER


def record(store: dict[str, Any], version: Any) -> bool:
    """Keep the version PetKit listed. False, and nothing kept, if it is not one."""
    text = str(version) if isinstance(version, (str, int)) else ""
    if isinstance(version, bool) or not _VERSION_RE.match(text):
        return False
    store[CHECK_KEY] = {"version": text, "at": int(time.time())}
    return True


def view(store: dict[str, Any], installed: str | None) -> dict[str, Any] | None:
    """The last answer as the panel shows it, or None when nobody has asked."""
    kept = store.get(CHECK_KEY)
    if not isinstance(kept, dict) or not isinstance(kept.get("version"), str):
        return None
    return {"version": kept["version"], "checked_at": kept.get("at"),
            "status": compare(installed or "", kept["version"])}
