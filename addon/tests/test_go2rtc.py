"""The camera sidecar: config generation, the probe, and the child process."""
import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.devices.base import Device
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.media import go2rtc as g


@pytest.fixture(autouse=True)
def _binary_present(monkeypatch):
    """`have_go2rtc` memoises, so pin it rather than letting one test's answer
    leak into the next."""
    monkeypatch.setattr(g, "_have_go2rtc_cache", True)
    yield
    g._have_go2rtc_cache = None


def _registry(*devices):
    reg = DeviceRegistry()
    for d in devices:
        reg._devices[d.petkit_id] = d
    return reg


def _cam(petkit_id=1, ip="192.0.2.10", available=True, device_type="t5"):
    d = Device(device_type=device_type, petkit_id=petkit_id, serial_number=f"SN{petkit_id}")
    if ip:
        d.state["ip"] = ip
    if available:
        d.state[g.STREAM_AVAILABLE] = True
    return d


def _sidecar(reg, tmp_path):
    return g.Go2rtc(reg, data_dir=str(tmp_path))


# --- config generation ------------------------------------------------------

def test_no_streams_when_nothing_is_confirmed(tmp_path):
    assert _sidecar(_registry(), tmp_path).desired_streams() == {}
    assert _sidecar(_registry(_cam(available=False)), tmp_path).desired_streams() == {}
    assert _sidecar(_registry(_cam(ip="")), tmp_path).desired_streams() == {}


def test_a_stream_per_confirmed_camera(tmp_path):
    s = _sidecar(_registry(_cam(1), _cam(2, ip="192.0.2.11")), tmp_path)
    assert s.desired_streams() == {
        "1": "http://192.0.2.10/main.flv?audio=1",
        "2": "http://192.0.2.11/main.flv?audio=1",
    }


def test_a_d4h_is_republished_from_main_ts_never_main_flv(tmp_path):
    """A D4H's `main.flv` overflows tserver's static FLV buffer and kills it
    until a power cycle (upstream issue #38); its `main.ts` is stable."""
    s = _sidecar(_registry(_cam(1, device_type="d4h")), tmp_path)
    assert s.desired_streams() == {"1": "http://192.0.2.10/main.ts?audio=1"}


def test_the_stream_name_is_the_petkit_id():
    """The RTSP path ends up in the user's camera config, so it has to be the
    one identifier that is stable and not the owner's to rename."""
    assert g.stream_name(_cam(30020324)) == "30020324"


def test_the_rendered_config_binds_where_we_intend():
    out = g.render_config({"1": "http://d/main.flv?audio=1"}, "/data/go2rtc.log")
    assert f"listen: ':{g.RTSP_PORT}'" in out
    # The API is loopback-only, and with no reachable candidate WebRTC stays
    # off: behind a bridge NAT it would advertise 172.x addresses nothing on
    # the LAN can reach, so listening would be surface for nothing.
    assert "127.0.0.1:1984" in out
    assert "webrtc:\n  listen: ''" in out
    # Two producers per stream: the device FLV (H.264+AAC, what RTSP and MSE
    # consume) and an on-demand Opus transcode of it, because WebRTC cannot
    # carry AAC and would otherwise play silent video.
    assert "  1:\n    - \"http://d/main.flv?audio=1\"\n    - ffmpeg:1#audio=opus" in out


def test_a_lan_candidate_turns_webrtc_on_and_is_advertised_verbatim():
    """With a LAN-reachable address, go2rtc listens for WebRTC and advertises
    exactly that candidate — the browser then connects to it directly."""
    out = g.render_config({"1": "http://d/main.flv?audio=1"}, "/data/go2rtc.log",
                          webrtc_candidate="192.0.2.240")
    assert f"webrtc:\n  listen: ':{g.WEBRTC_PORT}'" in out
    assert f'    - "192.0.2.240:{g.WEBRTC_PORT}"' in out
    # And a STUN server, so a public (srflx) candidate is offered for the
    # off-LAN case — the browser side relays via TURN (media/turn.py).
    assert "stun:stun.cloudflare.com:3478" in out


