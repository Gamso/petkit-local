"""The "Check for updates" button: what PetKit lists against what a device runs."""
from __future__ import annotations

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.devices import firmware_check
from petkit_local.devices.base import Device
from petkit_local.devices.ble import BLERegistry
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app


@pytest.mark.parametrize("installed, listed, status", [
    ("1.652", "1.652", "current"),
    ("1.652", "1.660", "update"),
    # Numbers, not text: "1.1000" sorts before "1.652" as a string.
    ("1.652", "1.1000", "update"),
    ("1.652", "1.267", "older"),
    ("916", "943", "update"),
    # Numbered differently, so no order is claimed.
    ("916", "1.920", "different"),
    ("1.652", "1.652-beta", "different"),
    ("", "1.652", "different"),
])
def test_versions_are_only_ordered_when_numbered_alike(installed, listed, status):
    assert firmware_check.compare(installed, listed) == status


@pytest.mark.parametrize("version", [None, True, "", "../../etc", {"a": 1}, "9" * 40])
def test_an_unusable_version_is_not_kept(version):
    device = Device(device_type="t4", petkit_id=100)
    assert firmware_check.record(device.config, version) is False
    assert firmware_check.view(device.config, device.firmware) is None


#: What a real D4SH sends (proxied, 2026-11-21), and nothing else gets it an answer.
QUESTION = {"hardware": "2", "firmware": "916",
            "firmwareDetails": '[{"module":"app","version":263864},{"module":"soc","version":253703}]'}


async def _setup(reply, *, device_type="d4sh", firmware="916", question=QUESTION):
    """The panel with one device, over a PetKit cloud that answers `reply`."""
    asked: list[dict] = []

    async def ota_check(request):
        asked.append({"x": request.headers.get("X-Device", ""), **await request.post()})
        return web.json_response(reply)

    cloud_app = web.Application()
    cloud_app.router.add_post(f"/6/{device_type}/dev_ota_check", ota_check)
    cloud = TestClient(TestServer(cloud_app))
    await cloud.start_server()

    reg = DeviceRegistry()
    device = reg.get_or_create(petkit_id=100, device_type=device_type, serial_number="SN100",
                               firmware=firmware)
    if question:
        assert firmware_check.note_question(device.config, question)
    app = create_panel_app(reg, BLERegistry(), EventHub(), {"api_url": "http://192.0.2.5/6/"},
                           live_config={"proxy_upstream": str(cloud.make_url("")).rstrip("/")})
    client = TestClient(TestServer(app))
    await client.start_server()
    return client, cloud, device, asked


async def test_the_button_asks_once_and_the_answer_stays_on_the_page():
    listing = {"result": {"firmwareId": 7, "version": "943", "details": [{"module": "rootfs"}]}}
    client, cloud, device, asked = await _setup(listing)
    try:
        page = await (await client.get("/api/devices/100")).json()
        assert page["firmware_check"] is None and asked == []

        r = await client.post("/api/devices/100/firmware/check")
        assert r.status == 200 and (await r.json())["check"]["status"] == "update"
        assert len(asked) == 1 and "id=100&" in asked[0].pop("x")
        assert asked[0] == {**QUESTION, "force": "0"}

        # Reading the page asks nothing more, and nothing is offered to the device.
        page = await (await client.get("/api/devices/100")).json()
        assert page["firmware_check"]["version"] == "943" and page["firmware_check"]["checked_at"]
        assert len(asked) == 1 and device.command_queue == []

        # Updated since: the same answer no longer calls it out of date.
        device.firmware = "943"
        page = await (await client.get("/api/devices/100")).json()
        assert page["firmware_check"]["status"] == "current"
    finally:
        await client.close()
        await cloud.close()


async def test_an_empty_answer_to_its_own_question_means_up_to_date():
    client, cloud, _, _ = await _setup({"result": {}})
    try:
        r = await client.post("/api/devices/100/firmware/check")
        check = (await r.json())["check"]
        assert r.status == 200 and check["status"] == "current" and check["version"] == "916"
    finally:
        await client.close()
        await cloud.close()


@pytest.mark.parametrize("question", [None, {**QUESTION, "firmware": "900"}])
async def test_petkit_is_not_asked_before_the_device_has(question):
    client, cloud, device, asked = await _setup({"result": {}}, question=question)
    try:
        r = await client.post("/api/devices/100/firmware/check")
        assert r.status == 409 and (await r.json())["error"].startswith("Not yet")
        page = await (await client.get("/api/devices/100")).json()
        assert page["firmware_check_waiting"] is True
        # It asks: from then on so can we.
        firmware_check.note_question(device.config, QUESTION)
        page = await (await client.get("/api/devices/100")).json()
        assert page["firmware_check_waiting"] is False
        assert asked == [] and firmware_check.view(device.config, device.firmware) is None
    finally:
        await client.close()
        await cloud.close()


async def test_an_esp32_that_has_not_asked_gets_its_models_listing():
    listing = {"result": {"version": "1.660", "details": [{"module": "userbin"}]}}
    client, cloud, _, asked = await _setup(listing, device_type="t4", firmware="1.652",
                                           question=None)
    try:
        r = await client.post("/api/devices/100/firmware/check")
        assert (await r.json())["check"]["status"] == "update" and asked[0]["force"] == "1"
    finally:
        await client.close()
        await cloud.close()


@pytest.mark.parametrize("form", [
    {}, {**QUESTION, "hardware": "x"}, {**QUESTION, "firmware": "../x"},
    {**QUESTION, "firmwareDetails": "{"}, {**QUESTION, "firmwareDetails": "{}"},
    {**QUESTION, "firmwareDetails": "[" * 2000}, {**QUESTION, "firmwareDetails": f"[{'1,' * 2000}1]"},
])
def test_a_malformed_question_is_not_kept(form):
    store: dict = {}
    assert firmware_check.note_question(store, form) is False and store == {}


async def test_a_refusal_is_said_and_the_last_answer_is_kept():
    client, cloud, device, _ = await _setup({"error": {"code": 704, "msg": "sign"}})
    firmware_check.record(device.config, "916")
    try:
        r = await client.post("/api/devices/100/firmware/check")
        assert r.status == 502 and "704" in (await r.json())["error"]
        assert firmware_check.view(device.config, device.firmware)["version"] == "916"
    finally:
        await client.close()
        await cloud.close()


async def test_an_unreachable_petkit_is_said_plainly():
    client, cloud, device, _ = await _setup({})
    await cloud.close()
    try:
        r = await client.post("/api/devices/100/firmware/check")
        assert r.status == 502
        assert (await r.json())["error"] == "PetKit could not be reached"
    finally:
        await client.close()
