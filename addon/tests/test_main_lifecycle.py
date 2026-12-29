"""Process lifecycle wiring in `petkit_local/main/`.

`main()` itself ends in `web.run_app`, so it cannot be called from a test.
What IS testable — and what actually broke in production — is the shutdown
contract around it: every background task is registered in one place, cancel
tolerates tasks that already died, and nothing that writes to the event store
is still running when it closes.
"""
import asyncio
import json
import logging
import pathlib
import re

from aiohttp import web

from sqlalchemy.exc import SQLAlchemyError

from petkit_local.devices.base import Device
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.events.normalize import visit_day_key
from petkit_local.http.proxy import close_proxy_session, get_proxy_session
from petkit_local.http.server import create_app
from petkit_local.http.appkeys import BACKGROUND_TASKS
from petkit_local.main.lifecycle import (_seed_feed_state, _seed_last_events,
                                         _seed_visit_counts, _spawn, _stop_tasks)

CONFIG = {
    "api_url": "http://server/6/",
    "mqtt_port": 1883,
    "proxy_mode": False,
    "proxy_upstream": "",
    "proxy_block_run_cmd": True,
}

MAIN = pathlib.Path(__file__).resolve().parent.parent / "petkit_local" / "main"
MAIN_PY = MAIN / "__init__.py"
WIRING_PY = MAIN / "wiring.py"
LIFECYCLE_PY = MAIN / "lifecycle.py"


def _app() -> web.Application:
    """A bare app with the task list `_spawn` expects, as `main()` sets it up."""
    app = web.Application()
    app[BACKGROUND_TASKS] = []
    return app


async def _forever() -> None:
    await asyncio.sleep(3600)


# --- task registration -----------------------------------------------------


async def test_spawn_registers_every_task_for_shutdown():
    app = _app()
    a = _spawn(app, "one", _forever())
    b = _spawn(app, "two", _forever())

    assert app[BACKGROUND_TASKS] == [a, b]
    assert a.get_name() == "one" and b.get_name() == "two"

    await _stop_tasks(app[BACKGROUND_TASKS])


async def test_main_creates_no_task_outside_the_registration_helper():
    """The hardcoded task-name tuple drifted once; this is why it can't again.

    `_spawn` is the single place `main/lifecycle.py` may call `create_task`,
    because the shutdown path iterates what `_spawn` recorded. A second call
    site would be a task nothing cancels.
    """
    source = LIFECYCLE_PY.read_text()
    assert source.count("asyncio.create_task(") == 1
    # ...and it is the one inside _spawn.
    spawn_body = source.split("def _spawn(", 1)[1].split("\nasync def ", 1)[0]
    assert "asyncio.create_task(" in spawn_body


# --- cancel / await semantics ----------------------------------------------


async def test_stop_tasks_cancels_and_awaits_completion():
    app = _app()
    finished = []

    async def with_cleanup() -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            # A real task (MQTT bridge, stitcher) does teardown work here; if
            # shutdown only cancelled without awaiting, this would not run.
            finished.append("cleaned-up")
            raise

    _spawn(app, "with-cleanup", with_cleanup())
    await asyncio.sleep(0)  # let it reach the await

    await _stop_tasks(app[BACKGROUND_TASKS])

    assert finished == ["cleaned-up"]
    assert all(t.done() for t in app[BACKGROUND_TASKS])


async def test_stop_tasks_tolerates_an_already_finished_task():
    app = _app()

    async def quick() -> str:
        return "done"

    task = _spawn(app, "quick", quick())
    await task
    assert task.done()

    # Must not raise: cancel() on a done task is a no-op and awaiting it just
    # re-delivers the result.
    await _stop_tasks(app[BACKGROUND_TASKS])


