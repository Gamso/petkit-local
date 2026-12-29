import { api, esc, toast, fmtTs, copyText } from './core.js';
import { onAction, onChange } from './delegate.js';
import { loadCapture } from './capture.js';
import { belongs, describe, groupText, isHeartbeat, logDetailText } from './traffic_view.js';

// ---------------- Live traffic ----------------
//: How many entries this browser keeps. The cap is why the count is worth
//: showing: "Device logs" reports its line count off the server's whole file,
//: while this list silently drops its oldest entry past the limit.
const LOG_CAP = 600;
const FILTERS = [
  ['', 'Everything'],
  ['problem', 'Problems'],
  ['command', 'Commands'],
  ['media', 'Media'],
];
const LOG = { rows: [], device: '', type: '', heartbeats: false, paused: false, missed: 0 };
//: The lines on screen, newest first; each one's entries are oldest first.
let groups = [];
const opened = new Set();
let entryIds = 0;
const logDevices = new Map();

const byId = id => document.getElementById(id);
const nameOf = e =>
  e.device_id == null ? '' : logDevices.get(String(e.device_id)) || '#' + e.device_id;

function updateLogDevices() {
  const pick = byId('logDevice');
  if (!pick) return;
  pick.innerHTML =
    '<option value="">All devices</option>' +
    [...logDevices]
      .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
      .map(([id, name]) => `<option value="${esc(id)}">${esc(name)} #${esc(id)}</option>`)
      .join('');
  pick.value = LOG.device;
}
api('devices')
  .then(devices => {
    for (const d of devices) logDevices.set(String(d.id), d.name || d.type || 'Device');
    updateLogDevices();
    drawAll();
  })
  .catch(() => {});

function matchesLogDevice(e) {
  return !LOG.device || (e.device_id != null && String(e.device_id) === LOG.device);
}
const matchesType = e =>
  (!LOG.type || describe(e).type === LOG.type) && (LOG.heartbeats || !isHeartbeat(e));

// What the list shows and the download saves.
const visibleRows = () => LOG.rows.filter(e => matchesLogDevice(e) && matchesType(e));

// ---- drawing ----
// Bodies are built when a row is opened: 600 pretty-printed payloads nobody
// asked for were most of what this page cost.
function entryBody(e, summary) {
  const dt = e.detail ? logDetailText(e.detail) : '';
  return `<div class="ld">${summary ? `<div class="mut lsum">${esc(e.summary || e.kind)}</div>` : ''}${dt ? `<pre>${esc(dt)}</pre>` : ''}
    <button class="mini" data-action="copy-log" data-id="${esc(e.id)}">Copy</button></div>`;
}
function entryLine(e) {
  const open = opened.has(e.id);
  return `<div class="l in"><button class="lh" data-action="toggle-log" data-id="${esc(e.id)}" aria-expanded="${open}">
    <span class="lt">${fmtTs(e.ts)}</span><span class="lsum">${esc(e.summary || e.kind)}</span></button>
    ${open ? entryBody(e) : ''}</div>`;
}
function groupHtml(g) {
  const { entries, seen, id } = g;
  const last = entries[entries.length - 1];
  const open = opened.has(id);
  const many = entries.length > 1;
  const body = !open
    ? ''
    : many
      ? [...entries].reverse().map(entryLine).join('')
      : entryBody(last, true);
  return `<div class="l ${esc(seen.type)}"><button class="lh" data-action="toggle-log" data-id="${esc(id)}" aria-expanded="${open}">
    <span class="lt">${fmtTs(last.ts)}</span><span class="lk">${esc(seen.label)}</span>
    <span class="ltext"><b>${esc(nameOf(last))}</b> ${esc(groupText(g))}</span>
    <span class="ln">${many ? entries.length : ''}</span><span class="chev" aria-hidden="true">▸</span></button>${body}</div>`;
}
const newGroup = e => ({ id: 'g' + e.id, entries: [e], seen: describe(e) });

