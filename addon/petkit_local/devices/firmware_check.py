"""What PetKit last listed as a device's firmware, against what it runs.

Only the bookkeeping: the question itself is one signed request, made when
somebody presses the button (`web/api/firmware.py::api_firmware_check`). It is
kept in `device.config`, and compared again every time it is shown, so a device
updated since stops being called out of date.
"""
from __future__ import annotations

import re
import time
from typing import Any

from petkit_local.devices.base import Device

#: `device.config` key: `{"version": "1.660", "at": 1798622875}`.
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


def record(device: Device, version: Any) -> bool:
    """Keep the version PetKit listed. False, and nothing kept, if it is not one."""
    text = str(version) if isinstance(version, (str, int)) else ""
    if isinstance(version, bool) or not _VERSION_RE.match(text):
        return False
    device.config[CHECK_KEY] = {"version": text, "at": int(time.time())}
    return True


def view(device: Device) -> dict[str, Any] | None:
    """The last answer as the panel shows it, or None when nobody has asked."""
    kept = device.config.get(CHECK_KEY)
    if not isinstance(kept, dict) or not isinstance(kept.get("version"), str):
        return None
    return {"version": kept["version"], "checked_at": kept.get("at"),
            "status": compare(device.firmware or "", kept["version"])}
