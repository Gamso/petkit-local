import { api, esc, toast, relTime, copyText } from './core.js';
import { onAction, onChange, onToggle, renderSection } from './delegate.js';
import { help } from './help.js';
import { SHOW_ALL, entityTable, controlRow } from './entities.js';
import { sectionCards } from './sections.js';
import { DEVLOG_REASONS } from './log.js';
import { icon } from './icons.js';
import { parts, onRoute, go } from './route.js';
import {
  alertsHtml,
  glance,
  tiles,
  actionsCard,
  todayCard,
  cameraCard,
  loadToday,
} from './overview.js';

let DEVICES = [];
let ACCESSORIES = [];
//: The last detail payload per device, so a panel can repaint from memory
//: instead of flashing empty while a refresh is in flight.
const DEV_DETAIL = new Map();
//: Open/closed state, keyed "<deviceId>:<section>". A MAP rather than a Set
//: so that a section can also default to open — a set can only say "closed
//: unless listed". Keying by device id keeps one device's open diagnostics from
//: opening them on every other.
const DEV_OPEN = new Map();
try {
  for (const [k, v] of JSON.parse(localStorage.getItem('devOpen') || '[]')) DEV_OPEN.set(k, !!v);
} catch (_) {}

function secOpen(id, sec, dflt) {
  const k = id + ':' + sec;
  return DEV_OPEN.has(k) ? DEV_OPEN.get(k) : dflt;
}
function setSecOpen(id, sec, open) {
  DEV_OPEN.set(id + ':' + sec, !!open);
  try {
    localStorage.setItem('devOpen', JSON.stringify([...DEV_OPEN]));
  } catch (_) {}
}

// ---------------- Devices ----------------
function linkBadge(d) {
  // ONE badge, not three. This used to be a dot, an online/offline badge and a
  // separate MQTT badge, all reporting the same axis — and the middle one was
  // pure redundancy, since a device that is offline cannot be on MQTT and one
  // that is on MQTT is by definition online. What actually matters is which
  // transport a command will take, because MQTT is immediate and the heartbeat
  // queue is not.
  if (!d.online) return '<span class="badge off">offline</span>';
  return d.mqtt_connected
    ? '<span class="badge ok">MQTT</span>'
    : '<span class="badge">HTTP heartbeat</span>';
}

// ---------------- The list, and the one device it opens ----------------
// `#devices/<key>/<page>`: the key is `d<id>` for a device and `a<id>` for an
// accessory. On a wide screen the list and the device sit side by side, so with
// no key the last one looked at is shown; on a phone they are two screens, and
// no key IS the list (`.picked` in the stylesheet decides which one shows).
const keyOf = o => (o.kind === 'dev' ? 'd' + o.d.id : 'a' + o.a.petkit_id);
//: Everything listed, an accessory right after the device that relays for it.
let ORDER = [];
//: Keyed like the address: what each entry last looked like, so an unchanged one
//: is never rewritten under the pointer.
const LIST_HTML = new Map();

function selection() {
  const r = parts();
  if (r[0] && r[0] !== 'devices') return { key: '', page: '', picked: false };
  let key = r[1] || '';
  const picked = ORDER.some(o => keyOf(o) === key);
  if (!picked) {
    let last = '';
    try {
      last = localStorage.getItem('devLast') || '';
    } catch (_) {}
    key = ORDER.some(o => keyOf(o) === last) ? last : ORDER.length ? keyOf(ORDER[0]) : '';
  }
  return { key, page: (picked && r[2]) || 'overview', picked };
}

async function loadDevices() {
  const [ds, bleResp] = await Promise.all([api('devices'), api('ble')]);
  const box = document.getElementById('devPanels');
  // `/api/devices` answers a bare array, so an `{error}` is not an empty one:
  // the onboarding card below would tell someone whose devices are connected
  // and fine to go and provision one.
  if (ds.error) {
    if (box)
      box.innerHTML =
        '<div class="empty"><div class="big">⚠</div><b>Cannot load devices</b>' +
        `<p class="mut">${esc(ds.error)}</p></div>`;
    return;
  }
  DEVICES = ds;
  // An accessory is its own device here, not a row in its parent's card: in
  // Home Assistant it already is one, and a CTW3 carries 21 entities and 8
  // controls — more than a purifier. What it does NOT get is the parent's
  // machinery (counters, queue, patchers, proxy): it has no network of its
  // own, so every one of those would be a zero pretending to be a reading.
  ACCESSORIES = (bleResp && bleResp.accessories) || [];
  if (!box) return;

  if (!ds.length) {
    box.innerHTML =
      '<div class="empty"><div class="big">🐾</div><b>No devices connected yet</b>' +
      '<p class="mut">Add a PetKit device over Bluetooth, or point its <code>apiServers</code> URL at this app.</p>' +
      '<button class="act primary" data-action="goto-tab" data-tab="provision">Add a device</button></div>';
    return;
  }

  // Forget open-state for devices that no longer exist, so the stored map does
  // not grow forever across re-registrations.
  const live = new Set([
    ...ds.map(d => String(d.id)),
    ...ACCESSORIES.map(a => String(a.petkit_id)),
  ]);
  let pruned = false;
  for (const k of [...DEV_OPEN.keys()]) {
    if (!live.has(k.split(':')[0])) {
      DEV_OPEN.delete(k);
      pruned = true;
    }
  }
  if (pruned) {
    try {
      localStorage.setItem('devOpen', JSON.stringify([...DEV_OPEN]));
    } catch (_) {}
  }

  // Each accessory follows the device that relays for it, so the relationship
  // reads out of the order rather than out of nesting.
  ORDER = [];
  for (const d of ds) {
    ORDER.push({ kind: 'dev', d });
    for (const a of ACCESSORIES.filter(a => a.link_with === d.id))
      ORDER.push({ kind: 'ble', a, child: true });
  }
  for (const a of ACCESSORIES.filter(a => !ds.some(d => d.id === a.link_with)))
    ORDER.push({ kind: 'ble', a });

  paintList(box);
  showDevice();
  // The list says how each device is doing, which only its detail knows.
  for (const d of ds) if (!DEV_DETAIL.has(d.id)) scheduleDetail(d.id);
}

function paintList(box) {
  const rendered = [...box.querySelectorAll('.dev-item')].map(p => p.dataset.key);
  if (!rendered.length || rendered.join(',') !== ORDER.map(keyOf).join(',')) {
    LIST_HTML.clear();
    box.innerHTML = `<nav class="devlist" aria-label="Devices">${ORDER.map(
      o =>
        `<a class="dev-item${o.child ? ' child' : ''}" href="#devices/${esc(keyOf(o))}" data-key="${esc(keyOf(o))}"></a>`,
    ).join('')}<a class="dev-add" href="#provision">${icon('plus')}Add a device</a></nav>
      <div class="devview"></div>`;
  }
  const { key } = selection();
  for (const o of ORDER) {
    const el = box.querySelector('.dev-item[data-key="' + CSS.escape(keyOf(o)) + '"]');
    if (!el) continue;
    const html = listItem(o);
    if (LIST_HTML.get(keyOf(o)) !== html) {
      el.innerHTML = html;
      LIST_HTML.set(keyOf(o), html);
    }
    el.classList.toggle('on', keyOf(o) === key);
    if (keyOf(o) === key) el.setAttribute('aria-current', 'page');
    else el.removeAttribute('aria-current');
  }
}

function listItem(o) {
  const name = o.kind === 'dev' ? o.d.name : o.a.name;
  const online = o.kind === 'dev' ? o.d.online : o.a.parent_online;
  // `online` from the list, which is newer than the detail kept in memory.
  const g =
    o.kind === 'dev'
      ? glance({ ...(DEV_DETAIL.get(o.d.id) || {}), ...o.d, entities: detailEntities(o.d.id) })
      : online
        ? glance({ entities: o.a.entities || [] })
        : { text: 'Its relay is offline', warn: true };
  const cls = !online ? 'off' : g.warn ? 'warn' : 'on';
  return `<span class="dot ${cls}"></span><span><b>${esc(name)}</b><small class="${g.warn ? 'warn' : ''}">${g.html || esc(g.text)}</small></span>`;
}
const detailEntities = id => (DEV_DETAIL.get(id) || {}).entities || [];

//: The pages of each kind of panel. A page nothing would be on is not offered.
const DEV_PAGES = [
  ['overview', 'Overview'],
  ['settings', 'Settings'],
  ['schedule', 'Schedule'],
  ['camera', 'Camera'],
  ['advanced', 'Advanced'],
];
const ACC_PAGES = [
  ['overview', 'Overview'],
  ['settings', 'Settings'],
  ['advanced', 'Advanced'],
];
const pagesOf = o =>
  o.kind === 'ble'
    ? ACC_PAGES
    : DEV_PAGES.filter(
        ([p]) =>
          (p !== 'camera' || o.d.is_camera) &&
          (p !== 'schedule' ||
            o.d.is_feeder ||
            !DEV_DETAIL.has(o.d.id) ||
            detailEntities(o.d.id).some(e => ENTITY_SECTION[e.component] === 'schedules') ||
            (DEV_DETAIL.get(o.d.id).schedules || []).length),
      );

