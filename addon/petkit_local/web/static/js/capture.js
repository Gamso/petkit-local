import { BASE, api, esc, toast, fmtBytes } from './core.js';
import { onAction, onChange } from './delegate.js';

// ---------------- Capture ----------------
async function loadCapture() {
  const [c, info] = await Promise.all([api('capture'), api('info').catch(() => ({}))]);
  const v = document.getElementById('capView');
  const files = c.files || [];
  v.innerHTML = `
    <label class="ctrl capture-switch" for="setting-capture"><span><b>Record all traffic to files</b><br>
      <span class="mut">Every request and MQTT message, for analysing a problem. It starts at once, and nothing deletes the files but you.</span></span>
      <span class="sw"><input type="checkbox" id="setting-capture" ${c.enabled ? 'checked' : ''} ${info.settings_writable === false ? 'disabled' : ''} data-change="set-capture"><span class="sl"></span></span></label>
    <p class="notice-text"><b>Every capture is sensitive.</b> It is a verbatim recording, with nothing filtered: your <b>Wi-Fi SSID</b>, LAN addresses, the device serial and its signing secret, and in the <b>proxy</b> files the full exchanges with PetKit <b>including your account credentials</b>. Read one before you send it anywhere.</p>
    ${
      files.length
        ? `<table><thead><tr><th>File</th><th>Lines</th><th>Size</th><th></th></tr></thead><tbody>${files.map(fileRow).join('')}</tbody></table>
    <p class="sub" style="margin-top:10px"><b>${esc(fmtBytes(files.reduce((n, f) => n + f.size, 0)))}</b> in <code>${esc(c.dir)}</code>.</p>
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
onChange('set-capture', async el => {
  const r = await api('settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ capture: el.checked }),
  });
  toast(
    r.ok ? (el.checked ? 'Recording' : 'Recording stopped') : 'Error: ' + (r.error || 'failed'),
  );
  loadCapture();
});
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
