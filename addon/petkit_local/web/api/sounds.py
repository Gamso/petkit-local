"""Custom sounds: upload, list, delete, play and select.

A camera feeder can play custom audio through its speaker. The flow:

1. Upload an audio file through this API; it is converted to the one format
   the device plays (``media/sounds.py``, which also keeps the list)
2. The sound appears in ``dev_sound_get`` for the device to download
3. ``property.set{selectedSound: N}`` selects the active sound
4. ``thing/service/play_sound{soundId: N}`` plays it

Sound files live in ``{data_dir}/sounds/{device_id}/`` with a metadata
sidecar ``sounds.json``. The device downloads them over plain HTTP from the
device API port, at ``/sounds/{device_id}/{filename}``
(``http/handlers/stubs.py::handle_sound_download``); the bucket serves the
same path, but over TLS the feeder's downloader cannot speak.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from aiohttp import web

from petkit_local.ha.commands import make_mqtt_property_set, _envelope
from petkit_local.media.sounds import (
    MAX_SOUNDS_PER_DEVICE, META_LOCK, TranscodeError, describe, load_sounds, save_sounds,
    sound_path, sounds_dir, transcode_to_adts,
)
from petkit_local.utils.jsonio import atomic_write_bytes
from petkit_local.utils.paths import sanitize_filename
from petkit_local.web.api._common import _device_or_404, _deliver, _refuse
from petkit_local.web.appkeys import BRIDGE, CFG, HUB

log = logging.getLogger(__name__)

MAX_SOUND_SIZE = 2 * 1024 * 1024  # 2 MB


def _data_dir(request: web.Request) -> str:
    """The PANEL app's data directory."""
    return request.app[CFG].get("data_dir", "/data")


def _next_id(sounds: list[dict[str, Any]]) -> int:
    if not sounds:
        return 1
    return max(s["id"] for s in sounds) + 1


def _hub_and_bridge(request: web.Request) -> tuple[Any, Any]:
    """The panel's event hub and MQTT bridge.

    Play and Select looked the hub up as "event_hub", which is not a key of
    the panel app (`web/appkeys.py`), so every click answered 400 "no event hub".
    """
    return request.app.get(HUB), request.app.get(BRIDGE)


async def api_sounds_list(request: web.Request) -> web.Response:
    d = _device_or_404(request)
    sounds = load_sounds(_data_dir(request), d.petkit_id)
    return web.json_response({"sounds": sounds})


async def _read_capped(field: Any, limit: int) -> bytes | None:
    """The upload's bytes, or None once it passes `limit`.

    Read in chunks so the cap holds WHILE reading: `field.read()` takes the
    whole part into memory before anything can measure it, and a multipart
    body is not bound by the application's `client_max_size`.
    """
    buf = bytearray()
    while chunk := await field.read_chunk(64 * 1024):
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


