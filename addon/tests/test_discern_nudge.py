"""A pet change reaches a camera now, not at its next own request (issue #174).

Verified on a D4SH, fw 916: `thing.service.discern {"discern_get": 1}` over MQTT
was followed each time by `GET dev_discern_pic` 13-14 ms later. A D4H, fw 876,
did the same 58 ms after the heartbeat that carried it (issue #300).
"""
from __future__ import annotations

import json
from typing import Any

from aiohttp.test_utils import TestClient, TestServer

from petkit_local.ai.pets import PetRegistry
from petkit_local.devices.base import QUEUED_AT_KEY
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.ha.commands import discern_refresh, handle_ha_command
from petkit_local.ha.discern_nudge import DiscernNudger, nudge_now
from petkit_local.ha.entities.switches import AI_SWITCHES
from petkit_local.http.handlers.heartbeat import still_wanted
from petkit_local.http.server import create_app

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"A" * 60


class _Sink:
    """Stands in for the MQTT bridge: records what was published."""

    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[int, str, Any]] = []
        self.fail = fail

    async def publish_to_device(self, device: Any, suffix: str, payload: Any) -> None:
        if self.fail:
            raise ConnectionError("MQTT bridge not connected")
        self.sent.append((device.petkit_id, suffix, payload))


def _camera(reg: DeviceRegistry, petkit_id: int = 1, mqtt: bool = True):
    device = reg.get_or_create(petkit_id=petkit_id, device_type="t5", serial_number=f"SN{petkit_id}")
    device.mqtt_connected = mqtt
    return device


def test_the_command_is_the_discern_service_with_discern_get():
    suffix, envelope = discern_refresh()
    assert suffix == "discern"
    assert envelope["method"] == "thing.service.discern"
    assert envelope["params"] == {"discern_get": 1}


async def test_a_camera_on_mqtt_is_nudged():
    reg = DeviceRegistry()
    device = _camera(reg)
    sink = _Sink()
    assert await nudge_now(device, sink) is True
    [(device_id, suffix, envelope)] = sink.sent
    assert (device_id, suffix) == (1, "discern")
    assert envelope["params"] == {"discern_get": 1}


async def test_a_camera_on_http_is_nudged_at_its_next_heartbeat():
    """Through the real endpoint, in the shape the D4H of issue #300 obeyed."""
    reg = DeviceRegistry()
    device = _camera(reg, 1, mqtt=False)
    device.config["ai_observed"] = True
    app = create_app(reg, {"api_url": "http://server/6/"})
    async with TestClient(TestServer(app)) as client:
        async def commands() -> list[dict]:
            reply = await (await client.get("/6/poll/t5/heartbeat",
                                            headers={"X-Device": "id=1&sn=SN1"})).json()
            return [json.loads(e["content"]) for e in reply["result"] if "content" in e]

        await commands()
        sink = _Sink()
        assert await nudge_now(device, sink) is True
        assert await nudge_now(device, sink) is True   # one is enough
        assert sink.sent == []
        [content] = [c for c in await commands() if c.get("type") == "discern"]
        assert (content["msgType"], content["payload"]) == (2, {"discern_get": 1})
        assert not [c for c in await commands() if c.get("type") == "discern"]


async def test_a_camera_that_was_off_for_a_day_is_still_nudged():
    device = _camera(DeviceRegistry(), mqtt=False)
    await nudge_now(device, None)
    device.command_queue[0][QUEUED_AT_KEY] -= 86400
    assert len(still_wanted(device, device.pop_commands())) == 1


async def test_a_device_without_recognition_is_not():
    reg = DeviceRegistry()
    sink = _Sink()
    feeder = reg.get_or_create(petkit_id=2, device_type="d4", serial_number="SN2")
    feeder.mqtt_connected = True
    assert not feeder.supports_ai
    assert await nudge_now(feeder, sink) is False
    assert sink.sent == []
    assert feeder.command_queue == []


async def test_what_could_not_be_published_is_queued():
    reg = DeviceRegistry()
    for petkit_id, sink in ((1, _Sink(fail=True)), (2, None)):
        device = _camera(reg, petkit_id)
        assert await nudge_now(device, sink) is True
        assert len(device.command_queue) == 1


async def test_a_burst_of_requests_sends_each_device_one_nudge():
    reg = DeviceRegistry()
    _camera(reg, 1)
    _camera(reg, 2)
    sink = _Sink()
    nudger = DiscernNudger(reg, sink, delay=0)
    nudger.request([1])
    nudger.request([1, 2])
    nudger.request([999])   # no such device: skipped
    await nudger._task
    assert sorted(d for d, _, _ in sink.sent) == [1, 2]


async def test_a_request_during_a_flush_is_not_lost():
    reg = DeviceRegistry()
    _camera(reg, 1)
    _camera(reg, 2)

    class _Slow(_Sink):
        async def publish_to_device(self, device: Any, suffix: str, payload: Any) -> None:
            await super().publish_to_device(device, suffix, payload)
            if device.petkit_id == 1:
                nudger.request([2])

    sink = _Slow()
    nudger = DiscernNudger(reg, sink, delay=0)
    nudger.request([1])
    await nudger._task
    assert [d for d, _, _ in sink.sent] == [1, 2]


def test_the_facial_recognition_switch_nudges_a_device_on_either_transport():
    reg = DeviceRegistry()
    switch = AI_SWITCHES[0]
    on_mqtt = _camera(reg, 1)
    suffix, envelope = handle_ha_command(on_mqtt, switch, "OFF")
    assert (suffix, envelope["params"]) == ("discern", {"discern_get": 1})
    assert on_mqtt.config["ai_enabled"] is False
    off_mqtt = _camera(reg, 2, mqtt=False)
    assert handle_ha_command(off_mqtt, switch, "ON")[0] == "discern"
    assert off_mqtt.config["ai_enabled"] is True


async def test_registry_reports_the_devices_a_photo_change_touches(pet_registry: PetRegistry):
    seen: list[set[int]] = []
    pet_registry.set_change_listener(lambda ids: seen.append(set(ids)))

    pet = await pet_registry.create("Louki", device_ids=[1, 2])
    await pet_registry.edit(pet["id"], name="Louki II")
    assert seen == []   # no photo yet: in no device's list

    face = await pet_registry.add_face(pet["id"], JPEG_BYTES)
    assert seen == [{1, 2}]

    await pet_registry.edit(pet["id"], device_ids_json=[2, 3])
    assert seen[-1] == {1, 3}   # left 1, joined 3; 2 is unchanged

    await pet_registry.edit(pet["id"], weight=4.2)
    assert len(seen) == 2   # weight is not in `dev_discern_pic`

    assert await pet_registry.delete_face(face["id"])
    assert seen[-1] == {2, 3}

    await pet_registry.add_face(pet["id"], JPEG_BYTES)
    assert await pet_registry.delete(pet["id"])
    assert seen[-1] == {2, 3}


async def test_a_failing_listener_does_not_fail_the_write(pet_registry: PetRegistry):
    def boom(ids):
        raise RuntimeError("broker gone")

    pet_registry.set_change_listener(boom)
    pet = await pet_registry.create("Jazzy", device_ids=[1])
    assert await pet_registry.add_face(pet["id"], JPEG_BYTES) is not None
