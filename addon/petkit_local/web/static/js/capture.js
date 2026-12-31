import { BASE, api, dayAndTime, esc, toast, fmtBytes } from './core.js';
import { onAction, onChange } from './delegate.js';

// ---------------- Capture ----------------
// Both limits come with the choices the server accepts; 0 is no limit.
const hours = h => (h === 0 ? 'Never' : h === 1 ? '1 hour' : h === 168 ? '7 days' : h + ' hours');
const megabytes = m => (m === 0 ? 'No limit' : m >= 1024 ? m / 1024 + ' GB' : m + ' MB');

function limitSelect(key, label, value, choices, name, off) {
  return `<label class="ctrl" for="setting-${key}"><span>${label}</span><span class="cn">
    <select id="setting-${key}" data-change="set-capture-limit" data-key="${key}" ${off}>${choices
      .map(c => `<option value="${esc(c)}" ${c === value ? 'selected' : ''}>${name(c)}</option>`)
      .join('')}</select></span></label>`;
}

// When a running capture will end, in one sentence.
function captureEnd(c) {
  if (!c.enabled) return '';
  if (!c.max_hours && !c.max_mb)
    return '<p class="danger-link">Recording until you stop it. The files can fill the disk.</p>';
  const at = c.ends_at ? ` on ${esc(dayAndTime(c.ends_at))}` : ` after ${hours(c.max_hours)}`;
  const size = `once the files reach ${megabytes(c.max_mb)}`;
  const when = !c.max_hours ? ' ' + size : c.max_mb ? `${at}, or ${size}` : at;
  return `<p>Recording. It stops${when}.</p>`;
}

function captureStopped(s) {
  if (!s) return '';
  const why =
    s.reason === 'size'
      ? `the files reached ${megabytes(s.limit)}`
      : `it had been on for ${hours(s.limit)}`;
  return `<div class="card notice" role="status"><b>Recording stopped by itself on ${esc(dayAndTime(s.at))}: ${esc(why)}.</b><br>Nothing was deleted.${
    s.reason === 'size'
      ? ' Delete some files or choose a larger limit before you record again.'
      : ''
  }</div>`;
}

// A capture can end while this page is open, and its switch would still say on.
const LOOK_AGAIN_MS = 15000;
let lookAgain = 0;
function watchForTheEnd() {
  clearTimeout(lookAgain);
  lookAgain = setTimeout(async () => {
    const el = document.getElementById('setting-capture');
    if (!el || !el.offsetParent) return; // another page: opening this one loads it
    const r = await api('settings').catch(() => null);
    if (r && r.settings && !r.settings.capture) loadCapture();
    else watchForTheEnd();
  }, LOOK_AGAIN_MS);
}

async function loadCapture() {
  const [c, info] = await Promise.all([api('capture'), api('info').catch(() => ({}))]);
  const v = document.getElementById('capView');
  const files = c.files || [];
  const off = info.settings_writable === false ? 'disabled' : '';
  if (c.enabled) watchForTheEnd();
  else clearTimeout(lookAgain);
  v.innerHTML = `
    ${captureStopped(c.stopped)}
    <label class="ctrl capture-switch" for="setting-capture"><span><b>Record all traffic to files</b><br>
      <span class="mut">Every request and MQTT message, for analysing a problem. It starts at once.</span></span>
      <span class="sw"><input type="checkbox" id="setting-capture" ${c.enabled ? 'checked' : ''} ${off} data-change="set-capture"><span class="sl"></span></span></label>
    <div class="ctrls capture-limits">
      ${limitSelect('capture_max_hours', 'Stop after', c.max_hours, c.choices.max_hours, hours, off)}
      ${limitSelect('capture_max_mb', 'Stop at', c.max_mb, c.choices.max_mb, megabytes, off)}
    </div>
    ${captureEnd(c)}
    <p class="notice-text"><b>Every capture is sensitive.</b> It is a verbatim recording, with nothing filtered: your <b>Wi-Fi SSID</b>, LAN addresses, the device serial and its signing secret, and in the <b>proxy</b> files the full exchanges with PetKit <b>including your account credentials</b>. Read one before you send it anywhere.</p>
    ${
      files.length
        ? `<table><thead><tr><th>File</th><th>Lines</th><th>Size</th><th></th></tr></thead><tbody>${files.map(fileRow).join('')}</tbody></table>
    <p class="sub" style="margin-top:10px"><b>${esc(fmtBytes(files.reduce((n, f) => n + f.size, 0)))}</b>${c.max_mb ? ' of ' + megabytes(c.max_mb) : ''} in <code>${esc(c.dir)}</code>. Only you delete them.</p>
    <div id="capBody"></div>`
        : c.enabled
          ? `<p class="mut">Recording to <code>${esc(c.dir)}</code>. The first file appears once a device talks to this server.</p>`
          : ''
    }`;
}
const fileRow = f =>
  `<tr><td><a data-action="view-capture" data-name="${esc(f.name)}">${esc(f.name)}</a></td><td>${esc(f.lines)}</td><td>${esc(fmtBytes(f.size))}</td>
      <td class="cap-acts"><a href="${esc(BASE + 'api/capture/' + encodeURIComponent(f.name) + '/download')}">download</a>
      <a data-action="delete-capture" data-name="${esc(f.name)}" data-size="${esc(f.size)}" class="danger-link">delete</a></td></tr>`;
async function saveCapture(changes, done) {
  const r = await api('settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(changes),
  });
  toast(r.ok ? done : 'Error: ' + (r.error || 'failed'));
  loadCapture();
}
onChange('set-capture', el =>
  saveCapture({ capture: el.checked }, el.checked ? 'Recording' : 'Recording stopped'),
);
onChange('set-capture-limit', el =>
  saveCapture({ [el.dataset.key]: Number(el.value) }, 'Limit saved'),
);
onAction('delete-capture', el => deleteCapture(el.dataset.name, Number(el.dataset.size)));
async function deleteCapture(name, size) {
  // Irreversible and there is no second copy — a capture is usually the only
  // record of whatever it was recorded to investigate.
  if (!confirm(`Delete ${name} (${fmtBytes(size)})?\n\nThis cannot be undone.`)) return;
  const r = await api('capture/' + encodeURIComponent(name), { method: 'DELETE' });
  toast(r.ok ? 'Deleted ' + name : 'Error: ' + (r.error || 'failed'));
  // Clear the viewer if it was showing the file that just went away.
  const body = document.getElementById('capBody');
  if (body && body.textContent.includes(name)) body.innerHTML = '';
  loadCapture();
}
onAction('view-capture', el => viewCapture(el.dataset.name));
async function viewCapture(name) {
  // The name is a directory entry, so it can hold anything a filesystem allows —
  // percent-encode it rather than pasting it straight into the request path.
  const r = await api('capture/' + encodeURIComponent(name) + '?limit=60');
  document.getElementById('capBody').innerHTML =
    '<b>' +
    esc(name) +
    '</b> <span class="mut">(last ' +
    r.records.length +
    ' of ' +
    r.total +
    ')</span><pre>' +
    esc(r.records.map(x => JSON.stringify(x, null, 1)).join('\n')) +
    '</pre>';
}

export { loadCapture };
