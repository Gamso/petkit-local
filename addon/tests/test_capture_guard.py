"""A traffic capture ends by itself, at a time or a size, and loses nothing.

Left on, it grew until the disk was full, and it records secrets. What must hold
is that it stops, that the stop survives a restart, and that no file is touched.
"""
import json
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.config import OVERRIDES_FILENAME, Config
from petkit_local.devices.ble import BLERegistry
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.utils.capture import CAPTURE_LIMITS, capture_limit
from petkit_local.web import capture_guard
from petkit_local.web.appkeys import CAPTURE_GUARD
from petkit_local.web.capture_guard import STATE_FILENAME, CaptureGuard
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app

HOUR = 3600
START = 1_800_000_000.0


@pytest.fixture
def clock(monkeypatch):
    """The guard's clock, moved by hand."""
    now = {"t": START}
    monkeypatch.setattr(capture_guard.time, "time", lambda: now["t"])
    return now


def _guard(tmp_path: Path, **live) -> tuple[CaptureGuard, dict]:
    live = {"capture": True, "capture_max_hours": 24, "capture_max_mb": 500, **live}
    return CaptureGuard(live, str(tmp_path / "capture"), tmp_path / STATE_FILENAME,
                        tmp_path / OVERRIDES_FILENAME), live


def _capture_file(tmp_path: Path, megabytes: float) -> Path:
    """A capture file of that size, sparse so that it costs nothing."""
    path = tmp_path / "capture" / "requests.jsonl"
    path.parent.mkdir(exist_ok=True)
    with path.open("wb") as f:
        f.truncate(int(megabytes * 1024 * 1024))
    return path


async def test_it_stops_when_its_time_is_up(tmp_path, clock):
    guard, live = _guard(tmp_path)
    guard.begin()
    clock["t"] += 24 * HOUR - 1
    await guard.enforce()
    assert live["capture"] is True
    assert guard.view() == {"ends_at": START + 24 * HOUR, "stopped": None}

    clock["t"] += 1
    await guard.enforce()
    assert live["capture"] is False
    assert guard.view()["stopped"] == {"reason": "time", "limit": 24, "at": clock["t"]}


async def test_it_stops_at_its_size_and_keeps_the_files(tmp_path, clock):
    guard, live = _guard(tmp_path, capture_max_mb=100)
    guard.begin()
    _capture_file(tmp_path, 99.9)
    await guard.enforce()
    assert live["capture"] is True

    path = _capture_file(tmp_path, 100)
    await guard.enforce()
    assert live["capture"] is False
    assert guard.view()["stopped"]["reason"] == "size"
    assert path.stat().st_size == 100 * 1024 * 1024


async def test_no_limit_means_none(tmp_path, clock):
    guard, live = _guard(tmp_path, capture_max_hours=0, capture_max_mb=0)
    guard.begin()
    _capture_file(tmp_path, 6000)
    clock["t"] += 1000 * HOUR
    await guard.enforce()
    assert live["capture"] is True
    assert guard.view()["ends_at"] is None


async def test_a_restart_neither_resets_the_clock_nor_undoes_the_stop(tmp_path, clock):
    guard, _live = _guard(tmp_path)
    guard.begin()
    clock["t"] += 23 * HOUR

    guard, live = _guard(tmp_path)
    await guard.enforce()
    assert live["capture"] is True
    clock["t"] += HOUR
    await guard.enforce()
    assert live["capture"] is False

    # What the next start reads, and what the panel then says.
    config = Config(data_dir=str(tmp_path), capture=True)
    config.apply_panel_overrides()
    assert config.capture is False
    guard, _live = _guard(tmp_path, capture=False)
    assert guard.view()["stopped"]["reason"] == "time"


@pytest.mark.parametrize("state", [None, "not json", "[]", '{"since": "soon", "stopped": 3}',
                                   json.dumps({"since": START + 999 * HOUR})])
async def test_a_capture_with_no_usable_start_is_timed_from_now(tmp_path, clock, state):
    """An install already recording when it gets the limits, a damaged file, a
    start written while the clock was wrong: never stopped at once, never forever."""
    if state is not None:
        (tmp_path / STATE_FILENAME).write_text(state)
    guard, live = _guard(tmp_path)
    await guard.enforce()
    assert live["capture"] is True
    assert guard.view()["ends_at"] == START + 24 * HOUR


@pytest.mark.parametrize("value", [None, False, True, 7, -1, "never", [24]])
def test_only_a_choice_on_offer_is_a_limit(value):
    """`False` above all: it would read as 0, which is no limit at all."""
    assert capture_limit("capture_max_hours", value) is None


def test_the_defaults_are_on_offer():
    for limit in CAPTURE_LIMITS.values():
        assert limit.default in limit.choices and limit.default > 0


async def _panel(tmp_path: Path, **live):
    guard, live = _guard(tmp_path, **live)
    app = create_panel_app(DeviceRegistry(), BLERegistry(), EventHub(),
                           {"capture_dir": str(tmp_path / "capture"),
                            "settings_path": str(tmp_path / OVERRIDES_FILENAME)},
                           live_config=live)
    app[CAPTURE_GUARD] = guard
    client = TestClient(TestServer(app))
    await client.start_server()
    return client, live


async def test_the_panel_shows_and_changes_the_limits(tmp_path):
    client, live = await _panel(tmp_path, capture=False)
    try:
        assert (await client.post("/api/settings", json={"capture": True})).status == 200
        before = time.time()
        shown = await (await client.get("/api/capture")).json()
        assert (shown["max_hours"], shown["max_mb"], shown["stopped"]) == (24, 500, None)
        assert shown["ends_at"] == pytest.approx(before + 24 * HOUR, abs=30)
        assert 0 in shown["choices"]["max_mb"]

        r = await client.post("/api/settings", json={"capture_max_hours": 48})
        assert r.status == 200
        later = await (await client.get("/api/capture")).json()
        assert later["ends_at"] == shown["ends_at"] + 24 * HOUR, "the clock started again"

        for bad in (13, False, "never"):
            r = await client.post("/api/settings", json={"capture_max_hours": bad})
            assert r.status == 400
        assert live["capture_max_hours"] == 48
    finally:
        await client.close()


async def test_lowering_the_limit_below_what_is_there_stops_at_once(tmp_path):
    client, live = await _panel(tmp_path)
    _capture_file(tmp_path, 200)
    try:
        r = await (await client.post("/api/settings", json={"capture_max_mb": 100})).json()
        assert r["settings"]["capture"] is False and live["capture"] is False
        saved = json.loads((tmp_path / OVERRIDES_FILENAME).read_text())
        assert saved == {"capture": False, "capture_max_mb": 100}
        assert (await (await client.get("/api/capture")).json())["stopped"]["limit"] == 100
    finally:
        await client.close()


async def test_a_full_capture_cannot_be_turned_on_again(tmp_path):
    """It would stop seconds later. Room, or a larger limit, is what it takes."""
    client, live = await _panel(tmp_path, capture=False)
    path = _capture_file(tmp_path, 600)
    try:
        r = await client.post("/api/settings", json={"capture": True})
        assert r.status == 409
        assert "600 MB" in (await r.json())["error"]
        assert live["capture"] is False
        assert (await client.post("/api/settings",
                                  json={"capture": True, "capture_max_mb": 1024})).status == 200
        assert live["capture"] is True

        await client.post("/api/settings", json={"capture": False, "capture_max_mb": 500})
        assert (await (await client.get("/api/capture")).json())["stopped"] is None
        path.unlink()
        assert (await client.post("/api/settings", json={"capture": True})).status == 200
    finally:
        await client.close()
