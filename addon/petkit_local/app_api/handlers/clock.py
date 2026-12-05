"""`/app/v1/devices/{id}/timezone`: the UTC offset a device keeps its clock in.

A device runs its meals and cleaning times on its own clock, so a wrong offset
moves every one of them. The view and the push are `ha/timezone_sync.py`'s,
shared with the panel's override, so both show and send the same thing.
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from petkit_local.app_api.appkeys import COMMAND_SINK, HA_PUBLISHER, HUB, REGISTRY
from petkit_local.app_api.handlers._common import device_or_404, json_body
from petkit_local.app_api.middleware import ApiError
from petkit_local.devices.base import Device
from petkit_local.ha.command_router import DELIVERED_MQTT, DELIVERED_QUEUED
from petkit_local.ha.timezone_sync import TZ_MAX, TZ_MIN, push_timezone, timezone_view


def _view(device: Device) -> dict[str, Any]:
    """`DeviceTimezone`: what the device uses, and where that came from."""
    view = timezone_view(device)
    return {key: view[key] for key in ("effective", "override", "reported", "locale", "source")}


async def get_timezone(request: web.Request) -> web.Response:
    """`GET /app/v1/devices/{id}/timezone` -> `DeviceTimezone`."""
    return web.json_response(_view(device_or_404(request)))


async def put_timezone(request: web.Request) -> web.Response:
    """`PUT /app/v1/devices/{id}/timezone {"override": hours | null}` -> `TimezoneWriteResult`.

    A number fixes the offset (hours, -12 to 14, quarter hours allowed);
    null goes back to the one read from the device's zone. Either way the
    effective offset is pushed to the device at once: over MQTT when it holds a
    session, else queued for its heartbeat.

    Raises:
        ApiError: 400 without `override`, 422 `invalid_timezone` for anything
            but null or a number in range.
    """
    device = device_or_404(request)
    body = await json_body(request)
    if "override" not in body:
        raise ApiError(400, "bad_request", "send {\"override\": hours or null}")
    raw = body["override"]
    if raw is None:
        device.config.pop("timezone", None)
    else:
        # `bool` is an int in Python, and would be read as UTC or UTC+1.
        if isinstance(raw, bool) or not isinstance(raw, int | float) or not TZ_MIN <= raw <= TZ_MAX:
            raise ApiError(422, "invalid_timezone",
                           f"override is null or a number of hours from {TZ_MIN:g} to {TZ_MAX:g}")
        device.config["timezone"] = float(raw)
    pushed = await push_timezone(device, request.app.get(COMMAND_SINK), request.app.get(HUB))
    request.app[REGISTRY].save()
    publisher = request.app.get(HA_PUBLISHER)
    if publisher is not None:
        await publisher.publish_state(device)
    delivered = DELIVERED_MQTT if pushed == "mqtt" else DELIVERED_QUEUED
    return web.json_response({"ok": True, "delivered": delivered, "timezone": _view(device)})
