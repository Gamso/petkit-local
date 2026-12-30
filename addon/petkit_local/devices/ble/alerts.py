"""A Bluetooth fountain's warnings, kept as events.

A WiFi device reports a fault as it starts and again as it clears. A Bluetooth
fountain only shows a flag in each status it is read for (`lackWarning` 1, then
0), so its timeline never said that it had run dry. This turns a flag that
changed into the same pair of rows, on the ACCESSORY's own id.

Both times are those of the READING: the fountain does not say when it began.

What is open is kept in `BLEDevice.history["alerts"]` (persisted), not deduced
from the previous state: a restart, or a status merged by the other path, must
neither open a warning twice nor lose the row that ends it.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from petkit_local.events import ingest
from petkit_local.events.codes import BLE_FOUNTAIN_ALERT_FLAGS, KIND_ERROR
from petkit_local.utils.coerce import to_float, to_int

if TYPE_CHECKING:
    from petkit_local.devices.ble.registry import BLEDevice
    from petkit_local.events.store import EventStore

log = logging.getLogger(__name__)


async def record_alerts(store: EventStore | None, ble: BLEDevice,
                        states: Mapping[str, Any] | None, *, hub: Any = None,
                        parent_id: int | None = None, now: float | None = None) -> int:
    """Store a row for each warning that began or ended with this status.

    `states` is what THIS reading carried: a flag it did not carry says
    nothing. Returns how many rows were written. Never raises: a store that
    fails is logged and the change is tried again at the next reading.
    """
    if store is None or not states:
        return 0
    ts = time.time() if now is None else now
    history = ble.history if isinstance(ble.history, dict) else {}
    kept = history.get("alerts")
    was = dict(kept) if isinstance(kept, dict) else {}
    alerts = dict(was)
    written = 0
    for flag in BLE_FOUNTAIN_ALERT_FLAGS:
        raised = to_int(states.get(flag), None)
        if raised is None or bool(raised) == (flag in alerts):
            continue
        since = ts if raised else (to_float(alerts[flag], None) or ts)
        row = ingest.from_ble_alert(ble.petkit_id, ble.ble_type, flag, since,
                                    ended=None if raised else ts)
        try:
            await store.record_event(row)
        except Exception:  # noqa: BLE001 - a lost row must not take the reading down
            log.exception("%s (id=%d): storing the %s warning failed",
                          ble.ble_type.upper(), ble.petkit_id, flag)
            continue
        if raised:
            alerts[flag] = since
        else:
            del alerts[flag]
        written += 1
        if hub is not None:
            # `is_new` False: for the panel and the app's live feed to look
            # again, not a phone notification.
            hub.publish("event", ble.petkit_id,
                        f"{BLE_FOUNTAIN_ALERT_FLAGS[flag]}: {'started' if raised else 'over'}",
                        detail={"event_kind": KIND_ERROR, "device_id": ble.petkit_id,
                                "device_type": ble.ble_type, "is_new": False,
                                "parent_id": parent_id})
    if alerts != was:
        # Read again: the rows were awaited, and the drinks' cursor lives here too.
        latest = ble.history if isinstance(ble.history, dict) else {}
        ble.history = {**latest, "alerts": alerts}
    return written
