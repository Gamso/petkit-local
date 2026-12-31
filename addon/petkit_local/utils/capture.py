"""Raw payload capture for reverse-engineering / parser tuning.

When capture mode is on, raw HTTP state reports and MQTT messages are appended
to JSONL files under the capture directory. Each line is one timestamped record.
This is the fastest way to turn a first real-device session into concrete
`state_parsers` / bridge tuning instead of guessing.

**A capture is SENSITIVE and is never redacted.** Redaction (`http/redact/`)
sanitises what is sent *to a device*; it does not touch what is written here,
because the whole value of a capture is that it is verbatim. What each stream
can contain:

    requests            every device request/response — the X-Device signature
    state_report_raw    the unparsed report: Wi-Fi SSID, the device's LAN IP, sn
    state_report        the same, normalised
    mqtt                every device MQTT frame
    proxy_http          FULL request AND response bodies to/from PetKit,
                        including the account credentials the real cloud issues
    proxy_mqtt          the same for the upstream MQTT session
    proxy_redactions    what was stripped on the way to the device — i.e. a
                        record of precisely the hostile/secret values

`proxy_http` and `proxy_mqtt` are the dangerous ones: a capture taken in proxy
mode is enough for someone else to talk to PetKit's cloud as you.

Anything that offers a capture to a user — the panel's Live traffic page, the README's
contributing section, docs/proxy-mode.md — has to say so, because "attach your capture to the issue"
is otherwise an instruction to publish all of the above.

Nothing here stops a capture. `web/capture_guard.py` does, at the limits below.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, NamedTuple

from petkit_local.utils.coerce import to_int

log = logging.getLogger(__name__)


class CaptureLimit(NamedTuple):
    """The values the panel offers for one limit, and the one it starts with."""

    choices: tuple[int, ...]
    default: int


#: When a capture stops by itself. Both are live settings; 0 is no limit.
CAPTURE_LIMITS = {
    "capture_max_hours": CaptureLimit((1, 6, 24, 48, 72, 168, 0), 24),
    "capture_max_mb": CaptureLimit((100, 250, 500, 1024, 2048, 5120, 0), 500),
}


def capture_limit(key: str, value: Any) -> int | None:
    """`value` if it is one of the choices for `key`, else None.

    A bool is not one: `False` would read as 0, which is "no limit".
    """
    number = None if isinstance(value, bool) else to_int(value, None)
    return number if number in CAPTURE_LIMITS[key].choices else None


def captured_bytes(capture_dir: str) -> int:
    """The size of every capture file together. Blocking; a missing one is 0."""
    total = 0
    for path in Path(capture_dir).glob("*.jsonl"):
        try:
            total += path.stat().st_size
        except OSError:
            pass  # deleted from the panel since the listing
    return total


def capture_record(capture_dir: str, name: str, record: dict[str, Any]) -> None:
    """Append one record to `{capture_dir}/{name}.jsonl`, as a single JSON line.

    A `ts` (unix seconds) key is added; a key of that name in `record` wins.
    Values that JSON cannot represent are stringified rather than refused.

    Never raises: capture is a debugging aid that runs on the device-facing
    path, so a full disk or an unserialisable payload must cost a log line, not
    the request that was being captured.
    """
    try:
        d = Path(capture_dir)
        d.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"ts": time.time(), **record}, default=str)
        with (d / f"{name}.jsonl").open("a") as f:
            f.write(line + "\n")
    except Exception as e:  # pragma: no cover - best effort, must not break flow
        log.debug("capture failed (%s): %s", name, e)
