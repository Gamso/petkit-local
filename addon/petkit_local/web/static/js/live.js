import { BASE, esc } from './core.js';
import { onAction, onSection } from './delegate.js';
import { closeModal, openModal } from './media.js';

// ---------------- Live view ----------------
//
// The browser half of `web/api/stream.py`: go2rtc's fMP4 WebSocket ("MSE"),
// the transport the phone app uses too. It rides on the panel's own origin, so
// it works through Ingress or a reverse proxy with no port to map, where
// WebRTC needs 8555 published first; it is a second or two behind for it.
//
// One socket is one viewer and, however many there are, one connection to the
// camera. There is deliberately no fallback to polling `api/frame.jpeg`: with
// nobody else watching, every frame opens the camera anew, and a Dual-Hopper 2
// has about 370 connections in it before it needs a restart
// (`media/tserver_relay.py`).
//
// It plays in the modal because the device page is repainted through innerHTML
// every few seconds, which would destroy a <video> in it.

// What go2rtc may send, narrowed to what this browser plays.
const CODECS = [
  'avc1.640029',
  'avc1.64002A',
  'avc1.640033',
  'hvc1.1.6.L153.B0',
  'mp4a.40.2',
  'mp4a.40.5',
  'flac',
  'opus',
];
// Between leaving a camera and opening it again: its server refuses a
// connection that comes right after another (`patchers/camera.py`).
const REST_MS = 6000;
// A camera that does not answer is retried for up to 38 s by the server.
const START_TIMEOUT_MS = 45000;
const STALL_TIMEOUT_MS = 30000;
const MAX_LAG_S = 4;
const KEEP_S = 15;

let session = null;
const leftAt = new Map(); // device id -> when its camera was last let go

function status(text) {
  const el = document.getElementById('live-status');
  if (el) el.textContent = text;
}

// Ends the session and lets the camera go. With a reason, the modal stays open
// to show it, next to a button to try again.
function stop(reason) {
  const s = session;
  if (!s) return;
  session = null;
  clearTimeout(s.timer);
  if (s.ws) {
    s.ws.close();
    leftAt.set(s.id, Date.now());
  }
  if (s.url) URL.revokeObjectURL(s.url);
  if (reason) {
    status(reason);
    const again = document.getElementById('live-again');
    if (again) again.hidden = false;
  }
}

// Restarted by everything received: what it fires on is silence.
function watch(s, ms, reason) {
  clearTimeout(s.timer);
  s.timer = setTimeout(() => {
    if (session === s) stop(reason);
  }, ms);
}

// Append what is queued, drop what was watched, stay near the live edge.
function pump(s) {
  const { sb, video, queue } = s;
  if (session !== s || !sb || sb.updating) return;
  try {
    const n = video.buffered.length;
    if (n) {
      const start = video.buffered.start(0),
        end = video.buffered.end(n - 1);
      if (video.currentTime < start || end - video.currentTime > MAX_LAG_S) {
        video.currentTime = Math.max(start, end - 0.5);
      }
      if (video.currentTime - start > KEEP_S * 2) {
        sb.remove(start, video.currentTime - KEEP_S);
        return; // `updateend` comes back here for the queue
      }
    }
    if (queue.length) sb.appendBuffer(queue.shift());
  } catch (e) {
    stop('This browser could not play the video (' + e.name + ').');
  }
}

function onText(s, text) {
  let msg;
  try {
    msg = JSON.parse(text);
  } catch (e) {
    return;
  }
  if (msg.type === 'error') {
    stop('The camera did not answer. Try again in a moment.');
  } else if (msg.type === 'mse' && !s.sb) {
    try {
      s.sb = s.ms.addSourceBuffer(msg.value);
    } catch (e) {
      stop('This browser cannot play this camera’s video (' + msg.value + ').');
      return;
    }
    s.sb.addEventListener('updateend', () => pump(s));
    pump(s);
  }
}

function connect(s) {
  if (session !== s) return;
  status('Waking the camera…');
  watch(s, START_TIMEOUT_MS, 'The camera did not answer. Try again in a moment.');
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(
    `${proto}//${location.host}${BASE}api/stream/api/ws?src=${encodeURIComponent(s.id)}`,
  );
  s.ws = ws;
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => ws.send(JSON.stringify({ type: 'mse', value: s.codecs }));
  ws.onmessage = ev => {
    if (session !== s) return;
    if (typeof ev.data === 'string') {
      onText(s, ev.data);
      return;
    }
    if (!s.live) {
      s.live = true;
      status('Live');
    }
    watch(s, STALL_TIMEOUT_MS, 'The camera stopped sending.');
    s.queue.push(ev.data);
    pump(s);
  };
  ws.onclose = () => {
    if (session === s) {
      stop(s.live ? 'The camera stopped sending.' : 'The live view could not be reached.');
    }
  };
}

function start(id) {
  stop();
  const video = document.getElementById('live-video');
  document.getElementById('live-again').hidden = true;
  const s = { id, video, ws: null, ms: null, sb: null, url: '', queue: [], live: false, timer: 0 };
  session = s;
  // An iPhone has only the "managed" one, and only without AirPlay.
  const Source = window.ManagedMediaSource || window.MediaSource;
  s.codecs = Source
    ? CODECS.filter(c => Source.isTypeSupported(`video/mp4; codecs="${c}"`)).join()
    : '';
  if (!s.codecs) {
    stop('This browser cannot play a live view.');
    return;
  }
  s.ms = new Source();
  s.ms.addEventListener(
    'sourceopen',
    () => {
      const rest = (leftAt.get(id) || 0) + REST_MS - Date.now();
      if (rest > 0) status('Letting the camera rest for a few seconds…');
      s.timer = setTimeout(() => connect(s), Math.max(0, rest));
    },
    { once: true },
  );
  video.disableRemotePlayback = true;
  s.url = URL.createObjectURL(s.ms);
  video.src = s.url;
  video.play().catch(() => {});
}

onSection('live', d => {
  const id = esc(String(d.id));
  return `<div class="row live-row" style="margin:6px 0 10px"><button class="act" data-action="live-open" data-id="${id}" data-name="${esc(d.name || '')}">▶ Watch live</button><span class="mut">The camera only streams while you watch.</span></div>`;
});

onAction('live-open', el => {
  const id = el.dataset.id;
  openModal(
    `<b>${esc(el.dataset.name || id)}</b>
    <video id="live-video" autoplay muted playsinline></video>
    <div class="row live-row">
      <button class="act" id="live-again" data-action="live-again" data-id="${esc(id)}" hidden>▶ Watch again</button>
      <button class="ghost act" data-action="live-sound">🔇 Sound off</button>
      <button class="ghost act" data-action="live-full">⛶ Full screen</button>
      <span class="mut" id="live-status" role="status"></span>
    </div>`,
    () => stop(),
  );
  start(id);
});
onAction('live-again', el => start(el.dataset.id));
onAction('live-sound', el => {
  const video = document.getElementById('live-video');
  video.muted = !video.muted;
  el.textContent = video.muted ? '🔇 Sound off' : '🔊 Sound on';
});
onAction('live-full', () => {
  const video = document.getElementById('live-video');
  // An iPhone has full screen for a <video> only, under its own name.
  if (video.requestFullscreen) video.requestFullscreen().catch(() => {});
  else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();
});

// A tab left in the background would keep the camera streaming for nobody.
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stop('Stopped while this tab was in the background.');
});
window.addEventListener('pagehide', () => closeModal());