async def api_sounds_upload(request: web.Request) -> web.Response:
    d = _device_or_404(request)
    data_dir = _data_dir(request)
    if len(load_sounds(data_dir, d.petkit_id)) >= MAX_SOUNDS_PER_DEVICE:
        raise _refuse(web.HTTPBadRequest, f"max {MAX_SOUNDS_PER_DEVICE} sounds")

    reader = await request.multipart()
    field = await reader.next()
    if field is None or field.name != "file":
        raise _refuse(web.HTTPBadRequest, "missing file field")

    # A label only: it is shown in the panel and never becomes a path.
    name = sanitize_filename(os.path.splitext(os.path.basename(field.filename or ""))[0],
                             fallback="sound", max_length=64)
    data = await _read_capped(field, MAX_SOUND_SIZE)
    if data is None:
        raise _refuse(web.HTTPBadRequest, f"file too large (max {MAX_SOUND_SIZE // 1024}KB)")
    if not data:
        raise _refuse(web.HTTPBadRequest, "empty file")

    # The device keeps a download as `/opt/user_feed_over_<id>.aac` and plays
    # it through the ADTS parser its own prompts use, whatever the upload
    # was -- an .m4a from a phone went down fine and never made a sound. So
    # every upload becomes ADTS AAC-LC 16 kHz mono here (`media/sounds.py`),
    # and the entry carries the duration the device is told.
    try:
        adts = await transcode_to_adts(data)
    except TranscodeError as e:
        raise _refuse(web.HTTPBadRequest, f"could not convert {name}: {e}") from None

    # Read again under the lock: the conversion was awaited, and a second
    # upload (or the startup conversion) may have written the list since.
    async with META_LOCK:
        sounds = load_sounds(data_dir, d.petkit_id)
        if len(sounds) >= MAX_SOUNDS_PER_DEVICE:
            raise _refuse(web.HTTPBadRequest, f"max {MAX_SOUNDS_PER_DEVICE} sounds")
        sound_id = _next_id(sounds)
        filename = f"sound_{sound_id}.aac"  # always .aac, whatever came in
        entry: dict[str, Any] = {
            "id": sound_id,
            "name": name,
            "filename": filename,
            **describe(adts),
            "uploaded_at": int(time.time()),
        }
        sounds.append(entry)
        await asyncio.to_thread(
            atomic_write_bytes, os.path.join(sounds_dir(data_dir, d.petkit_id), filename), adts)
        await asyncio.to_thread(save_sounds, data_dir, d.petkit_id, sounds)

    # No `property.set{soundList}` push here any more. It was this add-on's
    # invention, not something the cloud sends, and the firmware's handler
    # for that key parses the entries with the same unchecked field reads as
    # `dev_sound_get` -- one more way to crash ctrl for no gain: the device
    # fetches the list itself at boot, on a poll, and the moment a sound is
    # selected ("select sound file_id, re-download"). Select is the trigger.

    log.info("Uploaded sound %d for device %d: %s (%d bytes in, %d bytes ADTS, %d s)",
             sound_id, d.petkit_id, filename, len(data), entry["size"], entry["duration"])
    return web.json_response({"ok": True, "sound": entry})


async def api_sounds_delete(request: web.Request) -> web.Response:
    d = _device_or_404(request)
    try:
        sound_id = int(request.match_info["sound_id"])
    except (ValueError, KeyError):
        raise _refuse(web.HTTPBadRequest, "bad sound_id") from None

    data_dir = _data_dir(request)
    async with META_LOCK:
        sounds = load_sounds(data_dir, d.petkit_id)
        entry = next((s for s in sounds if s["id"] == sound_id), None)
        if entry is None:
            raise _refuse(web.HTTPNotFound, "sound not found")

        filepath = sound_path(data_dir, d.petkit_id, entry["filename"])
        if filepath and os.path.isfile(filepath):
            os.remove(filepath)

        sounds = [s for s in sounds if s["id"] != sound_id]
        save_sounds(data_dir, d.petkit_id, sounds)

    log.info("Deleted sound %d for device %d", sound_id, d.petkit_id)
    return web.json_response({"ok": True})


async def api_sounds_play(request: web.Request) -> web.Response:
    d = _device_or_404(request)
    try:
        sound_id = int(request.match_info["sound_id"])
    except (ValueError, KeyError):
        raise _refuse(web.HTTPBadRequest, "bad sound_id") from None

    hub, bridge = _hub_and_bridge(request)
    if not hub:
        raise _refuse(web.HTTPBadRequest, "no event hub")

    envelope = _envelope("thing.service.play_sound", {"soundId": sound_id})
    return await _deliver(hub, bridge, d, "play_sound", envelope)


async def api_sounds_select(request: web.Request) -> web.Response:
    d = _device_or_404(request)
    try:
        sound_id = int(request.match_info["sound_id"])
    except (ValueError, KeyError):
        raise _refuse(web.HTTPBadRequest, "bad sound_id") from None

    d.config.setdefault("settings", {})["selectedSound"] = sound_id

    hub, bridge = _hub_and_bridge(request)
    if not hub:
        raise _refuse(web.HTTPBadRequest, "no event hub")

    envelope = make_mqtt_property_set({"selectedSound": sound_id})
    return await _deliver(hub, bridge, d, "property/set", envelope)