async def test_stop_tasks_logs_a_task_that_died_rather_than_hiding_it():
    app = _app()

    async def boom() -> None:
        raise ValueError("publisher lost the broker")

    _spawn(app, "boom", boom())
    await asyncio.sleep(0)

    records = _capture()
    await _stop_tasks(app[BACKGROUND_TASKS])
    text = _release(records)

    assert "boom" in text
    assert "publisher lost the broker" in text
    assert "Traceback" in text  # log.exception, not a bare log.error


async def test_stop_tasks_tolerates_a_task_that_raises_on_cancel():
    """A task may fail *while* being cancelled — shutdown must still continue."""
    app = _app()
    reached = []

    async def bad_citizen() -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            raise RuntimeError("teardown blew up")

    async def polite() -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            reached.append("polite-cancelled")
            raise

    _spawn(app, "bad-citizen", bad_citizen())
    _spawn(app, "polite", polite())
    await asyncio.sleep(0)

    records = _capture()
    await _stop_tasks(app[BACKGROUND_TASKS])
    text = _release(records)

    # The failure is reported...
    assert "teardown blew up" in text
    # ...and the task queued behind it was still cancelled and awaited.
    assert reached == ["polite-cancelled"]


async def test_stop_tasks_does_not_swallow_a_plain_cancellation():
    """Only CancelledError from the task itself is swallowed — nothing else."""
    app = _app()
    _spawn(app, "a", _forever())
    _spawn(app, "b", _forever())
    await asyncio.sleep(0)

    records = _capture()
    await _stop_tasks(app[BACKGROUND_TASKS])
    text = _release(records)

    assert text == ""  # a normal cancellation is not an error


# --- shutdown ordering -----------------------------------------------------


async def test_media_pipeline_tasks_finish_before_the_store_would_close():
    """The invariant `event_store.close()` depends on, through the real signal.

    `dev_upload_file_info_v2` spawns pipeline tasks that outlive their request
    and write to the event store. `create_app` registers the drain on
    `on_cleanup`; `main()` appends `cleanup_background` (which closes the
    store) after it, and aiohttp fires cleanup callbacks in registration order.
    """
    from petkit_local.http.handlers import upload_file_info as ufi

    order = []

    async def media_work() -> None:
        await asyncio.sleep(0.05)
        order.append("media-task-finished")

    app = create_app(DeviceRegistry(), dict(CONFIG))

    async def closes_the_store(_app: web.Application) -> None:
        order.append("event-store-closed")

    # Registered exactly where main.py registers cleanup_background.
    app.on_cleanup.append(closes_the_store)

    runner = web.AppRunner(app)
    await runner.setup()

    # Stand in for handle_upload_file_info's own tracking (module-private set).
    task = asyncio.create_task(media_work())
    ufi._pending.add(task)
    task.add_done_callback(ufi._pending.discard)

    await runner.cleanup()

    assert order == ["media-task-finished", "event-store-closed"]
    assert ufi.pending_count() == 0


def test_cleanup_closes_the_event_store_last():
    """Source-order pin for the part of shutdown a unit test cannot reach.

    `cleanup_background` takes the whole `Services` bundle (the store, both
    registries, the sidecar), so the ordering is asserted on the source.
    Everything that can still write must appear before the `close()`.
    """
    source = LIFECYCLE_PY.read_text()
    body = source.split("async def cleanup_background(", 1)[1]
    # Drop the docstring: it names the same calls it is explaining.
    body = body.split('"""')[2]

    close = body.index("event_store.close()")
    for earlier in ("await wait_for_media_tasks()",
                    "await _stop_tasks(",
                    "await registry.stop()",
                    "await ble_registry.stop()"):
        assert body.index(earlier) < close, earlier


def test_registries_are_started_and_stopped():
    source = LIFECYCLE_PY.read_text()
    start = source.split("async def start_background(", 1)[1].split("async def cleanup_background(", 1)[0]
    assert "await registry.start()" in start
    assert "await ble_registry.start()" in start