def test_a_candidate_with_an_explicit_port_is_not_rewritten():
    out = g.render_config({}, "/data/go2rtc.log", webrtc_candidate="192.0.2.240:9000")
    assert '    - "192.0.2.240:9000"' in out


def test_lan_ip_never_answers_with_an_unreachable_source():
    """A loopback (or bridge-NAT) source address is worse than none: it would
    turn WebRTC on and advertise a candidate no LAN browser can reach."""
    assert g.lan_ip("") == ""
    assert g.lan_ip("127.0.0.1") == ""


def test_an_empty_stream_set_still_renders_valid_yaml():
    assert "streams:\n  {}" in g.render_config({}, "/data/go2rtc.log")


def test_wanted_needs_both_the_binary_and_a_camera(tmp_path, monkeypatch):
    assert _sidecar(_registry(_cam()), tmp_path).wanted() is True
    assert _sidecar(_registry(), tmp_path).wanted() is False
    monkeypatch.setattr(g, "_have_go2rtc_cache", False)
    assert _sidecar(_registry(_cam()), tmp_path).wanted() is False


# --- the probe --------------------------------------------------------------

async def _serving(body, status=200):
    async def handler(request):
        return web.Response(body=body, status=status)

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handler)
    client = TestClient(TestServer(app))
    await client.start_server()
    return client, f"127.0.0.1:{client.server.port}"


async def test_the_probe_accepts_an_flv_stream():
    client, addr = await _serving(g.FLV_SIGNATURE + b"\x00" * 64)
    try:
        assert await g.probe_stream(addr) is True
    finally:
        await client.close()


async def test_the_probe_reads_the_sub_stream():
    """The probe runs on a timer, so it must never be the request that kills
    a D4H's tserver: it reads `sub.flv`, which every model serves."""
    paths = []

    async def handler(request):
        paths.append(request.path_qs)
        return web.Response(body=g.FLV_SIGNATURE)

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handler)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        assert await g.probe_stream(f"127.0.0.1:{client.server.port}") is True
        assert paths == ["/sub.flv?audio=1"]
    finally:
        await client.close()


async def test_an_open_port_is_not_a_stream():
    """The reason the probe reads bytes at all: something else could be
    listening on 80, and a 200 proves nothing about what it serves."""
    client, addr = await _serving(b"<html>hello</html>")
    try:
        assert await g.probe_stream(addr) is False
    finally:
        await client.close()


async def test_a_non_200_is_not_a_stream():
    client, addr = await _serving(g.FLV_SIGNATURE, status=404)
    try:
        assert await g.probe_stream(addr) is False
    finally:
        await client.close()


async def test_a_refused_connection_is_an_answer_not_an_exception():
    """Port 1 is reserved and never listening. Every probe failure has to be
    'no stream' — this runs on a timer and must not take the supervisor down."""
    assert await g.probe_stream("127.0.0.1:1") is False


async def test_no_ip_is_no_stream():
    assert await g.probe_stream("") is False


async def test_the_probe_answer_is_cached(tmp_path, monkeypatch):
    """Probing costs one of the device's connections and tserver only reliably
    has one, so the same question must not be asked every pass."""
    calls = []

    async def counting(ip, *a, **kw):
        calls.append(ip)
        return True

    monkeypatch.setattr(g, "probe_stream", counting)
    s = _sidecar(_registry(_cam(available=False)), tmp_path)
    await s.refresh_probes()
    await s.refresh_probes()
    assert len(calls) == 1


class _Alive:
    returncode = None


async def test_probing_is_skipped_for_a_stream_someone_is_watching(tmp_path, monkeypatch):
    """go2rtc holds that device's only connection while a viewer is attached, so
    probing would take the slot and come back saying there is no stream."""
    calls = []

    async def counting(ip, *a, **kw):
        calls.append(ip)
        return True

    async def watched(self):
        return {"1"}

    monkeypatch.setattr(g, "probe_stream", counting)
    monkeypatch.setattr(g.Go2rtc, "_watched_streams", watched)
    s = _sidecar(_registry(_cam()), tmp_path)
    s._proc = _Alive()

    await s.refresh_probes()
    assert calls == []