// Draws the selected device, or only what changed in it.
function showDevice() {
  const box = document.getElementById('devPanels');
  const view = box && box.querySelector('.devview');
  if (!view) return;
  const { key, page, picked } = selection();
  box.classList.toggle('picked', picked);
  const o = ORDER.find(x => keyOf(x) === key);
  if (!o) return;
  if (picked) {
    try {
      localStorage.setItem('devLast', key);
    } catch (_) {}
  }
  let panel = view.querySelector('.devpanel');
  if (!panel || panel.dataset.key !== key) {
    const id = o.kind === 'dev' ? o.d.id : o.a.petkit_id;
    view.innerHTML = `<div class="devpanel${o.kind === 'ble' ? ' accpanel' : ''}" data-key="${esc(key)}" data-id="${esc(id)}"><a class="back" href="#devices">${icon('back')}Devices</a><div class="dh"></div><nav class="subnav" aria-label="Pages"></nav><div class="devbody"><p class="mut">Loading…</p></div></div>`;
    panel = view.querySelector('.devpanel');
  }
  const pages = pagesOf(o);
  const shown = pages.some(([p]) => p === page) ? page : 'overview';
  panel.dataset.page = shown;
  setHtml(panel.querySelector('.dh'), o.kind === 'dev' ? panelSummary(o.d) : accSummary(o.a));
  setHtml(
    panel.querySelector('.subnav'),
    pages
      .map(
        ([p, label]) =>
          `<a href="#devices/${esc(key)}/${p}" ${p === shown ? 'class="on" aria-current="page"' : ''}>${label}</a>`,
      )
      .join(''),
  );
  if (o.kind === 'dev') {
    if (DEV_DETAIL.has(o.d.id)) paintPanelBody(o.d.id);
    scheduleDetailIfOld(o.d.id);
    if (shown === 'overview') loadToday(o.d.id).then(() => paintPanelBody(o.d.id));
  } else {
    // No lazy detail fetch: /api/ble already carries the whole accessory,
    // entities and resolved values included. Not under an open edit form: the
    // hub repaints this on every event, and that would empty what is being
    // typed — unless the page asked for is another one.
    const body = panel.querySelector('.devbody');
    if (body.dataset.page === shown && panel.querySelector('.ble-edit[open]')) return;
    paintBody(body, shown, accBody(o.a, shown));
  }
}
onRoute(([tab]) => {
  if (tab && tab !== 'devices') return;
  const box = document.getElementById('devPanels');
  if (box && box.querySelector('.devlist')) {
    paintList(box);
    showDevice();
  }
});

/** Assign only on change: rewriting equal markup still closes what is open. */
function setHtml(el, html) {
  if (el._html === html) return;
  el.innerHTML = html;
  el._html = html;
}

// Never redraw under someone typing: with a refresh every few seconds, a repaint
// would silently wipe a half-typed command or schedule. A pressed button or
// switch keeps the focus too, but there is nothing in it to lose, so the page is
// drawn and the focus given back.
function paintBody(body, page, html) {
  const turned = body.dataset.page !== page;
  const at = document.activeElement;
  const inside = body.contains(at) ? at : null;
  if (!turned && inside && inside.matches('input:not([type=checkbox]),select,textarea')) return;
  if (!turned && body._html === html) return;
  const again =
    inside &&
    ['action', 'change', 'key', 'cap', 'sec']
      .filter(k => inside.dataset[k])
      .map(k => `[data-${k}="${CSS.escape(inside.dataset[k])}"]`)
      .join('');
  body.innerHTML = html;
  body._html = html;
  body.dataset.page = page;
  if (again) {
    const el = body.querySelector(again);
    if (el) el.focus({ preventScroll: true });
  }
  // Sections that fill themselves: open ones have to be filled again.
  body.querySelectorAll('details[open][data-sec]').forEach(fillSection);
}

const devPanel = id =>
  document.querySelector('.devpanel:not(.accpanel)[data-id="' + CSS.escape(String(id)) + '"]');

// The stream addresses are the one thing on this page you paste somewhere else,
// and they are too long to select by hand in a scrolling <code>.
onAction('copy-url', el => {
  copyText(el.dataset.url || '');
  toast('Copied');
});

// Whether PetKit has a newer firmware. Asked only on the button: nothing here
// contacts PetKit by itself, so the answer shown is as old as it says.
// The question under way is drawn from here, not written on the button: a page
// whose markup has not changed is not drawn again, and would keep it.
const FW_ASKING = new Set();
function firmwareCheck(d) {
  return firmwareCard(d, {
    key: 'd' + d.id,
    warning:
      'petkit-local does not install it. An official update can remove the patches applied to this device, or stop it from talking to petkit-local.',
    title: "Asks PetKit once, in this device's name. Nothing is installed.",
    note: d.firmware_check_waiting
      ? `petkit-local first has to hear how this device describes itself when it looks for an update. It does that each time it starts: ${(d.actions || []).some(a => a.key === 'reboot') ? 'press <b>Restart</b> at the top of this page' : 'unplug it and plug it back in'}, then check a minute later. Without a restart it can take some hours.`
      : '',
  });
}
// A fountain has no identity of its own at PetKit: the owner's account asks.
function accFirmwareCheck(a) {
  if (!a.firmware_check_supported) return '';
  return firmwareCard(a, {
    key: 'a' + a.petkit_id,
    warning:
      'petkit-local does not install it. A new firmware can change how the fountain talks over Bluetooth, and petkit-local may then no longer read it.',
    title: 'Asks PetKit once, with your PetKit account. Nothing is installed.',
    note: 'PetKit answers this only to an account: set yours in <a href="#setup/cloud">Settings</a>. A check can sign you out of PetKit’s own app.',
  });
}
function firmwareCard(d, { key, warning, title, note }) {
  const asking = FW_ASKING.has(key);
  const c = d.firmware_check;
  const has = d.firmware
    ? `This device runs <b>${esc(d.firmware)}</b>.`
    : 'This device has not said which version it runs.';
  const said = !c
    ? `${has} Nobody has asked PetKit for its latest yet.`
    : {
        update: `<span class="badge warn">Update available</span> PetKit has <b>${esc(c.version)}</b>. ${has}`,
        current: `<span class="badge ok">Up to date</span> PetKit has nothing newer than <b>${esc(c.version)}</b>.`,
        older: `<span class="badge ok">Up to date</span> PetKit lists <b>${esc(c.version)}</b>, which is older. ${has}`,
        different: `PetKit lists <b>${esc(c.version)}</b>. ${has} Which one is newer cannot be told from the numbers.`,
      }[c.status];
  return `<div class="card" id="fwcheck-${esc(key)}"><h3>Firmware updates</h3>
    <p style="margin:0">${said}${c ? ` <span class="mut">Checked ${esc(relTime(c.checked_at))}.</span>` : ''}</p>
    ${c && c.status === 'update' ? `<p class="sub" style="margin:8px 0 0">${warning}</p>` : ''}
    ${note ? `<p class="sub" style="margin:8px 0 0">${note}</p>` : ''}
    <div style="margin-top:10px"><button class="act" data-action="firmware-check" data-key="${esc(key)}" ${asking ? 'disabled' : ''} title="${esc(title)}">${asking ? 'Asking PetKit…' : icon('refresh') + 'Check for updates'}</button></div></div>`;
}
onAction('firmware-check', async el => {
  const key = el.dataset.key;
  const id = Number(key.slice(1));
  const paired = key[0] === 'a';
  if (FW_ASKING.has(key)) return;
  FW_ASKING.add(key);
  showDevice();
  const r = await api((paired ? 'ble/' : 'devices/') + id + '/firmware/check', { method: 'POST' });
  FW_ASKING.delete(key);
  // Looked up after the wait: a refresh may have replaced it meanwhile.
  const d = paired ? ACCESSORIES.find(a => a.petkit_id === id) : DEV_DETAIL.get(id);
  // Not a failure: the device has yet to say how it describes itself.
  const waiting = !r.ok && d && d.firmware_check_waiting;
  if (r.ok && d) Object.assign(d, { firmware_check: r.check, firmware_check_waiting: false });
  showDevice();
  toast(r.ok ? 'PetKit answered' : (waiting ? '' : 'Error: ') + (r.error || '?'));
});
onAction('ble-read-now', async el => {
  const r = await api('ble/' + el.dataset.id + '/poll', { method: 'POST' });
  toast(
    r && r.ok
      ? r.via === 'bluetooth'
        ? 'Reading it over Bluetooth, up to two minutes'
        : 'Asked the relay for a reading'
      : 'Error: ' + ((r && r.error) || '?'),
  );
  loadDevices();
});
// Two clocks, not one, because they fail differently: never heard is the
// pairing (scan type, MAC, relay list), heard but never read is what happens
// once the link is up — a fountain that answers its parent and has not
// reported yet is the case that used to look exactly like one never paired.
//
// A K3 has only the second: it sends no frame of its own, and its reading is
// whatever its parent's last state report carried.
function accClocks(a) {
  if (a.reports_via_parent) return 'last reading ' + relTime(a.last_seen) + ' (via its parent)';
  const heard = a.last_heard ? 'heard ' + relTime(a.last_heard) : 'never heard';
  return heard + ' · last reading ' + relTime(a.last_seen);
}