/** Puts one entry in its group; true when that is a new line. */
function place(e) {
  const seen = describe(e);
  if (groups.length && belongs(groups[0], e, seen)) {
    groups[0].entries.push(e);
    return false;
  }
  groups.unshift(newGroup(e));
  return true;
}
function drawAll() {
  const v = byId('logView');
  if (!v) return;
  groups = [];
  visibleRows().forEach(place);
  v.innerHTML = groups.length
    ? groups.map(groupHtml).join('')
    : `<p class="mut empty">${LOG.rows.length ? 'Nothing of this kind among the last entries.' : 'Waiting for a device to talk to this server…'}</p>`;
  drawCounts();
}
function redraw(g) {
  const node = byId('logView').children[groups.indexOf(g)];
  if (node) node.outerHTML = groupHtml(g);
}
function drawCounts() {
  const bar = byId('logFilters');
  if (!bar) return;
  const of = LOG.rows.filter(matchesLogDevice);
  const count = type => of.filter(e => describe(e).type === type).length;
  bar.innerHTML = FILTERS.map(
    ([k, label]) =>
      `<button class="chip-btn${k === LOG.type ? ' on' : ''}" aria-pressed="${k === LOG.type}" data-action="log-filter" data-k="${k}">${label}${k ? `<span class="chip-n">${count(k)}</span>` : ''}</button>`,
  ).join('');
  byId('logPause').textContent = LOG.paused
    ? `Resume${LOG.missed ? ` (${LOG.missed} new)` : ''}`
    : 'Pause';
  const quiet = of.filter(isHeartbeat).length;
  byId('logCount').textContent = [
    LOG.rows.length >= LOG_CAP ? `the last ${LOG_CAP} entries` : `${LOG.rows.length} entries`,
    quiet && !LOG.heartbeats && !LOG.type ? `${quiet} heartbeats hidden` : '',
  ]
    .filter(Boolean)
    .join(' · ');
}
let countsTimer = null;
function scheduleCounts() {
  countsTimer ||= setTimeout(() => {
    countsTimer = null;
    drawCounts();
  }, 250);
}

function pushLog(e) {
  if (e.kind === 'ping') return;
  // A socket that reconnects is replayed the last entries again.
  if (LOG.rows.some(r => r.seq === e.seq && r.ts === e.ts)) return;
  if (e.device_id != null && !logDevices.has(String(e.device_id))) {
    logDevices.set(String(e.device_id), 'Device');
    updateLogDevices();
  }
  e.id = 'e' + ++entryIds;
  LOG.rows.push(e);
  const dropped = LOG.rows.length > LOG_CAP ? LOG.rows.shift() : null;
  if (dropped) opened.delete(dropped.id);
  if (!byId('logView')) return;
  scheduleCounts();
  if (LOG.paused) {
    LOG.missed++;
    return;
  }
  if (dropped) forget(dropped);
  if (!matchesLogDevice(e) || !matchesType(e)) return;
  if (!groups.length) return drawAll();
  if (place(e)) byId('logView').insertAdjacentHTML('afterbegin', groupHtml(groups[0]));
  else redraw(groups[0]);
}
// The entry past the cap is the oldest of the last line.
function forget(e) {
  const g = groups[groups.length - 1];
  if (!g || g.entries[0] !== e) return;
  g.entries.shift();
  if (g.entries.length) return redraw(g);
  byId('logView').lastElementChild.remove();
  groups.pop();
}

// ---- controls ----
onAction('toggle-log', el => {
  const id = el.dataset.id;
  if (!opened.delete(id)) opened.add(id);
  const g = groups.find(x => x.id === id || x.entries.some(e => e.id === id));
  if (!g) return;
  redraw(g);
  const again = byId('logView').querySelector(`[data-action="toggle-log"][data-id="${id}"]`);
  if (again) again.focus();
});
onAction('log-filter', el => {
  LOG.type = el.dataset.k;
  drawAll();
});
onChange('log-device', el => {
  LOG.device = el.value;
  drawAll();
});
onChange('log-heartbeats', el => {
  LOG.heartbeats = el.checked;
  drawAll();
});
onAction('pause-log', () => {
  LOG.paused = !LOG.paused;
  LOG.missed = 0;
  LOG.paused ? drawCounts() : drawAll();
});
onAction('clear-log', () => {
  LOG.rows = [];
  LOG.missed = 0;
  opened.clear();
  drawAll();
});

// One entry whole, header included: a pasted detail with no timestamp or
// endpoint on it is hard to place once it is out of the list.
function entryText(e) {
  const head = `[${fmtTs(e.ts)}] ${e.kind}${e.device_id != null ? ' #' + e.device_id : ''} — ${e.summary || ''}`;
  const body = e.detail ? logDetailText(e.detail) : '';
  return body ? head + '\n' + body : head;
}
onAction('copy-log', el => {
  const e = LOG.rows.find(r => r.id === el.dataset.id);
  if (e) copyText(entryText(e));
});

// Save what is on screen: the point of the download is attaching it to a bug
// report, so it follows the same filters as the list.
onAction('download-log', () => {
  const rows = visibleRows();
  if (!rows.length) return toast('Nothing to download yet');
  const text = rows.map(entryText).join('\n\n' + '─'.repeat(70) + '\n\n');
  const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = `petkit-local-traffic-${stamp}.log`;
  a.click();
  // Revoking immediately can cancel the download in some browsers; one tick is
  // enough for the navigation to have been started.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast(`Saved ${rows.length} entries`);
});

function loadTraffic() {
  drawCounts();
  if (!LOG.rows.length) drawAll();
  loadCapture();
}

export { pushLog, loadTraffic };