async def test_probing_continues_while_go2rtc_runs_with_nobody_watching(tmp_path, monkeypatch):
    """The gap this closes: go2rtc stays up for as long as any camera is
    configured, but only dials the device while someone watches. Treating
    'process alive' as 'connection held' would suspend probing forever, and a
    device that quietly stopped serving would keep its URL advertised."""
    calls = []

    async def counting(ip, *a, **kw):
        calls.append(ip)
        return False

    async def nobody(self):
        return set()

    monkeypatch.setattr(g, "probe_stream", counting)
    monkeypatch.setattr(g.Go2rtc, "_watched_streams", nobody)
    d = _cam()
    s = _sidecar(_registry(d), tmp_path)
    s._proc = _Alive()

    await s.refresh_probes()
    assert calls == ["192.0.2.10"]
    assert g.STREAM_AVAILABLE not in d.state


async def test_an_unreachable_go2rtc_api_suspends_probing_rather_than_guessing(tmp_path, monkeypatch):
    """Skipping a probe only delays a verdict; stealing a live viewer's
    connection breaks it. So 'cannot tell' errs towards not probing."""
    s = _sidecar(_registry(_cam()), tmp_path)
    s._proc = _Alive()
    assert await s._watched_streams() == {"1"}


async def test_a_failed_probe_clears_a_previous_yes(tmp_path, monkeypatch):
    async def gone(ip, *a, **kw):
        return False

    monkeypatch.setattr(g, "probe_stream", gone)
    d = _cam()
    s = _sidecar(_registry(d), tmp_path)
    await s.refresh_probes()
    assert g.STREAM_AVAILABLE not in d.state


# --- the child process ------------------------------------------------------

async def test_stop_is_idempotent_and_safe_before_any_start(tmp_path):
    s = _sidecar(_registry(), tmp_path)
    await s.stop()
    await s.stop()
    assert s.running is False


async def test_a_missing_binary_degrades_instead_of_raising(tmp_path, monkeypatch):
    """Same contract as ffmpeg: the add-on keeps running without it."""
    s = _sidecar(_registry(_cam()), tmp_path)
    monkeypatch.setattr(g.asyncio, "create_subprocess_exec",
                        lambda *a, **kw: (_ for _ in ()).throw(OSError("nope")))
    await s.reconcile()
    assert s.running is False


async def test_the_child_is_killed_when_the_supervisor_is_cancelled(tmp_path, monkeypatch):
    """An orphaned go2rtc would hold both the RTSP port and the device's one
    connection past our exit."""
    started = asyncio.Event()
    spawned = []
    # Bind the real one first: the patch below replaces the module attribute,
    # so a fake that reached for it by name would call itself.
    real_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args, **kwargs):
        proc = await real_exec("sleep", "300", stdout=asyncio.subprocess.DEVNULL,
                               stderr=asyncio.subprocess.DEVNULL)
        # Capture here and signal AFTER: `_start` only assigns `self._proc` once
        # this returns, so signalling first would race the assignment.
        spawned.append(proc)
        started.set()
        return proc

    async def _confirmed(ip, *a, **kw):
        return True

    monkeypatch.setattr(g, "probe_stream", _confirmed)
    monkeypatch.setattr(g.asyncio, "create_subprocess_exec", fake_exec)
    s = _sidecar(_registry(_cam()), tmp_path)
    task = asyncio.create_task(s.supervise())
    await asyncio.wait_for(started.wait(), 5)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert spawned and spawned[0].returncode is not None, "go2rtc was left running"


async def test_the_config_is_only_rewritten_when_the_stream_set_changes(tmp_path, monkeypatch):
    """A restart drops every viewer, so it must not happen on a timer."""
    execs = []
    real_exec = asyncio.create_subprocess_exec

    async def fake_exec(*args, **kwargs):
        execs.append(args)
        return await real_exec("sleep", "300", stdout=asyncio.subprocess.DEVNULL,
                               stderr=asyncio.subprocess.DEVNULL)

    monkeypatch.setattr(g.asyncio, "create_subprocess_exec", fake_exec)
    s = _sidecar(_registry(_cam()), tmp_path)
    try:
        await s.reconcile()
        await s.reconcile()
        await s.reconcile()
        assert len(execs) == 1
    finally:
        await s.stop()