// "Read now" asks the parent to open a Bluetooth session, which is meaningless
// for a K3: it is in no relay list, and its battery and liquid already arrive
// inside the parent's own state report, over either transport.
//
// For everything else the session is a `thing/service/*` publish, which exists
// only over MQTT. A parent on HTTP cannot be asked at all, so instead of
// buttons that fail with a banner (issue #99) the row says why — and, where
// the ESP32 firmware job can put that parent on the local broker, points at
// it. The row is rebuilt on every hub event, the parent's MQTT connect and
// disconnect included, so the actions come back on their own.
function accActions(a, actions) {
  if (a.reports_via_parent)
    return `<div class="card"><h3>Actions</h3><p class="mut" style="margin:0">Nothing to read on its own: a ${esc(a.name)} reports inside ${esc(a.parent_name || 'its parent')}’s state, on the parent’s schedule.</p></div>`;
  if (!a.reachable)
    return `<div class="card notice stop"><b>Cannot be read or set right now.</b>
    <p class="sub" style="margin:6px 0 0">${esc(a.unreachable_reason)}.${
      a.parent_firmware_job
        ? ` The ESP32 firmware job on the <a data-action="goto-tab" data-tab="patchers">Patches</a> page is what puts a ${esc(a.parent_name)} on the local broker.`
        : ''
    } Its values below are the last ones it reported.</p></div>`;
  // Read now is about the relay rather than the accessory, and is beside its
  // name (`accSummary`). These are the accessory's own.
  if (!actions.length) return '';
  return `<div class="card"><h3>Actions${help(
    'A filter reset carries no settings, so it is the one write that works before the accessory has ever reported.',
  )}</h3>
    <div>${actions
      .map(
        e =>
          `<button class="act" data-action="press-entity" data-id="${esc(a.petkit_id)}" data-key="${esc(e.key)}" data-kind="ble" data-name="${esc(e.name)}">${esc(e.name)}</button>`,
      )
      .join('')}</div></div>`;
}

// `linkBadge`'s two answers — MQTT or HTTP heartbeat — are both untrue of an
// accessory: it has no session of its own and no heartbeat queue to fall back
// to. Everything reaches it over Bluetooth, through whoever relays for it.
// Offline still wins, because without that parent on the network the accessory
// is not merely idle, it is unaddressable.
function accSummary(a) {
  return `<div class="grow"><h2>${esc(a.name)}</h2>
    <div class="mut">${a.parent_online ? '<span class="badge ble">Bluetooth</span>' : '<span class="badge off">offline</span>'}
    ${a.parent_online && !a.reachable ? `<span class="badge warn" title="${esc(a.unreachable_reason)}">parent on HTTP</span>` : ''}
    ${a.parent_name ? `relayed by ${esc(a.parent_name)}` : '<span class="badge bad">no parent</span>'} · ${esc(accClocks(a))}</div></div>
    ${(a.reachable || a.direct) && !a.reports_via_parent ? `<button class="act" data-action="ble-read-now" data-id="${esc(a.petkit_id)}" title="The accessory only speaks when its relay opens a Bluetooth session to it; otherwise that happens on a timer.">${icon('refresh')}Read now</button>` : ''}
    <button class="act" data-action="ble-edit-open" data-id="${esc(a.petkit_id)}">${icon('edit')}Edit</button>`;
}
// Edit is a section of the Settings page; the button beside the name opens it.
onAction('ble-edit-open', el => {
  setSecOpen(el.dataset.id, 'edit', true);
  go('devices', 'a' + el.dataset.id, 'settings');
  showDevice();
  const box = document.querySelector('.ble-edit');
  if (box) {
    box.open = true;
    box.scrollIntoView({ block: 'center' });
  }
});

function accBody(a, page) {
  const ents = a.entities || [];
  const sensors = ents.filter(e => e.component === 'sensor' || e.component === 'binary_sensor');
  const controls = ents.filter(e => ['switch', 'number', 'select'].includes(e.component));
  const actions = ents.filter(e => e.component === 'button');
  // A number is a duration somebody sets once; the rest is used every day.
  const daily = controls.filter(e => e.component !== 'number');
  const tuning = controls.filter(e => e.component === 'number');
  const card = (title, list, note) =>
    list.length
      ? `<div class="card"><h3>${title}</h3><fieldset ${a.reachable ? '' : 'disabled'}><div class="ctrls">${list
          .map(e => controlRow(a.petkit_id, e, 'ble'))
          .join('')}</div></fieldset>${note}</div>`
      : '';
  if (page === 'settings')
    return `<fieldset ${a.reachable ? '' : 'disabled'}>${sectionCards(tuning, { id: a.petkit_id }, 'ble')}</fieldset>
    ${
      tuning.length
        ? '<p class="sub">Settings travel as one block, so a change needs a reading first — before the accessory has reported, a write is refused rather than guessed at.</p>'
        : ''
    }
    ${accDirect(a)}
    ${a.modelInfo ? modelCard(a.modelInfo, a.petkit_id, 'ble') : ''}
    ${accEdit(a)}`;
  if (page === 'advanced')
    return `<div class="card"><div class="meta">
      <div><div class="m-k">Bluetooth address</div><div class="m-v"><code>${esc(a.mac)}</code></div></div>
      <div><div class="m-k">Relayed by</div><div class="m-v">${a.parent_name ? esc(a.parent_name) + ' #' + esc(a.link_with) : '—'}</div></div>
      <div><div class="m-k">Model</div><div class="m-v">${esc(a.ble_type.toUpperCase())} #${esc(a.petkit_id)}</div></div>
      <div><div class="m-k">Serial</div><div class="m-v">${esc(a.serial_number || '—')}</div></div>
      <div><div class="m-k">Firmware</div><div class="m-v">${esc(a.firmware || (a.ble_type === 'ctw3' ? 'read when its drinks are synced' : '—'))}</div></div>
      <div><div class="m-k">Last heard</div><div class="m-v">${a.reports_via_parent ? 'through its parent' : esc(relTime(a.last_heard))}</div></div>
      <div><div class="m-k">Last reading</div><div class="m-v">${esc(relTime(a.last_seen))}</div></div>
      <div><div class="m-k">Poll interval</div><div class="m-v">${esc(a.poll_every)}s</div></div>
      <div><div class="m-k">Scan type</div><div class="m-v">${esc(a.wire_entry ? a.wire_entry.type : '—')}</div></div>
    </div></div>
    ${accFirmwareCheck(a)}
    <div class="card"><h3>State</h3>${
      sensors.length
        ? entityTable({ id: a.petkit_id, entities: ents }, sensors)
        : '<p class="mut" style="margin:0">Nothing reported yet.</p>'
    }
    <details class="adv"><summary>Raw parsed state JSON</summary><pre>${esc(JSON.stringify(a.state, null, 2))}</pre></details></div>`;
  return `${alertsHtml({ entities: ents })}
  ${
    a.scan_type_is_guessed
      ? `<div class="card notice"><b>The scan type for this model is a guess.</b>
    <p class="sub" style="margin:6px 0 0">Nobody has captured what a real ${esc(a.ble_type.toUpperCase())} pairing carries, so
    <code>${esc(a.wire_entry ? a.wire_entry.type : '?')}</code> is borrowed from its product line. If this accessory never reports,
    that number is the first thing to change — press <b>Edit</b>, set another <b>Scan type</b>,
    and please say which value worked.</p></div>`
      : ''
  }
  ${tiles(ents)}
  ${
    sensors.length || a.reports_via_parent
      ? ''
      : '<div class="card"><p class="mut" style="margin:0">Nothing reported yet. An accessory only speaks when its parent is asked to open a Bluetooth session to it.</p></div>'
  }
  ${card('Controls', daily, '')}
  ${accActions(a, actions)}`;
}

// The server's own Bluetooth, for a fountain whose drinks no relay passes on.
// Below the switch, how the last reading went: the first failure is usually
// the host's Bluetooth not being shared, and this is where it says so.
function accDirect(a) {
  if (!a.direct_supported) return '';
  const s = a.direct_status;
  const said = !s
    ? ''
    : s.pending
      ? 'Reading it now…'
      : s.error
        ? 'Not read ' + relTime(s.tried_at) + ': ' + s.error
        : s.ok_at
          ? 'Read ' + relTime(s.ok_at)
          : 'Waiting for its first reading';
  return `<div class="card"><h3>Server Bluetooth${help(
    'Reads its drinks, status and firmware with the Bluetooth of the machine running petkit-local, which has to be in range. The phone app then asks petkit-local to sync instead of connecting by itself. Turning it on asks PetKit once for the pairing secret, if none is held. In a container, the host has to share its Bluetooth service: see the documentation.',
  )}</h3>
    <div class="ctrls"><label class="ctrl"><span>Read its drinks from this server</span>
      <span class="sw"><input type="checkbox" ${a.direct ? 'checked' : ''} data-change="ble-direct" data-id="${esc(a.petkit_id)}"><span class="sl"></span></span></label></div>
    ${said ? `<p class="sub" style="margin:8px 0 0">${esc(said)}</p>` : ''}</div>`;
}
onChange('ble-direct', async el => {
  const r = await api('ble/' + encodeURIComponent(el.dataset.id), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ direct: el.checked }),
  });
  const error = (r && (r.error || r.secret_error)) || '';
  toast(error ? 'Error: ' + error : 'Saved');
  loadDevices();
});

