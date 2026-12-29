import { api, esc, toast, fmtBytes } from './core.js';
import { onAction } from './delegate.js';

// ---------------- Patchers ----------------
// A run ends by drawing this page again, and what it wrote is then the only
// account of why it failed: the logs and the opened details outlive a redraw.
function keepOpened(v) {
  const logs = [...v.querySelectorAll('pre.plog')].map(l => [l.id, l.textContent]);
  const opened = [...v.querySelectorAll('details[data-k][open]')].map(d => d.dataset.k);
  return () => {
    for (const [id, text] of logs) if (text) showLog(id, text);
    for (const d of v.querySelectorAll('details[data-k]'))
      if (opened.includes(d.dataset.k)) d.open = true;
  };
}
function showLog(id, text) {
  const lg = document.getElementById(id);
  if (!lg) return;
  lg.style.display = 'block';
  lg.textContent = text;
  lg.scrollTop = lg.scrollHeight;
}

async function loadPatchers() {
  const ds = await api('devices');
  const v = document.getElementById('patchView');
  if (!ds.length) {
    v.innerHTML =
      '<div class="empty"><b>No devices connected</b><p class="mut">Connect a device first, then come back to apply patches.</p></div>';
    return;
  }
  const cards = [];
  const others = [];
  for (const dev of ds) {
    const p = await api('devices/' + dev.id + '/patcher');
    if (p.supported) {
      cards.push(patchesCard(dev, p));
      continue;
    }
    const fw = await api('devices/' + dev.id + '/firmware');
    if (fw.supported) cards.push(firmwareCard(dev, fw));
    else others.push(dev.name);
  }
  const restore = keepOpened(v);
  v.innerHTML = `<p class="sub">Patches change a device's own software, at your own risk: the authors are not responsible for a device that no longer starts or a lost warranty. Read a patch's details before you install it.</p>
    ${cards.join('')}
    ${others.length ? `<p class="mut">Nothing to patch on ${esc(others.join(', '))}.</p>` : ''}`;
  restore();
}

// One patch, or one step of a firmware: what it is for on one line, its state
// or its one button at the end of it, and the rest unfolded on demand.
function patchRow({ key, name, summary, side, details, note }) {
  return `<div class="patch">
    <div class="patch-head">
      <div class="grow"><b>${esc(name)}</b><div class="mut">${esc(summary)}</div></div>
      ${side}
    </div>
    ${note || ''}
    <details class="adv" data-k="${esc(key)}"><summary>Details</summary>${details}</details>
    <pre class="plog" id="plog_${esc(key)}" style="display:none"></pre>
  </div>`;
}
const cardHead = (dev, line) =>
  `<h3>${esc(dev.name)}</h3><p class="sub">${esc([dev.type.toUpperCase() + ' · #' + dev.id, ...line].join(' · '))}</p>`;

function patchesCard(dev, p) {
  const ip = p.device_ip;
  const all = Object.entries(p.patchers || {});
  const active = all.filter(([, pt]) => pt.applied).length;
  ipProblems[dev.id] = p.device_ip_problem || '';
  let head = cardHead(dev, [
    ...(dev.firmware ? ['firmware ' + dev.firmware] : []),
    `${active} of ${all.length} patches active`,
    // The one input to a patcher nobody typed: files are fetched from here.
    ...(ip ? ['reached at ' + ip] : []),
  ]);
  if (!ip)
    head +=
      '<p class="badge warn">Device IP unknown — wait for a state_report before patching.</p>';
  else if (p.device_ip_problem)
    head += `<p class="badge warn">Not trusting ${esc(ip)}: ${esc(p.device_ip_problem)}. Install and Remove will ask you for the device's address.</p>`;
  return `<div class="card">${head}${all.map(([pid, pt]) => patchCardRow(dev, pid, pt, !!ip)).join('')}</div>`;
}