# --- WebRTC behind the Supervisor's bridge NAT, and the talk backchannel ----

def _sink_cam(pid, ip, talk):
    from petkit_local.devices.base import Device
    d = Device(device_type="d4sh", petkit_id=pid, serial_number=f"SN{pid}")
    d.state["ip"] = ip
    d.state[g.STREAM_AVAILABLE] = True
    if talk:
        d.config["active_patchers"] = ["camera", "talk"]
    return d


async def test_reconcile_uses_the_host_candidate_and_adds_a_backchannel_per_sink(tmp_path, monkeypatch):
    """Bridge NAT: `lan_ip` finds nothing reachable, so the host and its
    published port are advertised. A camera whose device has the talk sink
    gets a third producer carrying the viewer's microphone; one without
    does not (the exec would connect to nothing)."""
    import yaml
    from petkit_local.devices.registry import DeviceRegistry
    from petkit_local.patchers.common import TALK_TCP_PORT

    monkeypatch.setattr(g, "have_go2rtc", lambda: True)
    monkeypatch.setattr(g, "lan_ip", lambda toward: "")
    reg = DeviceRegistry()
    reg._devices[1] = _sink_cam(1, "192.0.2.7", talk=True)
    reg._devices[2] = _sink_cam(2, "192.0.2.8", talk=False)
    s = g.Go2rtc(reg, data_dir=str(tmp_path), host_candidate="192.168.1.5:8555")

    async def no_start():
        pass

    monkeypatch.setattr(s, "_start", no_start)
    await s.reconcile()
    doc = yaml.safe_load(s._rendered)
    streams = {str(k): v for k, v in doc["streams"].items()}
    assert doc["webrtc"]["listen"] == f":{g.WEBRTC_PORT}"
    assert doc["webrtc"]["candidates"][0] == "192.168.1.5:8555"
    assert doc["api"]["listen"] == g.API_ADDR, "no password, no public API"
    assert len(streams["1"]) == 3 and len(streams["2"]) == 2
    talk = streams["1"][2]
    assert talk.startswith("exec:ffmpeg ") and talk.endswith(f"#backchannel=1#format=pcm#audio={g.BACKCHANNEL_AUDIO}")
    assert f"tcp://192.0.2.7:{TALK_TCP_PORT}" in talk
    assert "-f alaw -ar 8000 -ac 1 -i pipe:0" in talk, "go2rtc hands the sink raw A-law"


async def _rendered(s, monkeypatch):
    async def no_start():
        pass

    monkeypatch.setattr(s, "_start", no_start)
    await s.reconcile()
    import yaml
    return yaml.safe_load(s._rendered)


async def test_webrtc_never_turns_itself_on(tmp_path, monkeypatch):
    """A container that happens to sit on the LAN (host network, macvlan) has
    an address a browser could reach, and that is not a request to open a
    second listener on it: with no candidate configured the route is not even
    looked at."""
    monkeypatch.setattr(g, "have_go2rtc", lambda: True)
    asked = []
    monkeypatch.setattr(g, "lan_ip", lambda toward: asked.append(toward) or "192.168.1.9")
    s = g.Go2rtc(_registry(_sink_cam(1, "192.0.2.7", talk=False)), data_dir=str(tmp_path))
    doc = await _rendered(s, monkeypatch)
    assert doc["webrtc"] == {"listen": ""}
    assert asked == []


async def test_the_auto_candidate_is_the_containers_own_lan_address(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "have_go2rtc", lambda: True)
    monkeypatch.setattr(g, "lan_ip", lambda toward: "192.168.1.9" if toward == "192.0.2.7" else "")
    s = g.Go2rtc(_registry(_sink_cam(1, "192.0.2.7", talk=False)), data_dir=str(tmp_path),
                 host_candidate=g.AUTO_CANDIDATE)
    doc = await _rendered(s, monkeypatch)
    assert doc["webrtc"]["candidates"] == [f"192.168.1.9:{g.WEBRTC_PORT}"]