def test_event_store_is_opened_before_anything_can_query_it():
    """The startup mirror of the shutdown-ordering pin above.

    The store is async now, so it cannot be opened in `main()` before
    `web.run_app`. It is opened at the top of `start_background`, which
    aiohttp runs to completion before the first request is served and before
    the MQTT bridge is spawned — so no reader can ever see an unmigrated DB.
    """
    source = LIFECYCLE_PY.read_text()
    start = source.split("async def start_background(", 1)[1].split("async def cleanup_background(", 1)[0]

    connect = start.index("await event_store.connect()")
    for later in ("await event_store.reclassify_media_categories(",
                  "await backfill_event_rows(event_store)",
                  '_spawn(app_instance, "mqtt-bridge"',
                  "create_panel_app("):
        assert connect < start.index(later), later

    # ...and nothing opens or migrates it back in the sync part of main(),
    # which is the composition root plus the entry point around it.
    before_hook = (source.split("async def start_background(", 1)[0]
                   + WIRING_PY.read_text() + MAIN_PY.read_text())
    assert "event_store.connect()" not in before_hook
    assert "reclassify_media_categories" not in before_hook
    assert "backfill_event_rows(" not in before_hook


def test_ssl_is_imported_once_and_the_logger_is_module_named():
    import petkit_local.main as main_module

    source = LIFECYCLE_PY.read_text()
    assert len(re.findall(r"^import ssl", source, re.M)) == 1
    assert "import ssl as _ssl" not in source
    assert 'logging.getLogger("petkit-local")' not in MAIN_PY.read_text()
    # Same name imported or run as `python3 -m petkit_local.main`.
    assert main_module.log.name == "petkit_local.main"


# --- bounded shutdown ------------------------------------------------------


