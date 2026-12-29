"""Maintenance: what an entry of the live feed is shown as, and which share a line.

Runs the real module under node; the entries have the shapes `web/hub.py` gives.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

from petkit_local.web.api.patchers import ALL_PATCHERS
from tests.test_panel_script_loads import DOM_STUB

JS_DIR = Path(__file__).resolve().parent.parent / "petkit_local" / "web" / "static" / "js"
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _run(tmp_path, body: str) -> None:
    script = tmp_path / "t.mjs"
    script.write_text(DOM_STUB + f"""
const view = await import({(JS_DIR / 'traffic_view.js').as_uri()!r});
const check = (ok, what) => {{ if (!ok) throw new Error(what); }};
const type = e => view.describe(e).type;
""" + body + "\nconsole.log('OK');\n", encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert "OK" in r.stdout, r.stderr.strip()[-2000:]


@NODE
def test_what_went_wrong_is_a_problem_and_nothing_else_is(tmp_path):
    _run(tmp_path, """
const http = (path, status, more) => ({kind: 'http', summary: `POST ${path} -> ${status}`,
  detail: {method: 'POST', path, status, ...more}});
for (const e of [
  {kind: 'connect', summary: 'offline (no contact for >300s)'},
  {kind: 'connect', summary: 'MQTT connect: d_t4_X (no-match)'},
  {kind: 'blocked', summary: 'run_cmd on /6/t5/heartbeat'},
  {kind: 'patcher', summary: '[camera] FAILED: no answer'},
  {kind: 'cmd', summary: 'expired, not sent: reboot (asked 900s ago)'},
  http('/6/t4/dev_state_report', 500),
  http('/6/t4/dev_signup', 200, {proxy: {error: {code: 704, msg: 'sign'}}}),
]) check(type(e) === 'problem', JSON.stringify(e));
for (const e of [
  {kind: 'connect', summary: 'MQTT connect: d_t4_X (ok)'},
  {kind: 'connect', summary: 'MQTT session ended'},
  {kind: 'redact', summary: 'mqtt on /6/t5/dev_iot_device_info'},
  http('/6/t4/dev_state_report', 200),
]) check(type(e) === 'other', JSON.stringify(e));
check(type(http('/6/poll/t4/heartbeat', 200)) === 'heartbeat', 'heartbeat');
""")


@NODE
def test_a_command_is_followed_both_ways(tmp_path):
    _run(tmp_path, """
const mqtt = (topic, more) => ({kind: 'mqtt', summary: 'x', detail: {topic, ...more}});
const sent = view.describe(mqtt('/sys/PK/DN/thing/service/start_action', {origin: 'the real cloud'}));
check(sent.type === 'command' && sent.text === 'was sent start_action by the real cloud', sent.text);
const reply = view.describe(mqtt('/sys/PK/DN/thing/service/start_action_reply'));
check(reply.type === 'command' && reply.text === 'confirmed start_action', reply.text);
check(view.describe(mqtt('/sys/PK/DN/thing/service/property/set')).text === 'was sent set', 'set');
check(view.describe({kind: 'cmd', summary: '-> mqtt: app: reboot'}).text === 'by mqtt: app: reboot', 'cmd');
check(type(mqtt('/sys/PK/DN/thing/event/property/post')) === 'other', 'state');
""")


@NODE
def test_only_neighbours_of_one_kind_and_one_device_share_a_line(tmp_path):
    _run(tmp_path, """
const media = (ts, summary, device_id = 7) => ({kind: 'media', ts, device_id, summary});
const group = {entries: [media(10, 'raw upload: a.ts (9 bytes)')], seen: view.describe(media(10, ''))};
check(view.belongs(group, media(12, 'fullVideo ready: b.mp4')), 'same recording');
check(!view.belongs(group, media(12, 'x', 8)), 'another device');
check(!view.belongs(group, media(1000, 'x')), 'another moment');
const command = {kind: 'cmd', ts: 10, device_id: 7, summary: '-> mqtt: reboot'};
check(!view.belongs({entries: [command], seen: view.describe(command)}, {...command, ts: 11}),
  'a command always has its own line');
group.entries.push(media(11, 'raw upload: c.ts (9 bytes)'), media(12, 'fullVideo ready: b.mp4'));
check(view.groupText(group) === 'sent 2 files, 1 file ready to watch', view.groupText(group));
""")


def test_every_patch_says_in_one_sentence_what_it_is_for():
    for pid, info in ALL_PATCHERS.items():
        assert 20 < len(info["summary"]) < 110, pid
        assert "\n" not in info["summary"], pid
