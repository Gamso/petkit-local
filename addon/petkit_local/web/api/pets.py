"""Pets: CRUD, the reference photos a device's NPU matches against, and import.

The photos are the point. A pet row on its own does nothing; what makes
recognition work is the JPEGs `dev_discern_pic` serves to the device, so this
module owns storing them, serving them back to the panel, and fetching the ones
the PetKit account already holds.

Import is a button, never a poller. A pet arrives under a NEW local id with
PetKit's own id bound as an alias, because that foreign id is what a box still
matching against cloud-cached faces reports.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

import aiohttp
from aiohttp import web

from petkit_local.ai.face_quality import MIN_FACE_SIDE, assess_face_photo
from petkit_local.ai.pets import (
    FACE_EMPTY, FACE_LIMIT, FACE_NOT_JPEG, FACE_SMALL, cloud_pets, entered_weight,
)
from petkit_local.events.store import MAX_FACES_PER_PET
from petkit_local.http.cloud_fetch import CLOUD_TIMEOUT, CloudRefused, fetch_as_device
from petkit_local.utils.coerce import to_int
from petkit_local.utils.paths import UnsafePathError, safe_join
from petkit_local.web.api._common import (
    _cloud_upstream, _face_summaries, _face_summary, _json_body, _path_id, _pets_by_id,
)
from petkit_local.web.appkeys import CFG, EVENT_STORE, HA_PUBLISHER, PET_REGISTRY, REGISTRY

log = logging.getLogger(__name__)

#: `PetRegistry.face_refusal`'s reasons, as the panel words them.
_FACE_REFUSALS = {
    FACE_EMPTY: "empty body",
    FACE_NOT_JPEG: "not a valid JPEG",
    FACE_SMALL: f"too small: at least {MIN_FACE_SIDE} px on the short side",
    FACE_LIMIT: f"at most {MAX_FACES_PER_PET} photos per pet",
}


#: The span of the weight chart, and the most visits it is drawn from: 30 days of
#: a cat that goes 16 times a day.
_WEIGHT_CHART_DAYS = 30
_WEIGHT_CHART_VISITS = 500


async def api_pets_list_create(request: web.Request) -> web.Response:
    """List the pets, or create one.

    GET answers `{"pets": [...]}`, each with when it last used a litter box and
    last ate (`last_visit_ts`, `last_meal_ts`, null for never seen); POST `{"pet": {...}}`. A `name` is required;
    unparseable `device_ids` degrade to "no devices" rather than failing the
    create, since the link can be fixed afterwards. A new pet is immediately
    published to HA as its own virtual device.
    """
    pet_registry = request.app.get(PET_REGISTRY)
    if pet_registry is None:
        return web.json_response({"error": "pet registry not available"}, status=400)

    if request.method == "GET":
        pets = list((await _pets_by_id(request)).values())
        store = request.app.get(EVENT_STORE)
        for pet in pets if store is not None else []:
            pet["last_visit_ts"] = (await store.pet_visit_stats(pet["id"]))["last_visit_ts"]
            pet["last_meal_ts"] = await store.pet_last_meal_ts(pet["id"])
        return web.json_response({"pets": pets})

    body = await _json_body(request)

    name = str(body.get("name", "")).strip()
    if not name:
        return web.json_response({"error": "name required"}, status=400)
    try:
        device_ids = [int(x) for x in (body.get("device_ids") or [])]
    except (TypeError, ValueError):
        device_ids = []

    pet = await pet_registry.create(name, device_ids=device_ids,
                                    weight=entered_weight(body.get("weight")))
    ha_publisher = request.app.get(HA_PUBLISHER)
    if ha_publisher is not None:
        await ha_publisher.publish_pet_discovery(pet)
    return web.json_response({"pet": pet})


async def api_pet_detail(request: web.Request) -> web.Response:
    """Read, update or delete one pet.

    GET/POST answer `{"pet": {...}}`, DELETE `{"ok": bool}`.
    POST is a partial update: only the fields present in the body are touched,
    and a `device_ids` that will not parse is skipped rather than clearing the
    links.

    `weight` is the weight the owner types (kg). Changing it also resets the
    learned weight, as does `reset_learned_weight: true` on its own: a new
    number is a correction, and a correction the learned value went on
    overriding would be one the owner could not make.
    """
    pet_registry = request.app.get(PET_REGISTRY)
    if pet_registry is None:
        return web.json_response({"error": "pet registry not available"}, status=400)
    pid = _path_id(request)

    if request.method == "DELETE":
        return web.json_response({"ok": await pet_registry.delete(pid)})

    if request.method == "GET":
        pet = await pet_registry.get(pid)
        if pet is None:
            return web.json_response({"error": "not found"}, status=404)
        return web.json_response({"pet": pet})

    body = await _json_body(request)

    # Read before the update: the alias bookkeeping below needs to know which
    # ids are being REMOVED, and after the write that information is gone.
    before = await pet_registry.get(pid)
    if before is None:
        return web.json_response({"error": "not found"}, status=404)

    fields: dict[str, Any] = {}
    if "name" in body:
        fields["name"] = str(body["name"]).strip()
    if "device_ids" in body:
        try:
            fields["device_ids_json"] = [int(x) for x in body["device_ids"]]
        except (TypeError, ValueError):
            pass
    if "device_pet_ids" in body:
        # Identities the device reports that are not ours — see
        # ai/pets.py::resolve_pet_ref. Same skip-on-garbage rule as above:
        # dropping an existing binding by accident would silently un-attribute
        # every event it covers.
        try:
            fields["device_pet_ids_json"] = json.dumps(
                [int(x) for x in body["device_pet_ids"]])
        except (TypeError, ValueError):
            pass
    if "weight" in body:
        fields["weight"] = entered_weight(body["weight"])

    pet = await pet_registry.edit(
        pid, reset_learned=bool(body.get("reset_learned_weight")), **fields)
    if pet is None:
        return web.json_response({"error": "not found"}, status=404)

    # Binding a foreign identity is retroactive: the events already carry it in
    # `pet_ref`, so attributing them is a single UPDATE and the user sees their
    # history named the moment they confirm the mapping.
    #
    # Three cases, and the last two are why this is not just a loop over the
    # new list. An id REMOVED from the list has to have its events cleared, or
    # history stays on this pet while new events resolve to nobody. An id taken
    # from ANOTHER pet has to be removed from that pet's list, or
    # `resolve_pet_ref` keeps handing future events to whichever id is lower
    # while the history has already moved — the two would diverge permanently,
    # with no way back through the UI.
    bound = 0
    store = request.app.get(EVENT_STORE)
    if "device_pet_ids_json" in fields and store is not None:
        wanted = set(json.loads(fields["device_pet_ids_json"]))
        try:
            had = set(json.loads(before.get("device_pet_ids_json") or "[]"))
        except (json.JSONDecodeError, TypeError):
            had = set()

        for ref in had - wanted:
            bound += await store.bind_pet_ref(ref, None)

        for ref in wanted:
            for other in await store.pets_claiming_ref(ref):
                if other == pid:
                    continue
                other_pet = await pet_registry.get(other)
                try:
                    aliases = json.loads((other_pet or {}).get("device_pet_ids_json") or "[]")
                except (json.JSONDecodeError, TypeError):
                    aliases = []
                await pet_registry.update(
                    other, device_pet_ids_json=json.dumps([a for a in aliases if a != ref]))
            bound += await store.bind_pet_ref(ref, pid)

    ha_publisher = request.app.get(HA_PUBLISHER)
    if ha_publisher is not None:
        await ha_publisher.publish_pet_discovery(pet)
    return web.json_response({"pet": pet, "bound_events": bound})


async def api_pet_weights(request: web.Request) -> web.Response:
    """What a pet weighed on its litter-box visits of the last 30 days.

    GET answers `{"weights": [[timestamp, grams], ...]}`, oldest first; empty
    for a pet no box has weighed.
    """
    store = request.app.get(EVENT_STORE)
    if store is None:
        return web.json_response({"error": "event store not available"}, status=400)
    pets = await _pets_by_id(request)
    pid = _path_id(request)
    if pid not in pets:
        return web.json_response({"error": "not found"}, status=404)
    history = await store.pet_weight_history(
        pid, limit=_WEIGHT_CHART_VISITS, since=time.time() - _WEIGHT_CHART_DAYS * 86400)
    return web.json_response({"weights": [[ts, grams] for ts, grams in reversed(history)]})


async def api_pet_faces(request: web.Request) -> web.Response:
    """List a pet's reference photos, or add one.

    GET answers `{"faces": [{id, url, accepted_by, waiting_for}]}`. POST takes
    the raw image bytes (not a multipart form) and answers
    `{"face": {...}, "quality": {checked, warnings}}`; only a real JPEG of at
    least `MIN_FACE_SIDE` px on the short side is accepted, since
    `dev_discern_pic` only ever serves JPEGs to the device. `quality` is
    `ai/face_quality.py`'s verdict on the photo as uploaded: warnings, never a
    refusal.

    A pet holds at most `MAX_FACES_PER_PET` photos — the firmware has its own
    "Too many face picture" guard whose limit we could not recover, so we stop
    at the largest count the real cloud was seen to serve.
    """
    pet_registry = request.app.get(PET_REGISTRY)
    if pet_registry is None:
        return web.json_response({"error": "pet registry not available"}, status=400)
    pid = _path_id(request)
    pet = await pet_registry.get(pid)
    if pet is None:
        return web.json_response({"error": "not found"}, status=404)
    devices = request.app.get(REGISTRY)

    if request.method == "GET":
        return web.json_response({"faces": await _face_summaries(pet_registry, pet, devices)})

    data = await request.read()
    refusal = await pet_registry.face_refusal(pid, data)
    if refusal is not None:
        return web.json_response({"error": _FACE_REFUSALS[refusal]}, status=400)

    # On the bytes as uploaded: normalising first would judge our own resize.
    quality = await assess_face_photo(data)
    face = await pet_registry.add_face(pid, data)
    if face is None:
        return web.json_response({"error": "could not store photo"}, status=400)
    return web.json_response({"face": _face_summary(pet, face, devices),
                              "quality": quality.as_json()})


async def _owned_face(request: web.Request) -> dict[str, Any] | None:
    """The face named by `{id}/{face_id}`, or None unless that pet owns it.

    Both ids are in the path and BOTH have to be checked. Matching only
    `face_id` made `DELETE /api/pets/999/faces/3` delete face 3 whoever owned
    it, unlink its file and answer `{"ok": true}` — a destructive route acting
    on an ownership assumption it never verified. A stale panel tab is enough
    to trigger that.
    """
    pet_registry = request.app.get(PET_REGISTRY)
    if pet_registry is None:
        return None
    try:
        pid = int(request.match_info["id"])
        face_id = int(request.match_info["face_id"])
    except ValueError:
        return None
    return await pet_registry.owned_face(pid, face_id)


async def api_pet_face_detail(request: web.Request) -> web.Response:
    """DELETE one reference photo; answers `{"ok": bool}`."""
    pet_registry = request.app.get(PET_REGISTRY)
    if pet_registry is None:
        return web.json_response({"error": "pet registry not available"}, status=400)
    face = await _owned_face(request)
    if face is None:
        return web.json_response({"error": "not found"}, status=404)
    return web.json_response({"ok": await pet_registry.delete_face(face["id"])})


async def api_pet_face_photo(request: web.Request) -> web.Response:
    """Serve one reference photo to the PANEL.

    The device fetches these from `/faces/{filename}` on the device-facing app;
    that is a different aiohttp application on a different port, so the panel
    cannot link to it and needs its own route to show a thumbnail.
    """
    face = await _owned_face(request)
    if face is None or not face.get("photo_path"):
        return web.Response(status=404, text="not found")

    # The stored path is re-resolved against the faces directory rather than
    # trusted. Every writer today goes through `safe_join`, so this is
    # unreachable — but `photo_path` is a writable column and this route is on
    # an unauthenticated panel, so it must not depend on that staying true.
    # Same reasoning as handlers/discern.py::handle_faces.
    faces_dir = os.path.join(request.app[CFG].get("data_dir", "/data"), "faces")
    try:
        path = safe_join(faces_dir, os.path.basename(face["photo_path"]))
    except UnsafePathError:
        return web.Response(status=404, text="not found")
    if not os.path.isfile(path):
        return web.Response(status=404, text="not found")
    return web.FileResponse(path)


async def api_pets_unbound(request: web.Request) -> web.Response:
    """Identities the device reported that match no pet row.

    Answers `{"unbound": [{pet_ref, count, last_ts}]}`. These are normally ids
    a box cached from PetKit's cloud before the takeover; the user binds one to
    a pet via `POST /api/pets/{id}` `device_pet_ids`, and that backfills every
    past event carrying it. We never guess the mapping — with one pet in the
    table the guess would even look right, and be wrong the day a second
    animal appears.
    """
    store = request.app.get(EVENT_STORE)
    if store is None:
        return web.json_response({"error": "event store not available"}, status=400)
    return web.json_response({"unbound": await store.unbound_pet_refs()})


#: Cap on one downloaded reference photo. PetKit's are 224x224 face crops of a
#: few KB; the cap is loose enough not to matter and tight enough that a reply
#: pointing at something enormous cannot fill the disk before it is rejected.
MAX_FACE_DOWNLOAD_BYTES = 4 * 1024 * 1024

#: Per-photo, not per-import: one unreachable URL must not hold up the rest.
FACE_DOWNLOAD_TIMEOUT = 20


async def _fetch_cloud_face(session: aiohttp.ClientSession, url: str) -> bytes | None:
    """Download one reference photo, or None if it could not be had.

    No new trust is extended by this. These are the exact URLs PetKit names in
    the device's own `dev_discern_pic`: the photos the device fetches itself,
    or that proxy mode fetches for it to serve normalised
    (`ai/cloud_faces.py`). What is new is only that the owner asked for a copy.

    Read in chunks against a cap rather than with `read()`: the size is
    whatever the far end claims, and a `Content-Length` is not a promise.
    `add_face` then does the real validation, since JPEG magic bytes are the
    only thing that makes these bytes a face photo.
    """
    try:
        async with session.get(url) as resp:
            if resp.status != 200:
                log.info("Face photo %s answered %d", url, resp.status)
                return None
            data = bytearray()
            async for chunk in resp.content.iter_chunked(64 * 1024):
                data.extend(chunk)
                if len(data) > MAX_FACE_DOWNLOAD_BYTES:
                    log.warning("Face photo %s is over %d bytes - refused",
                                url, MAX_FACE_DOWNLOAD_BYTES)
                    return None
            return bytes(data)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.info("Could not fetch the face photo at %s", url, exc_info=True)
        return None


async def api_pets_import(request: web.Request) -> web.Response:
    """Ask PetKit which pets this device recognises, and bring them across.

    POST body: `{device_id}`.

    `dev_discern_pic` is the account's recognition set for one device: which
    animals it matches against, and where their reference photos live. This
    asks for it once, on a button, and then downloads those photos.

    Each pet arrives under a NEW local id with PetKit's own id bound to it as a
    `device_pet_ids_json` alias. That binding is worth as much as the photos: a
    box still matching against cloud-cached faces reports THAT id, so the alias
    is what makes its events resolve — and `bind_pet_ref` applies it to the
    history retroactively, naming events already recorded.

    Names are not in that payload — a pet's name lives in the account API,
    which no device ever asks for — so an imported pet is called
    `PetKit pet <id>` until somebody renames it. Nothing is invented.
    """
    pet_registry = request.app.get(PET_REGISTRY)
    if pet_registry is None:
        return web.json_response({"error": "pet registry not available"}, status=503)
    reg = request.app[REGISTRY]

    body = await _json_body(request)
    if not isinstance(body, dict):
        return web.json_response({"error": "expected an object"}, status=400)

    device = reg.get(to_int(body.get("device_id"), 0) or 0)
    if device is None:
        return web.json_response({"error": "no such device"}, status=404)

    async with aiohttp.ClientSession(timeout=CLOUD_TIMEOUT) as session:
        try:
            payload = await fetch_as_device(
                session, _cloud_upstream(request), device, "dev_discern_pic")
        except CloudRefused as e:
            return web.json_response({"error": str(e)}, status=502)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            return web.json_response(
                {"error": f"could not reach PetKit: {e}"}, status=502)

        store = request.app.get(EVENT_STORE)
        results = []
        for entry in cloud_pets(payload, device.petkit_id):
            pet_ref = entry["pet_ref"]
            if await pet_registry.resolve_pet_ref(pet_ref) is not None:
                results.append({"pet_ref": pet_ref, "outcome": "already yours"})
                continue

            pet = await pet_registry.create(f"PetKit pet {pet_ref}",
                                            device_ids=[device.petkit_id])
            await pet_registry.update(pet["id"],
                                      device_pet_ids_json=json.dumps([pet_ref]))
            bound = await store.bind_pet_ref(pet_ref, pet["id"]) if store else 0

            faces = 0
            for face in entry["faces"]:
                data = await _fetch_cloud_face(session, face.get("url", ""))
                if data and await pet_registry.add_face(pet["id"], data):
                    faces += 1

            pet = await pet_registry.get(pet["id"])
            ha_publisher = request.app.get(HA_PUBLISHER)
            if ha_publisher is not None:
                await ha_publisher.publish_pet_discovery(pet)

            results.append({
                "pet_ref": pet_ref, "pet_id": pet["id"], "name": pet["name"],
                "faces_imported": faces, "faces_offered": len(entry["faces"]),
                "bound_events": bound, "outcome": "imported",
            })

    return web.json_response({
        "imported": sum(1 for r in results if r.get("outcome") == "imported"),
        "results": results,
    })