async def test_auto_with_no_lan_address_leaves_webrtc_off(tmp_path, monkeypatch):
    """Behind a bridge NAT `lan_ip` answers nothing, and the word `auto` must
    not be advertised as if it were an address."""
    monkeypatch.setattr(g, "have_go2rtc", lambda: True)
    monkeypatch.setattr(g, "lan_ip", lambda toward: "")
    s = g.Go2rtc(_registry(_sink_cam(1, "192.0.2.7", talk=False)), data_dir=str(tmp_path),
                 host_candidate=g.AUTO_CANDIDATE)
    doc = await _rendered(s, monkeypatch)
    assert doc["webrtc"] == {"listen": ""}


@pytest.mark.parametrize("ip", [
    "192.0.2.7 -f mp4 /data/x",        # a space is a new ffmpeg argument
    "192.0.2.7:8000 -y /data/devices.json",
    "192.0.2.7\n  evil:\n    - exec:id",
    "evil.example",
    "192.0.2.07",
    "::1",
])
def test_a_reported_address_that_is_not_one_gets_no_backchannel(tmp_path, ip):
    """`state["ip"]` is merged in from the device as sent, and the backchannel
    writes it into a command line."""
    cam = _sink_cam(1, "192.0.2.7", talk=True)
    cam.state["ip"] = ip.encode().decode("unicode_escape")
    s = g.Go2rtc(_registry(cam), data_dir=str(tmp_path))
    assert s.desired_backchannels() == {}


@pytest.mark.parametrize("ip", [
    "192.0.2.7/x\n    - exec:id #",
    "192.0.2.7:80/x\n    - exec:id #",
    "192.0.2.7:8000",
    "evil.example",
    "",
])
async def test_a_reported_address_that_is_not_one_gets_no_stream(tmp_path, monkeypatch, ip):
    """It is written into go2rtc's configuration, where a line of its own can
    be an `exec:` source, i.e. a command run in this container."""
    async def never(*_args, **_kw):
        raise AssertionError("nothing may be asked of an address that is not one")

    monkeypatch.setattr(g, "probe_stream", never)
    cam = _cam(1)
    cam.state["ip"] = ip
    s = _sidecar(_registry(cam), tmp_path)
    assert s.desired_streams() == {}
    await s.refresh_probes()
    assert g.STREAM_AVAILABLE not in cam.state


def test_a_source_cannot_add_a_line_to_the_configuration():
    """The second lock: whatever a source holds, it is written as one string."""
    import yaml
    source = "http://192.0.2.7/x\n    - exec:id #"
    streams = yaml.safe_load(g.render_config({"1": source}, "/data/go2rtc.log"))["streams"]
    assert streams[1] == [source, "ffmpeg:1#audio=opus"]


async def test_an_event_cannot_put_a_command_in_the_configuration(tmp_path, monkeypatch):
    """The whole path: an event carries its state raw, over HTTP and over MQTT
    alike, and the address in it is anybody's."""
    from petkit_local.events.ingest import apply_state_snapshot

    async def serves(*_args, **_kw):
        return True

    monkeypatch.setattr(g, "probe_stream", serves)
    cam = _cam(1, available=False)
    apply_state_snapshot(cam, {"ip": "192.0.2.7/x\n    - exec:id #", "power": 1})
    assert cam.state["ip"] == "192.0.2.10", "the last good address stays"
    s = _sidecar(_registry(cam), tmp_path)
    await s.refresh_probes()
    doc = await _rendered(s, monkeypatch)
    assert doc["streams"][1][0] == "http://192.0.2.10/main.flv?audio=1"
    assert "exec" not in s._rendered


def test_a_real_address_keeps_its_backchannel(tmp_path):
    s = g.Go2rtc(_registry(_sink_cam(1, "192.0.2.7", talk=True)), data_dir=str(tmp_path))
    assert s.desired_backchannels() == {"1": "192.0.2.7"}