async def test_a_runner_does_not_wait_out_a_connection_that_never_ends():
    """The panel's live-log WebSocket lives as long as the browser tab does.

    aiohttp's default gives such a handler 60 s to finish, and the Supervisor
    kills the container 10 s after SIGTERM, so one open tab turned every
    restart into an exit 137. aiohttp spends the timeout twice on a handler
    that is still running, hence the factor of two.
    """
    import time

    from aiohttp import ClientSession

    from petkit_local.main.lifecycle import SHUTDOWN_DRAIN

    async def live_log(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for _ in ws:
            pass
        return ws

    app = web.Application()
    app.router.add_get("/ws", live_log)
    runner = web.AppRunner(app, shutdown_timeout=SHUTDOWN_DRAIN)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    port = runner.addresses[0][1]

    async with ClientSession() as session:
        await session.ws_connect(f"http://127.0.0.1:{port}/ws")
        started = time.monotonic()
        await runner.cleanup()
        took = time.monotonic() - started

    assert took <= 2 * SHUTDOWN_DRAIN + 0.5
    # Four runners (device API, bucket, panel, app API), each at its worst,
    # and room left inside the ten seconds for the broker, the background
    # tasks and the event store.
    assert 4 * 2 * SHUTDOWN_DRAIN <= 8.0


def test_every_runner_is_built_with_the_bounded_drain():
    """A runner added later without it brings the 60 s default back."""
    source = LIFECYCLE_PY.read_text()
    runners = re.findall(r"web\.AppRunner\((.*)\)", source)
    assert len(runners) == 3
    assert all("shutdown_timeout=SHUTDOWN_DRAIN" in args for args in runners)
    # The device-facing app is drained by `run_app` itself, before
    # `cleanup_background` has run at all.
    run_app = MAIN_PY.read_text().split("web.run_app(", 1)[1]
    assert "shutdown_timeout=SHUTDOWN_DRAIN" in run_app


# --- proxy session ---------------------------------------------------------


async def test_proxy_session_is_closed_by_the_cleanup_hook():
    app = create_app(DeviceRegistry(), dict(CONFIG))
    app.on_cleanup.append(close_proxy_session)

    runner = web.AppRunner(app)
    await runner.setup()
    session = get_proxy_session(app)
    assert not session.closed

    await runner.cleanup()
    assert session.closed


async def test_proxy_cleanup_hook_is_harmless_without_a_session():
    app = create_app(DeviceRegistry(), dict(CONFIG))
    app.on_cleanup.append(close_proxy_session)

    runner = web.AppRunner(app)
    await runner.setup()
    await runner.cleanup()  # nothing ever proxied — must not raise


def test_main_registers_the_proxy_cleanup_hook():
    source = MAIN_PY.read_text()
    assert "app.on_cleanup.append(close_proxy_session)" in source
    # Must be registered before run_app freezes the app.
    assert source.index("app.on_cleanup.append(close_proxy_session)") < source.index("web.run_app(")


# --- log capture helper ----------------------------------------------------


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


def _capture() -> _Collector:
    handler = _Collector()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("petkit_local.main")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    return handler


def _release(handler: _Collector) -> str:
    logging.getLogger("petkit_local.main").removeHandler(handler)
    return "\n".join(handler.lines)


# --- seeding Times Used across a restart ------------------------------------

class _FakeStore:
    """Answers the visit count, and records who it was asked about."""

    def __init__(self, counts=None, raises=False):
        self.counts = counts or {}
        self.raises = raises
        self.asked: list[tuple[int, str]] = []

    async def device_visit_count_today(self, device_id, device_type, now=None):
        self.asked.append((device_id, device_type))
        if self.raises:
            raise SQLAlchemyError("db is gone")
        return self.counts.get(device_id, 0)


class _FakeRegistry:
    def __init__(self, devices):
        self._devices = devices

    def all(self):
        return self._devices


async def test_a_restart_restores_todays_times_used():
    """`Device.state` is not persisted, so without this a restart at 18:00
    reports a box used five times that day as unused until the next visit."""
    box = Device(petkit_id=100, device_type="t4", serial_number="SN")
    store = _FakeStore({100: 5})
    await _seed_visit_counts(_FakeRegistry([box]), store)
    assert box.state["usedTimes"] == 5
    assert box.state["usedTimesDay"] == visit_day_key()


async def test_a_box_with_its_own_counter_is_not_seeded():
    """Seeding a T5 would put our count where the device's own number belongs,
    and win until its next report."""
    box = Device(petkit_id=101, device_type="t5", serial_number="SN")
    store = _FakeStore({101: 5})
    await _seed_visit_counts(_FakeRegistry([box]), store)
    assert "usedTimes" not in box.state
    assert store.asked == []


async def test_a_store_that_cannot_answer_does_not_stop_startup():
    """The counter simply starts from the next visit — which is where it was
    before seeding existed. Failing startup over it would be worse."""
    box = Device(petkit_id=102, device_type="t4", serial_number="SN")
    await _seed_visit_counts(_FakeRegistry([box]), _FakeStore(raises=True))
    assert "usedTimes" not in box.state


# --- seeding a feeder's day across a restart ---------------------------------

class _FakeFeedStore:
    """Answers the day's feeds and the last feed, and records who it was asked about."""

    def __init__(self, feeds=None, last=None, raises=False):
        self.feeds = feeds or {}
        self.last = last or {}
        self.raises = raises
        self.asked: list[int] = []

    async def device_feeds_today(self, device_id, device_type, now=None):
        self.asked.append(device_id)
        if self.raises:
            raise SQLAlchemyError("db is gone")
        return self.feeds.get(device_id, [])

    async def device_last_feed_ts(self, device_id, device_type):
        return self.last.get(device_id)


async def test_a_restart_restores_a_feeders_day_and_its_last_feed():
    """`Device.state` is not persisted, so a restart blanked Times Dispensed,
    Total Dispensed and Last Feed until the next meal -- hours, on a feeder
    that eats three times a day."""
    feeder = Device(petkit_id=200, device_type="d4", serial_number="SN")
    store = _FakeFeedStore(
        feeds={200: [{"day": 20261024, "real_amount": 10},
                     {"day": 20261024, "real_amount": 0},
                     {"day": 20261024, "real_amount": 15}]},
        last={200: 1792816239.0})
    await _seed_feed_state(_FakeRegistry([feeder]), store)
    # The empty feed is skipped, as it is live.
    assert feeder.state["feedState"] == {"day": 20261024, "times": 2, "realAmountTotal": 25}
    assert feeder.state["lastFeed"] == "2026-10-24T04:30:39+00:00"


async def test_only_feeders_are_seeded_and_a_failing_store_does_not_stop_startup():
    box = Device(petkit_id=201, device_type="t4", serial_number="SN")
    feeder = Device(petkit_id=202, device_type="d4", serial_number="SN")
    store = _FakeFeedStore(raises=True)
    await _seed_feed_state(_FakeRegistry([box, feeder]), store)
    assert store.asked == [202]
    assert "feedState" not in feeder.state and "lastFeed" not in feeder.state


# --- seeding what only an event says across a restart ---------------------------

class _FakeEventStore:
    """The newest row for each event_type it holds."""

    def __init__(self, rows=(), raises=False):
        self.rows, self.raises = rows, raises

    async def device_last_event(self, device_id, types):
        if self.raises:
            raise SQLAlchemyError("db is gone")
        return next((r for r in self.rows if r["event_type"] in types), None)


class _FakePets:
    async def get(self, pet_id):
        return {"name": "Mruczek"} if pet_id == 1 else None


def _stored(event_type, kind, ts, content, pet_id=None):
    return {"event_type": event_type, "event_kind": kind, "ts": ts,
            "content_json": json.dumps(content), "pet_id": pet_id}


async def _seeded(device_type, *rows, raises=False):
    box = Device(petkit_id=1, device_type=device_type, serial_number="SN")
    await _seed_last_events(_FakeRegistry([box]), _FakeEventStore(rows, raises), _FakePets())
    return box.state


async def test_a_restart_restores_what_only_events_say_about_a_litter_box():
    state = await _seeded("t4",
                          _stored("pet_out", "toilet_visit", 1_700_000_000.0,
                                  {"pet_weight": 3900}, pet_id=1),
                          _stored("clean_over", "cleaning", 1_700_000_100.0, {"result": 0}))
    assert (state["lastVisit"], state["lastPet"], state["petWeight"], state["lastClean"]) == \
        ("2023-11-14T22:13:20+00:00", "Mruczek", 3900, "2023-11-14T22:15:00+00:00")
    # A count is not a "last time": `_seed_visit_counts` owns it.
    assert "usedTimes" not in state


async def test_the_http_codes_are_read_per_category():
    """`5` ends a cleaning on a litter box and starts a meal on a feeder."""
    five = _stored("5", "cleaning", 1_700_000_000.0, {"result": 0})
    assert "lastClean" in await _seeded("t5", five)
    assert not await _seeded("d4sh", five)


async def test_a_deodorizing_is_not_a_cleaning():
    assert not await _seeded("t4", _stored("spray_over", "cleaning", 1.7e9, {"result": 0}))


async def test_a_fountains_deep_clean_comes_back_with_its_result():
    state = await _seeded("w7h", _stored("disinfect_over", "cleaning", 1.7e9, {"result": 2}))
    assert state["lastDeepClean"] and state["lastDeepCleanResult"] == 2


async def test_a_visit_nobody_could_name_has_no_pet():
    state = await _seeded("t4", _stored("pet_out", "toilet_visit", 1.7e9, {}))
    assert state["lastPet"] is None and "petWeight" not in state


async def test_a_box_never_used_says_nothing_and_a_dead_store_is_not_fatal():
    assert not await _seeded("t4")
    assert not await _seeded("t4", raises=True)
