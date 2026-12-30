"""The owner's PetKit account, and the one question asked with it."""
from __future__ import annotations

import hashlib
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.devices.ble import BLERegistry
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.http import cloud_account
from petkit_local.http.cloud_fetch import CloudRefused
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app

ACCOUNT = {"username": "owner@example.com", "password": "correct horse", "country": "fr"}
MD5 = hashlib.md5(b"correct horse").hexdigest()
UPDATE = {"version": 120, "note": "", "file": {"url": "https://cdn.example/x.bin"}}


class FakePetKit:
    """PetKit's passport and app API, with one session at a time."""

    def __init__(self) -> None:
        self.logins: list[dict] = []
        self.checks: list[dict] = []
        self.session = ""
        self.result: object = UPDATE
        self.login_error: dict | None = None

    @web.middleware
    async def front(self, request, handler):
        """PetKit's front server: aiohttp's own User-Agent is answered 403."""
        if "aiohttp" in request.headers.get("User-Agent", ""):
            return web.Response(status=403, text="<html>403 Forbidden</html>")
        return await handler(request)

    async def servers(self, request):
        return web.json_response({"result": {"list": [
            {"id": "FR", "gateway": f"http://{request.host}/latest/"}]}})

    async def login(self, request):
        self.logins.append(dict(await request.post()))
        if self.login_error:
            return web.json_response({"error": self.login_error})
        self.session = f"session-{len(self.logins)}"
        return web.json_response({"result": {"session": {"id": self.session}}})

    async def check(self, request):
        if not self.session or request.headers.get("X-Session") != self.session:
            return web.json_response({"error": {"code": 5, "msg": "expired"}})
        self.checks.append(dict(await request.post()))
        return web.json_response({"result": self.result})


@pytest.fixture
async def world(tmp_path, monkeypatch):
    petkit = FakePetKit()
    cloud_app = web.Application(middlewares=[petkit.front])
    cloud_app.router.add_get("/v1/regionservers", petkit.servers)
    cloud_app.router.add_post("/latest/user/login", petkit.login)
    cloud_app.router.add_post("/latest/ctw3/upgradeCheck", petkit.check)
    cloud = TestClient(TestServer(cloud_app))
    await cloud.start_server()
    monkeypatch.setattr(cloud_account, "PASSPORT", str(cloud.make_url("")).rstrip("/"))
    monkeypatch.setattr(cloud_account, "_check_gateway", lambda g: g)

    ble = BLERegistry()
    fountain = ble.register(ble_type="ctw3", petkit_id=901, link_with=300, mac="AABBCCDDEE02")
    fountain.record_version({"hardware": 1, "firmware": 111})
    ble.register(ble_type="w5", petkit_id=902, link_with=300, mac="AABBCCDDEE03")
    app = create_panel_app(DeviceRegistry(), ble, EventHub(),
                           {"api_url": "http://192.0.2.5/6/", "data_dir": str(tmp_path)})
    panel = TestClient(TestServer(app))
    await panel.start_server()
    yield panel, petkit, fountain, tmp_path / cloud_account.FILENAME
    await panel.close()
    await cloud.close()


async def _check(panel, accessory=901):
    r = await panel.post(f"/api/ble/{accessory}/firmware/check")
    return r.status, await r.json()


async def test_saving_signs_in_to_nothing_and_gives_nothing_back(world):
    panel, petkit, _, path = world
    r = await panel.post("/api/petkit-account", json=ACCOUNT)
    text = await r.text() + await (await panel.get("/api/petkit-account")).text()
    assert r.status == 200 and petkit.logins == []
    assert "correct horse" not in text and MD5 not in text
    assert "correct horse" not in path.read_text() and json.loads(path.read_text())["country"] == "FR"


async def test_a_check_signs_in_once_and_uses_that_session_again(world):
    panel, petkit, fountain, _ = world
    await panel.post("/api/petkit-account", json=ACCOUNT)
    status, body = await _check(panel)
    assert status == 200 and body["check"]["version"] == "1.120"
    assert body["check"]["status"] == "update"
    assert petkit.checks == [{"id": "901", "hardware": "1", "firmware": "111"}]
    assert petkit.logins[0]["password"] == MD5 and petkit.logins[0]["region"] == "fr"

    await _check(panel)
    assert len(petkit.logins) == 1 and len(petkit.checks) == 2

    shown = (await (await panel.get("/api/ble")).json())["accessories"]
    assert {a["petkit_id"]: a["firmware_check_supported"] for a in shown} == {901: True, 902: False}
    assert type(fountain).from_dict(fountain.to_dict()).firmware_listed == fountain.firmware_listed


async def test_a_session_ended_elsewhere_is_opened_again_once(world):
    panel, petkit, _, _ = world
    await panel.post("/api/petkit-account", json=ACCOUNT)
    await _check(panel)
    petkit.session = "the phone signed in"
    status, _ = await _check(panel)
    assert status == 200 and len(petkit.logins) == 2


@pytest.mark.parametrize("result", [None, {}, {"version": 111, "file": None}])
async def test_no_file_means_nothing_newer(world, result):
    panel, petkit, _, _ = world
    petkit.result = result
    await panel.post("/api/petkit-account", json=ACCOUNT)
    status, body = await _check(panel)
    assert status == 200 and body["check"]["status"] == "current"
    assert body["check"]["version"] == "1.111"


@pytest.mark.parametrize("code", [102, 122, 125])
async def test_a_refused_account_is_said_and_not_tried_twice(world, code):
    panel, petkit, fountain, _ = world
    petkit.login_error = {"code": code, "msg": "wrong"}
    await panel.post("/api/petkit-account", json=ACCOUNT)
    status, body = await _check(panel)
    assert status == 502 and "password" in body["error"]
    assert len(petkit.logins) == 1 and fountain.firmware_listed == {}


async def test_what_cannot_be_asked_is_refused_before_petkit_is(world):
    panel, petkit, fountain, _ = world
    status, body = await _check(panel)
    assert status == 502 and "no PetKit account" in body["error"]
    await panel.post("/api/petkit-account", json=ACCOUNT)
    assert (await _check(panel, 902))[0] == 400
    assert (await _check(panel, 999))[0] == 404
    fountain.version = {}
    assert (await _check(panel))[0] == 400
    assert petkit.logins == []


async def test_an_empty_password_keeps_the_stored_one_for_that_address_only(world):
    panel, _, _, path = world
    await panel.post("/api/petkit-account", json=ACCOUNT)
    same = await panel.post("/api/petkit-account", json={**ACCOUNT, "password": "", "country": "BE"})
    assert same.status == 200 and json.loads(path.read_text())["password_md5"] == MD5
    other = await panel.post("/api/petkit-account",
                             json={**ACCOUNT, "password": "", "username": "else@example.com"})
    assert other.status == 400


async def test_removing_it_erases_the_password_and_the_session(world):
    panel, _, _, path = world
    await panel.post("/api/petkit-account", json=ACCOUNT)
    await _check(panel)
    assert (await (await panel.delete("/api/petkit-account")).json())["set"] is False
    assert json.loads(path.read_text()) == {}


@pytest.mark.parametrize("gateway", [
    "http://api.eu-pet.com/latest/", "https://eu-pet.com.example.org/", "https://noteu-pet.com/",
    "", None])
def test_an_account_is_only_sent_to_petkit_over_https(gateway):
    with pytest.raises(CloudRefused):
        cloud_account._check_gateway(gateway)
    assert cloud_account._check_gateway("https://api.eu-pet.com/latest/")