def test_the_api_is_published_only_with_a_password():
    import yaml
    out = g.render_config({"1": "http://d/main.flv?audio=1"}, "/data/go2rtc.log",
                          api_password="s3cret", api_public=True)
    assert yaml.safe_load(out)["api"] == {"listen": f":{g.API_PORT}",
                                          "username": g.API_USERNAME, "password": "s3cret",
                                          "allow_paths": list(g.API_PUBLIC_PATHS)}
    out = g.render_config({}, "/data/go2rtc.log", api_password="", api_public=True)
    assert yaml.safe_load(out)["api"] == {"listen": g.API_ADDR}


# --- extra WebRTC candidates (`go2rtc_webrtc_candidates`) -------------------

def test_extra_candidates_follow_the_lan_candidate_in_order():
    """The LAN candidate stays first: the browser prefers the first one that
    works, and on the LAN that is the direct address."""
    import yaml
    out = g.render_config({"1": "http://d/main.flv?audio=1"}, "/data/go2rtc.log",
                          webrtc_candidate="192.168.1.5:8565",
                          extra_candidates=["stun:8565", "home.example.org:8565"])
    doc = yaml.safe_load(out)
    assert doc["webrtc"]["listen"] == f":{g.WEBRTC_PORT}"
    assert doc["webrtc"]["candidates"] == ["192.168.1.5:8565", "stun:8565",
                                           "home.example.org:8565"]


def test_extra_candidates_alone_turn_webrtc_on():
    import yaml
    out = g.render_config({}, "/data/go2rtc.log", extra_candidates=["stun:8565"])
    assert yaml.safe_load(out)["webrtc"]["candidates"] == ["stun:8565"]


def test_no_candidates_leaves_webrtc_off_as_before():
    out = g.render_config({}, "/data/go2rtc.log", extra_candidates=[])
    assert "webrtc:\n  listen: ''" in out


def test_a_duplicate_or_blank_extra_candidate_is_not_announced_twice():
    import yaml
    out = g.render_config({}, "/data/go2rtc.log", webrtc_candidate="192.168.1.5:8565",
                          extra_candidates=["192.168.1.5:8565", "", "stun:8565"])
    assert yaml.safe_load(out)["webrtc"]["candidates"] == ["192.168.1.5:8565", "stun:8565"]


async def test_reconcile_passes_the_extra_candidates_through(tmp_path, monkeypatch):
    import yaml
    monkeypatch.setattr(g, "lan_ip", lambda toward: "")
    s = g.Go2rtc(_registry(_cam()), data_dir=str(tmp_path), host_candidate="192.168.1.5:8565",
                 extra_candidates=["stun:8565"])

    async def no_start():
        pass

    monkeypatch.setattr(s, "_start", no_start)
    await s.reconcile()
    assert yaml.safe_load(s._rendered)["webrtc"]["candidates"] == ["192.168.1.5:8565", "stun:8565"]


def test_a_published_api_cannot_rewrite_or_restart_go2rtc():
    """`/api/config` plus `/api/restart` is how a caller with the password
    would hand go2rtc an `exec:` source: write the config, have it re-read.
    Neither is registered on a published API, and nor is anything else that is
    not needed to list or play a stream."""
    for path in ("/api/config", "/api/restart", "/api/exit", "/api/log"):
        assert path not in g.API_PUBLIC_PATHS
    # What this module itself polls, and what a viewer plays through.
    for path in ("/api/streams", "/api/ws", "/api/webrtc"):
        assert path in g.API_PUBLIC_PATHS
    # HLS: the entry point that opens a session, and every file fetched under
    # it. allow_paths applies on loopback too, so the app API's HLS proxy dies
    # with a 404 if any of these is missing.
    for path in ("/api/stream.m3u8", "/api/hls/playlist.m3u8", "/api/hls/init.mp4",
                 "/api/hls/segment.m4s"):
        assert path in g.API_PUBLIC_PATHS


def test_an_extra_candidate_cannot_break_out_of_its_yaml_line():
    import yaml
    out = g.render_config({}, "/data/go2rtc.log",
                          extra_candidates=["stun:8565\nstreams:\n  x: exec:id"])
    doc = yaml.safe_load(out)
    assert doc["webrtc"]["candidates"] == ["stun:8565\nstreams:\n  x: exec:id"]
    assert doc["streams"] == {}