function patchCardRow(dev, pid, pt, reachable) {
  const data = `data-id="${esc(dev.id)}" data-patcher="${esc(pid)}" data-name="${esc(pt.name)}"`;
  const cannot = pt.greyed || !reachable ? ' disabled' : '';
  // Real newlines in the description are rendered by `white-space:pre-line`;
  // only the literal two-character sequence "\n" becomes a <br>. Splitting
  // first and escaping each piece keeps that without ever un-escaping.
  const desc = String(pt.description ?? '')
    .split('\\n')
    .map(esc)
    .join('<br>');
  const badge = pt.unavailable
    ? `<span class="badge warn">${esc(pt.unavailable)}</span>`
    : pt.applied || pt.greyed
      ? '<span class="badge ok">Active</span>'
      : '';
  return patchRow({
    key: dev.id + '_' + pid,
    name: pt.name,
    summary: pt.summary,
    side:
      badge || `<button class="act" data-action="apply-patch" ${data}${cannot}>Install</button>`,
    details: `
      <p class="sub" style="white-space:pre-line">${desc}</p>
      ${pt.needs_pubkey ? `<label class="mut field-label">Public key<input type="text" class="ssh-pubkey" data-dev="${esc(dev.id)}" data-patcher="${esc(pid)}" placeholder="ssh-rsa AAAA... or ecdsa-sha2-..." value="${esc(pt.ssh_pubkey || '')}"></label>` : ''}
      <p class="mut" title="Checked on the device before anything is written. The exact requirement is measured at apply time and is usually smaller.">Needs about ${esc(fmtBytes(pt.needs_bytes))} free in the device's writable storage. The partition PetKit's software is on is never modified. Removing a patch deletes its files and restarts the device, which is then back to its original software.</p>
      ${pt.greyed ? '<p class="mut">The device is connected over MQTT, so this patch is doing its work.</p>' : ''}
      ${badge ? `<button class="act ghost" data-action="apply-patch" ${data}${cannot}>Apply again</button>` : ''}
      <button class="act ghost" data-action="remove-patch" ${data}>Remove</button>`,
  });
}
// ESP32 models (T3/T4/D4) have no filesystem to patch: the whole firmware is
// rebuilt with our CA in place of PetKit's and flashed over OTA.
function firmwareCard(dev, fw) {
  const id = esc(dev.id);
  const rel = fw.release;
  const job = fw.job;
  const last = fw.last_result;
  const rows = [
    ['Device reports', esc(fw.firmware || 'unknown')],
    [
      'Stored here',
      rel
        ? `${esc(rel.version)} — ${rel.modules.map(m => esc(m.module)).join(', ')}`
        : 'nothing yet — fetch it from PetKit first',
    ],
    ['Flashed from here', esc(fw.running || 'never')],
  ];
  if (job)
    rows.push([
      'Job',
      `<span class="badge warn">${esc(job.target)} ${esc(job.version)} — ${job.started_at ? 'flashing' : 'waiting for the device'}</span>`,
    ]);
  if (last)
    rows.push([
      'Last job',
      `<span class="badge ${last.ok ? 'ok' : 'warn'}">${esc(last.target)}: ${last.ok ? 'done' : 'failed'}</span> <span class="mut">${esc(last.detail)}</span>`,
    ]);
  const b = fw.broker;
  if (fw.running === 'patched' && b) {
    const here = b.host && b.resolves_to.includes(b.host);
    const dns = here
      ? '<span class="badge ok">points here</span>'
      : b.resolves_to.length
        ? `<span class="badge warn">points at ${esc(b.resolves_to.join(', '))}</span>`
        : '<span class="badge warn">does not resolve</span>';
    rows.push([
      'Broker name',
      `<code>${esc(b.name)}</code> → <code>${esc(b.host || '?')}</code> ${dns}`,
    ]);
    rows.push([
      'MQTT',
      fw.mqtt_connected
        ? '<span class="badge ok">connected</span>'
        : b.in_use
          ? '<span class="badge warn">not connected</span> <span class="mut">it reconnects when it next boots, once the name above points here</span>'
          : '<span class="mut">kept on HTTP while a job is armed</span>',
    ]);
  }
  if (fw.ca_sha256) rows.push(['CA (SHA-256)', `<code>${esc(fw.ca_sha256.slice(0, 16))}…</code>`]);
  const button = (fwAction, label, cls = '', off = false) =>
    `<button class="act${cls}" ${off ? 'disabled' : ''} data-action="fw-action" data-fw="${fwAction}" data-id="${id}">${label}</button>`;
  const patched = fw.running === 'patched';
  const busy = !!job;
  // What stops a patched device from reaching this server, said without
  // unfolding anything: it is the one thing left for a person to do.
  const lost =
    patched && !fw.mqtt_connected && b && !(b.host && b.resolves_to.includes(b.host))
      ? `<p class="badge warn">${esc(b.name)} does not point at this server yet. Your router or DNS server has to answer ${esc(b.host || "this server's address")} for that name.</p>`
      : '';
  return `<div class="card">${cardHead(dev, fw.firmware ? ['firmware ' + fw.firmware] : [])}
    ${patchRow({
      key: dev.id + '_esp32fw',
      name: 'Local MQTT',
      summary: `${dev.name} trusts this server and keeps a live connection to it.`,
      side: busy
        ? `<span class="badge warn">${job.started_at ? 'Flashing' : 'Waiting for the device'}</span>${button('cancel', 'Cancel', ' ghost')}`
        : patched
          ? fw.mqtt_connected
            ? '<span class="badge ok">Active</span>'
            : '<span class="badge warn">Installed, not connected</span>'
          : rel
            ? button('flash', 'Install')
            : button('fetch', 'Fetch from PetKit'),
      note:
        lost +
        (last && !last.ok
          ? `<p class="badge warn">Last job failed: ${esc(last.detail)}</p>`
          : !rel && !busy
            ? `<p class="mut">First step: get PetKit's own firmware, which is kept here for a return to it.</p>`
            : ''),
      details: `
        <p class="sub">Local MQTT needs this device to trust a certificate this app holds the key to. That certificate is compiled into its firmware, so the whole firmware is rebuilt — PetKit's own image with that one certificate swapped — and flashed over the air. The device keeps the firmware it was running in its other partition, and falls back to it if the new one ever fails to start. PetKit's image is also kept here, and <b>Roll back</b> flashes it back the same way. Keep the device powered while it flashes.</p>
        <table class="stbl"><tbody>${rows.map(([k, val]) => `<tr><td>${esc(k)}</td><td>${val}</td></tr>`).join('')}</tbody></table>
        <div class="form-actions">
          ${rel ? button('fetch', 'Fetch again from PetKit', ' ghost', busy) : ''}
          ${patched ? button('flash', 'Flash patched again', ' ghost', !rel || busy) : ''}
          ${button('rollback', 'Roll back to stock', ' ghost', !rel || busy)}
        </div>`,
    })}
  </div>`;
}
const FW_CONFIRM = {
  flash:
    'Flash the patched firmware to this device?\n\nIt is reflashed over the air. Keep it powered until the log says done.',
  rollback:
    "Flash PetKit's stock firmware back to this device?\n\nIt is reflashed over the air. Keep it powered until the log says done.",
};
onAction('fw-action', async el => {
  const id = Number(el.dataset.id);
  const action = el.dataset.fw;
  if (FW_CONFIRM[action] && !confirm(FW_CONFIRM[action])) return;
  const lg = document.getElementById('plog_' + id + '_esp32fw');
  if (lg) lg.style.display = 'block';
  const r = await api('devices/' + id + '/firmware', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action }),
  });
  if (!r.ok) {
    toast('Error: ' + (r.error || 'failed'));
    if (lg) lg.textContent += 'ERROR: ' + (r.error || 'failed') + '\n';
  } else if (action !== 'fetch') loadPatchers();
});
onAction('apply-patch', el =>
  applyPatch(Number(el.dataset.id), el.dataset.patcher, el.dataset.name),
);
onAction('remove-patch', el =>
  removePatch(Number(el.dataset.id), el.dataset.patcher, el.dataset.name),
);
// Why each device's recorded address is not trusted, from the last status
// load; empty when it is.
const ipProblems = {};
// The address to patch at when the recorded one is not trusted: asked of the
// operator, never guessed. `undefined` = use the recorded one, `null` = cancel.
function confirmedAddress(id) {
  if (!ipProblems[id]) return undefined;
  return (
    prompt(
      'The address on record for this device is not trusted: ' +
        ipProblems[id] +
        ".\n\nA patcher installs what it downloads from the device's address. Look it up on your router and enter it to go ahead:",
    ) || null
  );
}
async function applyPatch(id, patcher, name) {
  const key = document.querySelector(`.ssh-pubkey[data-patcher="${patcher}"][data-dev="${id}"]`);
  if (key && !key.value.trim()) {
    key.closest('details').open = true;
    key.focus();
    return toast('Paste your public key first');
  }
  if (
    !confirm(
      'Install "' +
        name +
        '" on this device?\n\nThis modifies the device firmware. Make sure you understand what it does. Proceed?',
    )
  )
    return;
  const deviceIp = confirmedAddress(id);
  if (deviceIp === null) return;
  const lg = document.getElementById('plog_' + id + '_' + patcher);
  if (lg) {
    lg.style.display = 'block';
    lg.textContent = 'Starting...\n';
  }
  toast('Installing ' + name + '...');
  const r = await api('devices/' + id + '/patcher', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      patcher,
      action: 'apply',
      device_ip: deviceIp,
      pubkey: key ? key.value : '',
    }),
  });
  if (!r.ok) {
    toast('Error: ' + (r.error || 'failed'));
    if (lg) lg.textContent += 'ERROR: ' + (r.error || 'failed') + '\n';
  }
}
async function removePatch(id, patcher, name) {
  if (!confirm('Remove "' + name + '" from this device?\n\nThe device will reboot.')) return;
  const deviceIp = confirmedAddress(id);
  if (deviceIp === null) return;
  const lg = document.getElementById('plog_' + id + '_' + patcher);
  if (lg) {
    lg.style.display = 'block';
    lg.textContent = 'Removing...\n';
  }
  const r = await api('devices/' + id + '/patcher', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ patcher, action: 'remove', device_ip: deviceIp }),
  });
  if (!r.ok) {
    toast('Error: ' + (r.error || 'failed'));
  }
}

export { loadPatchers };