// The pairing, open to correction. Its model and its number are not here: they
// are what its Home Assistant entities are made of, so they take a new pairing.
// A K3 has no relay session, hence neither a pace nor a scan type.
function accEdit(a) {
  const parents = DEVICES.filter(d => !a.reports_via_parent || d.is_litter || d.id === a.link_with);
  return `<div class="card"><details class="adv ble-edit" data-toggle="dev-sec" data-id="${esc(a.petkit_id)}" data-sec="edit" ${secOpen(a.petkit_id, 'edit', false) ? 'open' : ''}><summary>Edit the pairing</summary>
    <div class="row" style="margin-top:8px">
      <div class="col"><label class="mut">Relayed by</label><select class="ble-parent">${
        a.parent_name ? '' : '<option value="0">no parent</option>'
      }${parents
        .map(
          d =>
            `<option value="${esc(d.id)}" ${d.id === a.link_with ? 'selected' : ''}>${esc(d.name)} #${esc(d.id)}</option>`,
        )
        .join('')}</select></div>
      <div class="col"><label class="mut">Bluetooth address (MAC)</label><input class="ble-mac" value="${esc(a.mac)}"></div>
    </div>
    <div class="row" style="margin-top:8px">
      <div class="col"><label class="mut">Pairing secret</label><input class="ble-secret" placeholder="leave blank to keep it"></div>
      <div class="col"><label class="mut">Serial or label</label><input class="ble-sn" value="${esc(a.serial_number || '')}"></div>
    </div>
    ${
      a.reports_via_parent
        ? ''
        : `<div class="row" style="margin-top:8px">
      <div class="col"><label class="mut">Poll interval (s)</label><input class="ble-poll" value="${esc(a.poll_seconds || '')}" placeholder="1800"></div>
      <div class="col"><label class="mut">Scan type</label><input class="ble-scan-type" value="${esc(a.scan_type || '')}" placeholder="default"></div>
    </div>`
    }
    <div style="margin-top:10px"><button class="act" data-action="ble-save" data-id="${esc(a.petkit_id)}">Save</button><button class="act" data-action="ble-edit-cancel">Cancel</button></div>
  </details></div>`;
}
// Closed first, or the repaint that shows the saved values would be held back.
function closeAccEdit(el) {
  const box = el.closest('.ble-edit');
  setSecOpen(box.dataset.id, 'edit', false);
  box.open = false;
  loadDevices();
}
onAction('ble-edit-cancel', closeAccEdit);
onAction('ble-save', async el => {
  const box = el.closest('.ble-edit');
  const field = c => box.querySelector('.' + c);
  const body = {
    link_with: Number(field('ble-parent').value),
    mac: field('ble-mac').value,
    secret: field('ble-secret').value,
    serial_number: field('ble-sn').value,
  };
  if (!body.link_with) delete body.link_with;
  // A blank box is the default, sent as 0. Anything that is not a number
  // becomes null, which the server refuses with a reason.
  if (field('ble-poll')) body.poll_seconds = Number(field('ble-poll').value);
  if (field('ble-scan-type')) body.scan_type = Number(field('ble-scan-type').value);
  const r = await api('ble/' + encodeURIComponent(el.dataset.id), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (r.error) return toast('Error: ' + r.error);
  toast('Saved');
  closeAccEdit(el);
});

function panelSummary(d) {
  const reboot = ((DEV_DETAIL.get(d.id) || {}).actions || []).find(x => x.key === 'reboot');
  return `<div class="grow"><h2>${esc(d.name)}</h2>
    <div class="mut">${linkBadge(d)} Last message ${esc(relTime(lastHeard(d)))}${d.queue ? ` · ${esc(d.queue)} command${d.queue > 1 ? 's' : ''} waiting` : ''}</div></div>
    ${reboot ? `<button class="act" data-action="send-action" data-id="${esc(d.id)}" data-key="reboot" data-destructive="1" data-name="${esc(reboot.name)}">${icon('refresh')}${esc(reboot.name)}</button>` : ''}`;
}
// Any transport: a device on MQTT stops sending the HTTP heartbeat, so "last
// heartbeat: never" is what its healthiest state looks like.
const lastHeard = d => Math.max(d.last_seen || 0, d.last_heartbeat || 0, d.last_mqtt || 0);

function fillSection(el) {
  if (el.dataset.sec === 'sounds') loadSounds(el.dataset.id);
  if (el.dataset.sec === 'deferred') loadDeferred(el.dataset.id);
}
onToggle('dev-sec', el => {
  setSecOpen(Number(el.dataset.id), el.dataset.sec, el.open);
  if (el.open) fillSection(el);
});

// One request per device: the sidecars the detail view needs are folded into
// `api_device_detail` server-side. They used to be three extra round trips,
// which with a panel per device refreshing on every tick was four times the
// traffic for data that changes only when the user changes it.
async function fetchDeviceDetail(id) {
  return api('devices/' + id);
}

function paintPanelBody(id) {
  const panel = devPanel(id);
  const d = DEV_DETAIL.get(id);
  if (!panel || !d) return;
  const page = panel.dataset.page || 'overview';
  paintBody(panel.querySelector('.devbody'), page, renderPanelBody(d, page));
}

// The device echoes back which mugshots it actually holds, as the
// `discernPic` array of face ids in its state report. That readback is the one
// proof a dev_discern_pic payload was accepted: ids it does not recognise mean
// it is still matching against photos cached from PetKit's cloud.
function facesOnDevice(d, ourFaceIds) {
  const cached = (d.state || {}).discernPic;
  if (!Array.isArray(cached)) return '';
  if (!cached.length)
    return `<p class="sub">No mugshots cached on the device yet. It is asked to fetch them as
      soon as they change; restarting it does the same.</p>`;
  // Comparing against our own ids is the whole value of this readback: matching
  // ids prove the device took OUR mugshots, foreign ones say it is still
  // matching against PetKit's — which is exactly what proxy mode serves it.
  const ours = ourFaceIds || [];
  const foreign = cached.filter(id => !ours.includes(id));
  let verdict = '';
  if (ours.length && !foreign.length) {
    verdict = ' — yours, so the device is matching against your mugshots.';
  } else if (ours.length) {
    verdict = ` — <b>not yours</b>. It is still using photos from PetKit's cloud, which is what
      proxy mode hands it. Turn proxy off and reboot the device to switch it to your
      ${ours.length} mugshot${ours.length === 1 ? '' : 's'}.`;
  }
  return `<p class="sub">Cached on device: ${cached.length} mugshot${
    cached.length === 1 ? '' : 's'
  } <code>${esc(cached.join(', '))}</code>${verdict}</p>`;
}

const CAP_LABELS = {
  fullVideo: 'Recordings',
  eventImage: 'Snapshots',
  highLight: 'Highlights',
  dynamicVideo: 'Motion Clips',
};
function capRow(id, ct, on) {
  return `<label class="ctrl"><span>${esc(CAP_LABELS[ct] || ct)}</span>
    <span class="sw"><input type="checkbox" ${on ? 'checked' : ''} data-change="set-capability" data-id="${esc(id)}" data-cap="${esc(ct)}"><span class="sl"></span></span></label>`;
}
onChange('set-capability', el => setCapability(Number(el.dataset.id), el.dataset.cap, el.checked));
async function setCapability(id, ct, on) {
  const r = await api('devices/' + id + '/capabilities', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ [ct]: on }),
  });
  toast(r.ok ? 'Saved' : 'Error: ' + (r.error || 'failed'));
}
onAction('ble-pair', async el => {
  const box = el.closest('details');
  const val = c => (box.querySelector('.' + c) || {}).value || '';
  const r = await api('ble', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ble_type: val('ble-type'),
      petkit_id: Number(val('ble-id')) || 0,
      mac: val('ble-mac'),
      secret: val('ble-secret'),
      poll_seconds: Number(val('ble-poll')) || 0,
      serial_number: val('ble-sn'),
      scan_type: Number(val('ble-scan-type')) || 0,
      link_with: Number(el.dataset.id),
    }),
  });
  if (r.error) return toast('Error: ' + r.error);
  toast('Paired — the device picks it up on its next poll');
  loadDevices();
});

onAction('ble-cloud-import', async el => {
  el.disabled = true;
  toast('Asking PetKit…');
  const r = await api('ble/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ device_id: Number(el.dataset.id) }),
  });
  el.disabled = false;
  if (r.error) return toast('Error: ' + r.error);
  // Every refusal is named rather than swallowed: an import that quietly
  // covers four of five accessories is worse than one that says so.
  const refused = (r.results || []).filter(
    x => !['imported', 'updated', 'unchanged'].includes(x.outcome),
  );
  toast(
    (r.imported
      ? `Imported ${r.imported} accessor${r.imported === 1 ? 'y' : 'ies'}`
      : 'Nothing new to import') +
      (refused.length
        ? ` — ${refused.length} skipped: ${refused.map(x => x.outcome).join('; ')}`
        : ''),
  );
  loadDevices();
});

onAction('delete-device', async el => {
  if (
    !confirm(
      `Delete ${el.dataset.name}?\n\nThis removes the device from the registry and all its Home Assistant entities. Events and media are kept.`,
    )
  )
    return;
  const r = await api('devices/' + encodeURIComponent(el.dataset.id), { method: 'DELETE' });
  toast(r.ok ? 'Device removed' : 'Error: ' + (r.error || 'failed'));
  loadDevices();
});

// --- deferred feeds ---

async function loadDeferred(deviceId) {
  const el = document.getElementById('deferred-' + deviceId);
  if (!el) return;
  const r = await api('devices/' + encodeURIComponent(deviceId) + '/deferred-feed');
  const items = r.deferred || [];
  if (!items.length) {
    el.innerHTML = '<p class="sub">No scheduled feeds.</p>';
    return;
  }
  el.innerHTML = items
    .map(d => {
      const dt = new Date(d.fire_at * 1000);
      const when =
        dt.toLocaleDateString() +
        ' ' +
        dt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      return `<div class="row" style="align-items:center;gap:8px;margin:4px 0">
      <span style="flex:1">${esc(when)} — H1: ${esc(d.a1)}, H2: ${esc(d.a2)}</span>
      <button class="act mini-ex danger" data-action="delete-deferred" data-id="${esc(String(deviceId))}" data-fid="${esc(d.id)}">Delete</button>
    </div>`;
    })
    .join('');
}

onAction('add-deferred', async el => {
  const form = document.getElementById('deferred-form-' + el.dataset.id);
  if (!form) return;
  const date = form.querySelector('[data-field="date"]').value;
  const time = form.querySelector('[data-field="time"]').value;
  const a1 = parseInt(form.querySelector('[data-field="a1"]').value) || 0;
  const a2 = parseInt(form.querySelector('[data-field="a2"]').value) || 0;
  if (!date || !time) {
    toast('Pick a date and time');
    return;
  }
  const r = await api('devices/' + encodeURIComponent(el.dataset.id) + '/deferred-feed', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ date, time, a1, a2 }),
  });
  toast(r.ok ? 'Feed scheduled' : 'Error: ' + (r.error || 'failed'));
  loadDeferred(el.dataset.id);
});

onAction('delete-deferred', async el => {
  const r = await api(
    'devices/' +
      encodeURIComponent(el.dataset.id) +
      '/deferred-feed/' +
      encodeURIComponent(el.dataset.fid),
    { method: 'DELETE' },
  );
  toast(r.ok ? 'Removed' : 'Error: ' + (r.error || 'failed'));
  loadDeferred(el.dataset.id);
});

// --- custom sounds ---

async function loadSounds(deviceId) {
  const el = document.getElementById('sounds-' + deviceId);
  if (!el) return;
  const r = await api('devices/' + encodeURIComponent(deviceId) + '/sounds');
  const sounds = r.sounds || [];
  if (!sounds.length) {
    el.innerHTML = '<p class="sub">No custom sounds uploaded.</p>';
    return;
  }
  el.innerHTML = sounds
    .map(
      s =>
        `<div class="row" style="align-items:center;gap:8px;margin:4px 0">
      <span style="flex:1">${esc(s.name || 'Sound ' + s.id)} <span class="sub">(${(s.size / 1024).toFixed(0)} KB)</span></span>
      <button class="act mini-ex" data-action="play-sound" data-id="${esc(String(deviceId))}" data-sid="${s.id}">Play</button>
      <button class="act mini-ex" data-action="select-sound" data-id="${esc(String(deviceId))}" data-sid="${s.id}">Select</button>
      <button class="act mini-ex danger" data-action="delete-sound" data-id="${esc(String(deviceId))}" data-sid="${s.id}">Delete</button>
    </div>`,
    )
    .join('');
}

document.addEventListener('change', async e => {
  const el = e.target;
  if (!el.dataset || el.dataset.action !== 'upload-sound') return;
  const file = el.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file);
  const r = await api('devices/' + encodeURIComponent(el.dataset.id) + '/sounds', {
    method: 'POST',
    body: fd,
  });
  toast(r.ok ? 'Uploaded' : 'Error: ' + (r.error || 'failed'));
  el.value = '';
  loadSounds(el.dataset.id);
});

onAction('play-sound', async el => {
  const r = await api(
    'devices/' + encodeURIComponent(el.dataset.id) + '/sounds/' + el.dataset.sid + '/play',
    { method: 'POST' },
  );
  toast(r.ok ? 'Playing' : 'Error: ' + (r.error || 'failed'));
});

onAction('select-sound', async el => {
  const r = await api(
    'devices/' + encodeURIComponent(el.dataset.id) + '/sounds/' + el.dataset.sid + '/select',
    { method: 'POST' },
  );
  toast(r.ok ? 'Selected' : 'Error: ' + (r.error || 'failed'));
});

onAction('delete-sound', async el => {
  if (!confirm('Delete this sound?')) return;
  const r = await api(
    'devices/' + encodeURIComponent(el.dataset.id) + '/sounds/' + el.dataset.sid,
    { method: 'DELETE' },
  );
  toast(r.ok ? 'Deleted' : 'Error: ' + (r.error || 'failed'));
  loadSounds(el.dataset.id);
});

onAction('ble-unpair', async el => {
  if (
    !confirm(
      `Unpair the ${el.dataset.name}?\n\nIts Home Assistant entities stay until you delete the device there.`,
    )
  )
    return;
  const r = await api('ble/' + encodeURIComponent(el.dataset.id), { method: 'DELETE' });
  toast(r.ok ? 'Unpaired' : 'Error: ' + (r.error || 'failed'));
  loadDevices();
});

// An empty box means "no override", which is a real value here and not a
// missing one — it hands the device back to whatever it reported for itself.
onAction('set-timezone', el => {
  const box = el.closest('.ctrl').querySelector('[data-input="tz-offset"]');
  const raw = (box.value || '').trim();
  setTimezone(Number(el.dataset.id), raw === '' ? null : Number(raw));
});
async function setTimezone(id, offset) {
  const r = await api('devices/' + id + '/timezone', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ timezone: offset }),
  });
  if (!r.ok) return toast('Error: ' + (r.error || 'failed'));
  // "Sent" is not "visible": the device applies it at once but only echoes it
  // back on its next property post, which arrives on its own schedule.
  toast(r.delivered === 'mqtt' ? 'Sent to the device' : 'Saved — applies on its next check-in');
  loadDevices();
}

// "Automatic" is the empty value: it drops the owner's choice and hands the
// name back to whatever was learned, or to the codename's own name. A
// Bluetooth accessory (`data-kind="ble"`) has its own endpoint and the same body.
onChange('set-model', el =>
  setModel(
    Number(el.dataset.id),
    el.value === '' ? null : Number(el.value),
    el.dataset.kind === 'ble',
  ),
);
async function setModel(id, generation, ble) {
  const r = await api((ble ? 'ble/' : 'devices/') + id + '/model', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ generation }),
  });
  toast(r.ok ? 'Model: ' + r.name : 'Error: ' + (r.error || 'failed'));
  loadDevices();
}

// What the select's "Automatic" would resolve to, and where that comes from.
const MODEL_SOURCES = {
  typeCode: "PetKit's typeCode (proxy mode)",
  hardware: "the device's own report",
};
// The accessory's help says why its generation is never learned: nothing on
// the wire tells a CTW3's two generations apart (`utils/const.py`).
const MODEL_HELP = {
  dev: "PetKit sells several generations under one codename — a Pura Max 2 is still a t4 — and the device never says which. It is learned from PetKit's own reply in proxy mode, or from the device's report where that is known to carry it. Set it here when neither has, or to correct it; your choice always wins. It names the device here, in Home Assistant and in the phone app, and tells a YumShare 2 that it can recognise pets.",
  ble: "PetKit sells several generations under one codename — an EverSweet Max 2 is still a ctw3 — and nothing the accessory, its parent or PetKit sends says which, so it is never learned. Set it here to match what PetKit's app calls it. It names the accessory here, in Home Assistant and in the phone app.",
};
// `m` is a `modelInfo` block, from a device's detail or an accessory's row.
function modelCard(m, id, kind = 'dev') {
  const learned = Object.entries(m.learned || {})
    .map(([src, gen]) => {
      const row = m.choices.find(c => c.generation === gen);
      return `${esc(row ? row.name : gen)} from ${esc(MODEL_SOURCES[src] || src)}`;
    })
    .join(' · ');
  const opts = [`<option value="" ${m.override == null ? 'selected' : ''}>Automatic</option>`]
    .concat(
      m.choices.map(
        c =>
          `<option value="${esc(c.generation)}" ${m.override === c.generation ? 'selected' : ''} title="${esc(c.grade + ': ' + c.note)}">${esc(c.name)}</option>`,
      ),
    )
    .join('');
  return `<div class="card"><h3>Model${help(MODEL_HELP[kind])}</h3>
    <p class="sub">Shown as <b>${esc(m.name)}</b>${
      m.source === 'owner' ? ', as set here' : m.source ? '' : ' — generation unknown'
    }${learned ? ` · learned: ${learned}` : ''}</p>
    <div class="ctrls"><label class="ctrl"><span>Model</span>
      <span class="cn"><select data-change="set-model" data-id="${esc(id)}" data-kind="${esc(kind)}">${opts}</select></span></label></div></div>`;
}

onChange('set-log-upload', el => setLogUpload(Number(el.dataset.id), el.checked));
async function setLogUpload(id, on) {
  const r = await api('devices/' + id + '/logs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ log_upload_enabled: on }),
  });
  toast(r.ok ? 'Saved' : 'Error: ' + (r.error || 'failed'));
}

// Which card each HA component lands in. Declared rather than implied by a
// chain of filters, so a component that gains no home shows up as a visible
// warning instead of silently vanishing from the panel while still being
// published to Home Assistant — which is exactly what happened to `text`,
// `event`, `camera` and `image`.
const ENTITY_SECTION = {
  sensor: 'state',
  binary_sensor: 'state',
  switch: 'controls',
  number: 'controls',
  select: 'controls',
  // A single time of day — the W7H's drain and flush hours. It sits with the
  // Schedules, because from the owner's side "when does it flush" and "when is
  // it quiet" are one question, and splitting them across two cards described
  // OUR storage rather than their fountain. The split it used to follow is
  // real, but it is a Home Assistant limitation: HA has no entity for a list
  // of ranges, so only the single-point fields can be entities at all. The
  // panel is under no such constraint.
  time: 'schedules',
  button: 'actions',
  text: 'schedules',
  // No card of its own. An event entity is momentary — it fires and keeps no
  // value — so the card that used to list them could only ever print the
  // event_types they declare, never anything that happened. What happened is
  // the Timeline's job. They are still reachable, under "Show every entity".
  event: 'entity-list-only',
  camera: 'camera',
  image: 'camera',
};

// One button, one request, one answer. PetKit's account knows which
// accessories are bound to this device and with which pairing secret — a value
// that exists nowhere else and that a person otherwise has to find and retype.
//
// Asked only when pressed. The add-on never polls PetKit on a schedule of its
// own; see `http/cloud_fetch.py`.
function importFromCloudBlock(id) {
  // `.act`, not `.mini`: a device panel has no filled backgrounds anywhere
  // else (see styles.css), and this is a peer of the "Pair accessory" button
  // below it, not something louder. The explanation goes in the same `?` chip
  // the rest of this card uses rather than trailing off to the right.
  return `<div style="margin:0 0 4px">
    <button class="act" data-action="ble-cloud-import" data-id="${esc(id)}">Import from PetKit</button>
    ${help(
      'Asks PetKit which accessories this device owns, and copies each one’s Bluetooth address and pairing secret across. The secret exists nowhere else — it cannot be worked out here — so this is the one way to get it without reading it off the accessory. Nothing is sent to PetKit until you press this.',
    )}
  </div>`;
}

function renderPanelBody(d, page) {
  const ents = d.entities || [];
  const section = e => ENTITY_SECTION[e.component];
  // Capability toggles get their own card below, and the AI detections live on
  // the AI / Pets tab next to the pets they are about — same underlying
  // entities/API, friendlier grouping. Both excluded here or they appear twice.
  //
  // The AI half is conditional on this device HAVING that card: a feeder shares
  // `pet_detection` with the fountain but has no on-device AI, so relocating it
  // there would delete the control rather than move it.
  const relocated = e =>
    e.value_path.startsWith('capabilities.') || (d.supports_ai && AI_ENTITY_KEYS.includes(e.key));
  // `config`/`diagnostic` sort last within their card, the way HA groups them.
  // Grouping only — filtering any of it out would re-create the divergence in
  // the other direction.
  const byCategory = (a, b) => (a.entity_category ? 1 : 0) - (b.entity_category ? 1 : 0);

  const sensors = ents
    .filter(e => section(e) === 'state' && !e.key.startsWith('hall_'))
    .sort(byCategory);
  const controls = ents.filter(e => section(e) === 'controls' && !relocated(e)).sort(byCategory);
  const schedules = ents.filter(e => section(e) === 'schedules');
  const media = ents.filter(e => section(e) === 'camera');
  const unrouted = ents.filter(e => !section(e));
  const hbAgo = d.last_heartbeat ? relTime(d.last_heartbeat) : 'never';
  if (page === 'settings')
    return `${sectionCards(controls, d, undefined, {
      // The uploads are a setting of ours, not the device's, with their own route.
      'What it records': d.is_camera &&
        d.capInfo && {
          help: help(
            'Recordings, snapshots, highlights and motion clips are turned off at the source: the device stops sending that media type at all, so there is nothing to prune and no bandwidth spent. Takes effect the next time it asks where to upload.',
          ),
          rows: Object.entries(d.capInfo.capabilities)
            .map(([ct, on]) => capRow(d.id, ct, on))
            .join(''),
        },
    })}

  ${d.modelInfo ? modelCard(d.modelInfo, d.id) : ''}

  ${
    d.timezoneInfo
      ? `<div class="card"><h3>Timezone${help(
          'The device has no clock of its own: it is given an offset once, over Bluetooth, and burns it into its video watermarks. Setting one here pushes it to a device that is already paired, so a box provisioned before this field existed can be corrected without re-provisioning. The device reports back to one decimal, so 5.75 reads as 5.8.',
        )}</h3>
    <p class="sub">Effective <b>UTC${d.timezoneInfo.effective >= 0 ? '+' : ''}${esc(d.timezoneInfo.effective)}</b>, from ${
      {
        override: 'this override',
        device: 'what the device reported',
        server: "this server's clock",
      }[d.timezoneInfo.source] || d.timezoneInfo.source
    }${d.timezoneInfo.locale ? ` · ${esc(d.timezoneInfo.locale)}` : ''}${
      d.timezoneInfo.reported != null ? ` · device said ${esc(d.timezoneInfo.reported)}` : ''
    }</p>
    <div class="ctrls"><label class="ctrl"><span>Offset from UTC</span>
      <span class="cn"><input type="number" min="-12" max="14" step="0.25" placeholder="auto"
        value="${d.timezoneInfo.override == null ? '' : esc(d.timezoneInfo.override)}"
        data-input="tz-offset" data-id="${esc(d.id)}">
      <button class="mini" data-action="set-timezone" data-id="${esc(d.id)}">Set</button></span></label></div></div>`
      : ''
  }

  <div class="card"><h3>BLE accessories${help(
    "The device never goes looking for accessories: it asks us for a list of Bluetooth addresses and scans for exactly those, and no firmware can report a new one back. Pairing normally happens in PetKit's app, so with the app gone it has to be entered here.",
  )}</h3>
    <p class="sub">A Pura Air spray or an EverSweet fountain has no network of its own — this device relays for it over Bluetooth.</p>
    ${
      (d.ble || []).length
        ? `<table class="stbl"><tbody>${d.ble
            .map(
              b => `<tr><td><b>${esc(b.type.toUpperCase())}</b> <span class="mut">#${esc(b.id)}</span></td>
        <td><code>${esc(b.mac)}</code></td>
        <td><a class="danger-link" data-action="ble-unpair" data-id="${esc(b.id)}" data-name="${esc(b.type.toUpperCase())}">unpair</a></td></tr>`,
            )
            .join('')}</tbody></table>`
        : '<p class="mut" style="margin:0 0 10px">Nothing paired.</p>'
    }
    ${importFromCloudBlock(d.id)}
    <details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="blepair" ${secOpen(d.id, 'blepair', false) ? 'open' : ''}>
      <summary>Pair an accessory</summary>
      <p class="sub">You need two things off the accessory: its <b>Bluetooth address</b> and its <b>pairing secret</b>. Both come from the accessory itself or from PetKit's app — there is no way to work them out here, and the accessory will refuse the connection without the right secret.</p>
      <div class="row">
        <div class="col"><label class="mut">Accessory</label>
          <select class="ble-type"><option value="w5">EverSweet 3 Pro / Solo (W5)</option><option value="w4">EverSweet (W4)</option><option value="ctw2">EverSweet Solo 2 (CTW2)</option><option value="ctw3">EverSweet Max Cordless (CTW3)</option><option value="k3">Pura Air spray (K3)</option></select></div>
        <div class="col"><label class="mut">Bluetooth address (MAC)</label><input class="ble-mac" placeholder="AA:BB:CC:DD:EE:FF"></div>
      </div>
      <div class="row" style="margin-top:8px">
        <div class="col"><label class="mut">Pairing secret${help(
          'Eight bytes, written into the accessory once and kept there until a factory reset. PetKit’s cloud generates it the first time the app sets the fountain up, and the accessory then refuses any session that presents a different one — so a fountain that has already been through PetKit’s app needs THAT secret, not a new one. A factory-fresh accessory has none and accepts eight zero bytes, which is what a reset gets you back to.',
        )}</label><input class="ble-secret" placeholder="from the accessory"></div>
        <div class="col"><label class="mut">Name it (optional)</label><input class="ble-sn" placeholder="serial or a label"></div>
      </div>
      <details class="adv" style="margin-top:10px"><summary>Advanced</summary>
        <div class="row" style="margin-top:8px">
          <div class="col"><label class="mut">Identifier${help(
            "A number this app uses to refer to the accessory; it becomes its Home Assistant device id. The relay only ever reports back by Bluetooth address, so this one is ours to pick. Leave it blank unless you want to reuse the id PetKit's app gave it.",
          )}</label><input class="ble-id" placeholder="chosen for you"></div>
          <div class="col"><label class="mut">Poll interval (s)${help(
            'How often the relay is asked to open a Bluetooth session to read the accessory. Each one keeps its radio busy for a minute or two, so shorter is not free. Leave blank for the default, 1800 (half an hour); Read now does not wait for it.',
          )}</label><input class="ble-poll" placeholder="1800"></div>
          <div class="col"><label class="mut">Scan type${help(
            'The number the relay is told to scan for. 14 is the only value anybody has read off a real pairing, and that was a W5 — the other fountains reuse it because they are the same Bluetooth family, which is a guess. If one of them never reports, this is the field to try another number in. Leave blank to use the default, and please say which value worked.',
          )}</label><input class="ble-scan-type" placeholder="default"></div>
        </div>
      </details>
      <div style="margin-top:10px"><button class="act" data-action="ble-pair" data-id="${esc(d.id)}">Pair accessory</button></div>
    </details>
  </div>`;

  if (page === 'schedule')
    return `${renderSection('schedules', d, schedules)}

  ${
    d.is_feeder
      ? `<div class="card"><details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="deferred" ${secOpen(d.id, 'deferred', false) ? 'open' : ''}><summary>Schedule a Feed</summary>
    <div id="deferred-${esc(d.id)}"><p class="sub">Loading...</p></div>
    <div style="margin-top:10px" class="row" id="deferred-form-${esc(d.id)}">
      <input type="date" data-field="date" style="flex:1">
      <input type="time" data-field="time" style="flex:1">
      <input type="number" data-field="a1" min="0" max="20" value="1" style="width:60px" placeholder="H1">
      <input type="number" data-field="a2" min="0" max="20" value="0" style="width:60px" placeholder="H2">
      <button class="act" data-action="add-deferred" data-id="${esc(d.id)}">Add</button>
    </div>
    <p class="sub" style="margin-top:4px">Date, time, portions hopper 1, portions hopper 2.</p>
  </details></div>`
      : ''
  }`;

  if (page === 'camera')
    return `${
      media.length
        ? `<div class="card"><h3>Camera &amp; media${help(
            'Live view comes from this app’s own go2rtc, which reads the device and republishes it as RTSP. It only pulls from the device while somebody is watching. Recordings arrive whether or not any of this is set up.',
          )}</h3>
    <p class="sub">Recorded clips and snapshots are in the <a data-action="goto-tab" data-tab="timeline">Timeline</a> and in Home Assistant's media browser.</p>
    ${
      // Talking needs the device's IP and the Two-Way Talk patcher, NOT the
      // live stream. The button used to sit inside the RTSP block below and
      // vanished with it: `streams` is empty until a probe has confirmed the
      // stream again, which after a restart or a patcher's reboot can take
      // minutes, and the button was gone for exactly that long.
      d.is_camera
        ? `<div style="display:flex;gap:8px;margin:6px 0 10px;align-items:center;flex-wrap:wrap"><button class="act" data-action="talk-ptt" data-id="${esc(String(d.id))}"${d.state && d.state.ip ? '' : ' disabled'} title="Click to talk through the device speaker, click again to stop">🎙 Talk</button><span class="mut" id="talk-status-${esc(String(d.id))}">${d.state && d.state.ip ? '' : 'waiting for the device to report its address'}</span>${help(
            'Click to start talking, click again to stop; a talk ends by itself after 20 seconds, when this tab is hidden, or on Escape. Needs the Two-Way Talk patch on the Maintenance page and microphone permission in the browser (asked on the first click). Half-duplex: the camera audio a Home Assistant card may be playing is not muted here, so expect an echo if both run on the same machine.',
          )}</div>`
        : ''
    }
    ${
      // The stream addresses live HERE and not on the Patches page: that card is
      // about applying and undoing a change to the firmware, and once it is
      // applied the address is just another fact about the device.
      d.streams && d.streams.rtsp
        ? `${renderSection('live', d)}<div style="margin:6px 0 10px"><label class="mut">Live view — give this one to Home Assistant${help(
            'Add it as a Generic Camera. Do NOT use the device’s own address below for that: Home Assistant opens a stream with PyAV, and the device’s FLV segfaults libav and restarts the whole of HA. go2rtc stands between the two.',
          )}</label>
      <div style="display:flex;gap:6px;margin-top:4px;align-items:center"><code style="flex:1;overflow-x:auto">${esc(d.streams.rtsp)}</code><button class="mini" data-action="copy-url" data-url="${esc(d.streams.rtsp)}">Copy</button></div>
      <details class="adv" style="margin-top:6px"><summary>Straight from the device (VLC, ffmpeg — not Home Assistant)</summary>
        ${Object.entries(d.streams)
          .filter(([k]) => k !== 'rtsp')
          .map(
            ([k, url]) =>
              `<div style="display:flex;gap:6px;margin-top:4px;align-items:center"><span class="mut" style="min-width:56px">${esc(k)}</span><code style="flex:1;overflow-x:auto">${esc(url)}</code><button class="mini" data-action="copy-url" data-url="${esc(url)}">Copy</button></div>`,
          )
          .join('')}</details></div>`
        : `<p class="sub mut">No live stream. The device is only checked for one every few minutes, and it answers with a stream once <b>Local Camera Streaming</b> is applied on the <a data-action="goto-tab" data-tab="patchers">Patches</a> page.</p>`
    }
    <table class="stbl"><tbody>${
      // The camera/image entities themselves are deliberately NOT listed with a
      // value: they carry no `value_path` (their bytes go to their own topic),
      // so every row read "—" and the table said nothing. What is worth showing
      // is where the media actually is.
      d.state && d.state.lastClipPath
        ? `<tr><td>Last clip</td><td colspan="2"><code>${esc(d.state.lastClipPath)}</code></td></tr>`
        : ''
    }<tr><td>Entities</td><td colspan="2" class="mut">${media.map(e => `<code>${esc(e.key)}</code>`).join(' ')}</td></tr></tbody></table></div>`
        : ''
    }

  ${
    d.is_camera && d.is_feeder
      ? `<div class="card"><details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="sounds" ${secOpen(d.id, 'sounds', false) ? 'open' : ''}><summary>Custom Sounds</summary>
    <div id="sounds-${esc(d.id)}"><p class="sub">Loading...</p></div>
    <div style="margin-top:10px">
      <label class="act" style="cursor:pointer">Upload sound
        <input type="file" accept="audio/*" style="display:none" data-action="upload-sound" data-id="${esc(d.id)}">
      </label>
    </div>
  </details></div>`
      : ''
  }`;

  if (page === 'advanced')
    return `<div class="card">
    <div class="meta">
      <div><div class="m-k">Model</div><div class="m-v">${esc(d.type.toUpperCase())} #${esc(d.id)}</div></div>
      <div><div class="m-k">Serial</div><div class="m-v">${esc(d.sn) || '—'}</div></div>
      <div><div class="m-k">MAC</div><div class="m-v">${esc(d.mac) || '—'}</div></div>
      <div><div class="m-k">Firmware</div><div class="m-v">${esc(d.firmware) || '—'}</div></div>
      <div><div class="m-k">Last heartbeat</div><div class="m-v">${hbAgo}</div></div>
      <div><div class="m-k">Last state</div><div class="m-v">${d.last_state_report ? relTime(d.last_state_report) : 'never'}</div></div>
      <div><div class="m-k">Queued cmds</div><div class="m-v">${esc(d.queue)}</div></div>
      <div><div class="m-k">HTTP / MQTT</div><div class="m-v">${esc(d.http_count)} / ${esc(d.mqtt_count)}</div></div>
      <div><div class="m-k">ProductKey</div><div class="m-v"><code>${esc(d.pk)}</code></div></div>
      <div><div class="m-k">DeviceName</div><div class="m-v"><code>${esc(d.dn)}</code></div></div>
    </div>
  </div>

  ${firmwareCheck(d)}

  ${
    sensors.length
      ? `<div class="card"><h3>State${help(
          'What this device is reporting right now. "Show every entity" adds the controls, buttons and event entities too — the full list Home Assistant has, so you can check the two agree.',
        )}</h3>
    ${entityTable(d, sensors)}
    <label class="showall"><input type="checkbox" data-change="show-all-entities" data-id="${esc(d.id)}" ${SHOW_ALL.has(d.id) ? 'checked' : ''}> <span class="mut">Show every entity (${esc(ents.length)})</span></label>
    <details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="rawstate" ${secOpen(d.id, 'rawstate', false) ? 'open' : ''}><summary>Raw parsed state JSON</summary><pre>${esc(JSON.stringify(d.state, null, 2))}</pre></details></div>`
      : ''
  }

  ${
    d.logInfo
      ? `<div class="card"><h3>Debug log collection${help(
          'Lets the device upload its own devRun.log here instead of to PetKit. Needs the cacert patcher, since the upload is HTTPS to our self-signed bucket. The device decides when to send one — a reboot is the usual trigger.',
        )}</h3>
    <p class="sub">The firmware's own view of what it was doing, in the <a data-action="goto-tab" data-tab="devlogs">Device logs</a> page.${
      d.logInfo.reason
        ? ` <b>Cannot collect right now:</b> ${esc(DEVLOG_REASONS[d.logInfo.reason] || d.logInfo.reason)}.`
        : ''
    }</p>
    <div class="ctrls"><label class="ctrl"><span>Collect debug logs</span>
      <span class="sw"><input type="checkbox" ${d.logInfo.log_upload_enabled ? 'checked' : ''} data-change="set-log-upload" data-id="${esc(d.id)}"><span class="sl"></span></span></label></div></div>`
      : ''
  }

  ${
    unrouted.length
      ? `<div class="card" style="border-color:var(--warn)"><h3>Not shown above</h3>
    <p class="sub">These entities are published to Home Assistant but this panel has no card for them, which means <code>ENTITY_SECTION</code> in <code>devices.js</code> is missing an entry. Please report it.</p>
    <table class="stbl"><tbody>${unrouted
      .map(
        e => `<tr><td>${esc(e.name)}</td><td>${esc(e.component)}</td><td>${esc(e.key)}</td></tr>`,
      )
      .join('')}</tbody></table></div>`
      : ''
  }

  <div class="card"><details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="diag" ${secOpen(d.id, 'diag', false) ? 'open' : ''}><summary>Diagnostics &amp; raw payloads</summary>
    <div class="row" style="margin-top:8px">
      <div class="col"><b>Last HTTP state_report</b><pre>${esc(JSON.stringify(d.diag.last_state_report || { note: 'none yet' }, null, 2))}</pre></div>
      <div class="col"><b>Last MQTT property.post</b><pre>${esc(JSON.stringify(d.diag.last_property || { note: 'none yet' }, null, 2))}</pre></div>
    </div>
    <b>MQTT connection</b><pre>${esc(JSON.stringify(d.diag.last_connect || { note: 'no MQTT connect seen — device is on HTTP heartbeat' }, null, 2))}</pre>
  </details></div>

  <div class="card"><details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="raw" ${secOpen(d.id, 'raw', false) ? 'open' : ''}><summary>Advanced: send raw command</summary>
    <p class="sub">Publishes VERBATIM — nothing is added. The firmware dispatches on <code>method</code>, so an envelope without one does nothing at all. Sent over MQTT if the device has a session, else queued for its heartbeat.</p>
    <textarea class="cmd-raw" rows="3" spellcheck="false"></textarea>
    <div style="margin-top:8px"><button class="act" data-action="send-raw" data-id="${esc(d.id)}">Send raw</button></div>
    <p class="sub" style="margin-top:10px">Examples — click one to load it:</p>
    <div>${RAW_EXAMPLES.map(
      x =>
        `<button class="act mini-ex" data-action="load-raw-example" data-body="${esc(JSON.stringify(x.body))}">${esc(x.label)}</button>`,
    ).join('')}</div>
  </details></div>

  <div class="card"><details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="danger" ${secOpen(d.id, 'danger', false) ? 'open' : ''}><summary>Remove device</summary>
    <p class="sub">Permanently delete this device from the registry and remove all its Home Assistant entities. Events and media are kept.</p>
    <button class="act danger" data-action="delete-device" data-id="${esc(d.id)}" data-name="${esc((d.type || '').toUpperCase() + ' ' + (d.serial_number || d.id))}">Delete device</button>
  </details></div>`;

  const live = d.streams && d.streams.rtsp ? renderSection('live', d) : '';
  return `${alertsHtml(d)}
  ${
    !d.actions.length && !controls.length && !sensors.length
      ? `<div class="card">
    <p class="sub" style="margin:0">This device type (<code>${esc(d.type.toUpperCase())}</code>) isn\'t recognized, so no Home Assistant entities are defined for it. It still connects, appears here, and its traffic is logged — you can send raw commands on the <b>Advanced</b> page.</p></div>`
      : ''
  }
  ${tiles(ents)}
  <div class="twocol">${cameraCard(d, live)}${actionsCard({ ...d, rareOpen: secOpen(d.id, 'rare', false) })}</div>
  ${todayCard(d)}`;
}

//: Worked examples for the raw-command box. They were a `placeholder` before,
//: which vanishes the moment you type and cannot be got back — so the one
//: reference for the envelope shape disappeared exactly when it was needed.
//: Every one of these is a shape this add-on really sends (see ha/commands.py).
const RAW_EXAMPLES = [
  {
    label: 'Change a setting',
    body: {
      suffix: 'property/set',
      payload: {
        method: 'thing.service.property.set',
        id: '1',
        version: '1.0.0',
        params: { autoWork: 1 },
      },
    },
  },
  {
    label: 'Start an action',
    body: {
      suffix: 'start',
      payload: {
        method: 'thing.service.start',
        id: '1',
        version: '1.0.0',
        params: { start_action: 0 },
      },
    },
  },
  {
    label: 'Reset the N60 deodorant',
    body: {
      suffix: 'start',
      payload: {
        method: 'thing.service.start',
        id: '1',
        version: '1.0.0',
        params: { start_action: 10 },
      },
    },
  },
];

onAction('load-raw-example', el => {
  const box = el.closest('details');
  const ta = box && box.querySelector('.cmd-raw');
  if (!ta) return;
  try {
    ta.value = JSON.stringify(JSON.parse(el.dataset.body), null, 2);
  } catch (_) {
    return;
  }
  ta.focus();
});

onChange('show-all-entities', el => {
  const id = Number(el.dataset.id);
  if (el.checked) SHOW_ALL.add(id);
  else SHOW_ALL.delete(id);
  paintPanelBody(id);
});

// Settings the AI card owns. They are ordinary entities — the card just gives
// them a home next to the recognition toggle they belong with, the way
// capability switches get their own card.
//
// The detections are what the NPU is asked to look for, not settings of the
// machine around it: each one decides whether a class of event is raised at
// all. `pet_detection` gates `pet_detect` and the `pet_time` stamp, and
// `drink_detection` gates `drink_start` and `drink_time`. Sitting in Controls
// they read like Auto Flush, which is plumbing.
//
// `relocate` GUARDS ON supports_ai, and must. `pet_detection` also belongs to
// the feeders (D4H/D4SH), which have a camera but no on-device AI and so get no
// AI card — moving it unconditionally took the switch out of Controls and gave
// it nowhere to go, removing it from the panel entirely.
const AI_ENTITY_KEYS = ['yowling_detection', 'ph_detection', 'pet_detection', 'drink_detection'];

let _refreshT = null,
  _detailT = null;
//: Device ids with a refresh pending. One shared timer coalesces a burst of
//: WebSocket messages into a single round of fetches, and only expanded panels
//: on the visible tab actually cost anything.
const DIRTY = new Set();
function scheduleRefresh() {
  clearTimeout(_refreshT);
  _refreshT = setTimeout(loadDevices, 300);
}
function scheduleDetail(id) {
  if (id == null) DEVICES.forEach(d => DIRTY.add(d.id));
  else DIRTY.add(id);
  clearTimeout(_detailT);
  _detailT = setTimeout(flushDetail, 350);
}
async function flushDetail() {
  const tab = document.getElementById('tab-devices');
  if (!tab || tab.classList.contains('hidden')) {
    DIRTY.clear(); // nobody is looking; loadDevices() repaints on the way back
    return;
  }
  const ids = [...DIRTY];
  DIRTY.clear();
  await Promise.all(ids.map(refreshDevice));
}
async function refreshDevice(id) {
  const d = await fetchDeviceDetail(id);
  if (d.error) return;
  DETAIL_AT.set(id, Date.now());
  DEV_DETAIL.set(id, d);
  const box = document.getElementById('devPanels');
  if (box && box.querySelector('.devlist')) paintList(box);
  if (devPanel(id)) showDevice();
}
//: When each detail was read, so opening a device does not show it as it was
//: when somebody last looked, nor ask again on every repaint.
const DETAIL_AT = new Map();
function scheduleDetailIfOld(id) {
  if (Date.now() - (DETAIL_AT.get(id) || 0) > 10000 && !DIRTY.has(id)) scheduleDetail(id);
}

export {
  DEV_DETAIL,
  devPanel,
  ENTITY_SECTION,
  AI_ENTITY_KEYS,
  loadDevices,
  fetchDeviceDetail,
  facesOnDevice,
  scheduleRefresh,
  scheduleDetail,
};
