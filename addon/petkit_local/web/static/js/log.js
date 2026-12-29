import { BASE, api, esc, fmtTs, fmtBytes } from './core.js';
import { onChange, onInput } from './delegate.js';

// ---------------- Device logs (uploaded by the device itself) ----------------
// Filtering is server-side: a devRun.log runs to a few thousand lines, and
// shipping the whole file on every keystroke costs more than shipping the
// matches. The input is debounced so a fast typist queues one request, not ten.
const DEVLOG = { files: [], sel: '', q: '', reason: '' };
let _devlogT = null;

const DEVLOG_REASONS = {
  no_log_root: 'no log directory is configured',
  no_bucket_endpoint: 'this app has no bucket address, so there is nowhere to send the device',
  authority_not_splittable:
    'the bucket address cannot be split into a host the device can build — it needs a dotted name or IP',
};

async function loadDeviceLogs() {
  const r = await api('devicelogs');
  DEVLOG.files = r.files || [];
  DEVLOG.reason = r.reason || '';
  const pick = document.getElementById('devLogPick');
  if (!pick) return;
  if (!DEVLOG.files.length) {
    pick.innerHTML = '<option value="">no logs yet</option>';
    const why = DEVLOG.reason
      ? `Cannot collect: ${DEVLOG_REASONS[DEVLOG.reason] || esc(DEVLOG.reason)}.`
      : (r.enabled_devices || []).length
        ? 'Collection is on. The device uploads on its own schedule — a reboot is the usual trigger.'
        : 'No device has debug log collection turned on.';
    document.getElementById('devLogView').innerHTML =
      `<p class="mut" style="padding:14px">${esc(why)}</p>`;
    document.getElementById('devLogDl').style.display = 'none';
    document.getElementById('devLogCount').textContent = '';
    return;
  }
  if (!DEVLOG.files.some(f => f.rel === DEVLOG.sel)) DEVLOG.sel = DEVLOG.files[0].rel;
  pick.innerHTML = DEVLOG.files
    .map(
      f =>
        `<option value="${esc(f.rel)}" ${f.rel === DEVLOG.sel ? 'selected' : ''}>${esc(fmtTs(f.mtime))} · #${esc(f.device ?? '?')} · ${esc(fmtBytes(f.size))}</option>`,
    )
    .join('');
  readDeviceLog();
}

function devlogUrl(rel, extra) {
  return 'devicelogs/' + rel.split('/').map(encodeURIComponent).join('/') + (extra || '');
}

async function readDeviceLog() {
  if (!DEVLOG.sel) return;
  const q = DEVLOG.q;
  const r = await api(devlogUrl(DEVLOG.sel, '?q=' + encodeURIComponent(q)));
  if (q !== DEVLOG.q) return; // a newer keystroke already won
  const view = document.getElementById('devLogView');
  const dl = document.getElementById('devLogDl');
  dl.style.display = '';
  dl.href = BASE + 'api/' + devlogUrl(DEVLOG.sel, '?download=1');
  document.getElementById('devLogCount').textContent = q
    ? `${r.matched} of ${r.total} lines`
    : `${r.total} lines`;
  if (!r.lines.length) {
    view.innerHTML = `<p class="mut" style="padding:14px">No line matches.</p>`;
    return;
  }
  view.innerHTML = r.lines
    .map(
      ([n, text]) =>
        `<div class="dl"><span class="ln">${n}</span><span>${hl(text, q)}</span></div>`,
    )
    .join('');
}

// Highlight without ever emitting unescaped input: the raw line is split around
// each match and EVERY fragment is escaped, so `<mark>` is the only markup that
// reaches the DOM. Single-term queries only — with several terms there is no
// one span to mark.
function hl(text, q) {
  const terms = q.split(/\s+/).filter(Boolean);
  if (terms.length !== 1) return esc(text);
  const needle = terms[0].toLowerCase();
  const low = text.toLowerCase();
  let out = '',
    i = 0,
    j;
  while ((j = low.indexOf(needle, i)) !== -1) {
    out += esc(text.slice(i, j)) + '<mark>' + esc(text.slice(j, j + needle.length)) + '</mark>';
    i = j + needle.length;
  }
  return out + esc(text.slice(i));
}

onChange('devlog-pick', el => {
  DEVLOG.sel = el.value;
  readDeviceLog();
});
onInput('devlog-grep', el => {
  DEVLOG.q = el.value;
  clearTimeout(_devlogT);
  _devlogT = setTimeout(readDeviceLog, 200);
});

export { DEVLOG_REASONS, loadDeviceLogs };
