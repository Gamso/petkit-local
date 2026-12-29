"""The panel's live player (`static/js/live.js`), run in node.

What matters is what reaches the camera: one socket per viewer, closed however
the modal closes, and not reopened at once. A real browser decodes the video;
the media classes here only record what they are given.
"""
import shutil
import subprocess

import pytest

from tests.test_panel_script_loads import DOM_STUB, JS_DIR, MAIN_JS

HARNESS = r"""
const nodes = {};
const node = id => (nodes[id] ??= {
  id, hidden: false, muted: true, textContent: '', innerHTML: '', src: '', currentTime: 0,
  dataset: {}, classes: new Set(id === 'mediaModal' ? ['hidden'] : []),
  classList: {add: c => nodes[id].classes.add(c), remove: c => nodes[id].classes.delete(c),
              contains: c => nodes[id].classes.has(c), toggle: noop},
  buffered: {length: 0}, play: () => Promise.resolve(),
  addEventListener: noop, setAttribute: noop, querySelector: () => null, querySelectorAll: () => [], appendChild: noop,
});
const listeners = {};
document.getElementById = node;
document.addEventListener = (type, fn) => (listeners[type] ??= []).push(fn);
const click = (action, dataset = {}) => {
  const el = {dataset: {action, ...dataset}, textContent: ''};
  el.closest = () => el;
  listeners.click.forEach(fn => fn({target: el}));
  return el;
};
let now = 1e6;
Date.now = () => now;
let timers = [];
globalThis.setTimeout = (fn, ms) => { const t = {fn, at: now + (ms || 0)}; timers.push(t); return t; };
globalThis.clearTimeout = t => { timers = timers.filter(x => x !== t); };
const pass = ms => {
  const until = now + ms;
  for (;;) {
    const t = timers.filter(x => x.at <= until).sort((a, b) => a.at - b.at)[0];
    if (!t) break;
    now = Math.max(now, t.at);
    clearTimeout(t);
    t.fn();
  }
  now = until;
};
let sockets = [];
globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.sent = []; this.open = true; sockets.push(this); }
  send(x) { this.sent.push(x); }
  close() { this.open = false; }
  addEventListener() {}
};
let appended = [], types = [];
window.MediaSource = class {
  static isTypeSupported(t) { return !/hvc1|flac/.test(t); }
  addEventListener(type, fn) { queueMicrotask(fn); }
  addSourceBuffer(t) {
    types.push(t);
    return {updating: false, addEventListener: noop, appendBuffer: b => appended.push(b)};
  }
};
URL.createObjectURL = () => 'blob:x';
URL.revokeObjectURL = noop;
location.protocol = 'https:';
location.host = 'ha.example';
location.pathname = '/ingress/abc/';
const live = () => sockets.filter(s => /stream/.test(s.url));
const check = (ok, what) => { if (!ok) throw new Error(what + ' | ' + node('live-status').textContent); };
const tick = () => new Promise(r => setImmediate(r));

await import(MAIN);
const {renderSection} = await import(DELEGATE);
const card = renderSection('live', {id: 7, name: '"><img src=x>'});
check(card.includes('data-id="7"') && !card.includes('<img'), 'the card, escaped');

click('live-open', {id: '7', name: 'Cam'}); await tick(); pass(0);
check(live().length === 1, 'one socket');
const ws = live()[0];
check(ws.url === 'wss://ha.example/ingress/abc/api/stream/api/ws?src=7', 'url ' + ws.url);
ws.onopen();
const ask = JSON.parse(ws.sent[0]);
check(ask.type === 'mse' && ask.value.includes('avc1.640029') && !/hvc1|flac/.test(ask.value), 'codecs');
ws.onmessage({data: JSON.stringify({type: 'mse', value: 'video/mp4; codecs="avc1"'})});
ws.onmessage({data: new ArrayBuffer(4)});
check(types.length === 1 && appended.length === 1, 'video appended');
check(node('live-status').textContent === 'Live', 'says live');

click('close-modal');
check(!ws.open, 'closing the modal lets the camera go');
click('live-open', {id: '7', name: 'Cam'}); await tick(); pass(5000);
check(live().length === 1, 'the camera is left to rest');
pass(1500);
check(live().length === 2, 'then opened again');

pass(44000);
check(live()[1].open, 'a slow camera is waited for');
pass(2000);
check(!live()[1].open && !node('live-again').hidden, 'a camera that never answers ends, with a retry');

click('live-again', {id: '7'}); await tick(); pass(6000);
check(live().length === 3 && node('live-again').hidden, 'retried');
live()[2].onmessage({data: JSON.stringify({type: 'error', value: 'read tcp 192.0.2.1: x'})});
check(!live()[2].open && !node('live-status').textContent.includes('192.0.2'), 'a refusal');

click('live-again', {id: '7'}); await tick(); pass(6000);
document.hidden = true;
listeners.visibilitychange.forEach(fn => fn());
check(live().length === 4 && !live()[3].open, 'a hidden tab lets the camera go');
console.log('LIVE_OK');
process.exit(0);
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_live_player_opens_and_lets_go_of_the_camera(tmp_path):
    script = tmp_path / "live.mjs"
    code = HARNESS.replace("MAIN", repr(MAIN_JS.as_uri())).replace(
        "DELEGATE", repr((JS_DIR / "delegate.js").as_uri()))
    script.write_text(DOM_STUB + code, encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert "LIVE_OK" in r.stdout, r.stderr.strip()[-2000:]
