import { api, clock, dayAndTime, daysAgo, esc, relTime } from './core.js';
import { fmtEntityValue } from './format.js';
import { help } from './help.js';
import { icon } from './icons.js';
import { thumbUrl } from './media.js';

// The first page of a device: what is wrong, how it is doing, what you do to it
// every day, and what happened today. Everything here is one of the device's
// own entities, picked by key; a model that has none of them simply shows less.

const isOn = e => e.value === 1 || e.value === true || e.value === '1';
const has = e => e.value !== null && e.value !== undefined && e.value !== '';

//: Readings worth a tile, most useful first. Six are shown at most.
const TILE_KEYS = [
  'hopper1_level',
  'hopper2_level',
  'device_status',
  'litter_percent',
  'waste_bin',
  'used_times',
  'last_visit',
  'food_low',
  'times_dispensed',
  'desiccant_days',
  'n50_durability',
  'n60_spray_days',
  'last_feed',
  'water_lack',
  'filter_percent',
  'drink_times',
  'w5_water_missing',
  'w5_filter',
  'w5_pump_today',
  'ctw3_water_lack',
  'ctw3_filter',
  'ctw3_battery',
  'ctw3_pump_today',
  'k3_liquid',
  'k3_battery',
  'liquid',
  'air_purified',
  'temperature',
  'humidity',
  'battery',
];
const MAX_TILES = 6;

//: A `problem` sensor says "off" when all is well, which reads as switched off.
const isProblem = e =>
  e.component === 'binary_sensor' && ['problem', 'battery'].includes(e.device_class);

//: When a timestamp entity says it was, in seconds; 0 for anything else.
function momentOf(e) {
  if (!e || !has(e) || e.device_class !== 'timestamp') return 0;
  const t = typeof e.value === 'number' ? e.value : Date.parse(e.value) / 1000;
  return isFinite(t) ? t : 0;
}
//: A count for today, and what says when it last happened. A zero tells less
//: than a date, so it gives way to one.
const LAST_OF = { used_times: 'last_visit', times_dispensed: 'last_feed' };
const saidByDate = (e, ents) =>
  LAST_OF[e.key] && Number(e.value) === 0 && momentOf(ents.find(x => x.key === LAST_OF[e.key]));

function tileValue(e) {
  if (isProblem(e)) return isOn(e) ? 'Needs attention' : 'OK';
  const t = momentOf(e);
  if (t)
    return `${esc(relTime(t))}<small>${esc(daysAgo(t) ? dayAndTime(t) : 'at ' + clock(t))}</small>`;
  return fmtEntityValue(e);
}

function tiles(ents) {
  const picked = TILE_KEYS.map(k => ents.find(e => e.key === k)).filter(
    e => e && has(e) && !saidByDate(e, ents),
  );
  if (!picked.length) return '';
  return `<div class="readings">${picked
    .slice(0, MAX_TILES)
    .map(
      e =>
        `<div class="reading"><div class="t-k">${esc(e.name)}</div><div class="t-v${
          isProblem(e) && isOn(e) ? ' warn' : ''
        }">${tileValue(e)}</div></div>`,
    )
    .join('')}</div>`;
}

// What needs a person, for the banners and for the line under the device's name
// in the list. Never a guess: each one is a reading that says so.
function alerts(d) {
  const out = [];
  const ents = d.entities || [];
  if (d.online === false)
    out.push({
      title: 'This device is offline',
      text: `Last heard from it ${relTime(d.last_seen)}. What is shown below is what it said then.`,
    });
  // An accessory has no `faults`: its error is one entity, worded by itself.
  const err = ents.find(e => e.key === 'error');
  if ((d.faults || []).length)
    for (const f of d.faults)
      out.push({ title: f.text, text: f.advice || 'A fault the device reports itself.' });
  else if (err && has(err) && String(err.value) !== '0')
    out.push({ title: 'The device reports a fault', html: fmtEntityValue(err) });
  for (const e of ents) {
    if (isProblem(e) && isOn(e))
      out.push({ title: e.name, text: 'Reported by the device itself.', short: e.name });
    if (/^hopper\d_level$/.test(e.key) && has(e) && /empty/i.test(fmtEntityValue(e)))
      out.push({
        title: `Hopper ${e.key[6]} is empty`,
        text: 'Refill it, then press Food Replenished to stop the beeping.',
      });
  }
  const bin = ents.find(e => e.key === 'waste_bin_present');
  if (bin && has(bin) && !isOn(bin))
    out.push({ title: 'The waste bin is missing', text: 'Put it back for the box to clean.' });
  // Installed, yet nothing answers: the case that otherwise shows only as a
  // missing button. It is also true for a moment after this app starts, hence
  // the few minutes: a camera that did not answer is asked again every minute.
  if (
    d.online &&
    d.is_camera &&
    ((d.config || {}).active_patchers || []).includes('camera') &&
    d.state &&
    d.state.ip &&
    !d.state.streamAvailable
  )
    out.push({
      title: 'No live video from the camera',
      text: 'It did not answer the last check. If that lasts more than a few minutes, restarting the device usually brings it back.',
      reboot: (d.actions || []).some(a => a.key === 'reboot'),
    });
  return out;
}

function alertsHtml(d) {
  return alerts(d)
    .map(
      a => `<div class="card notice alert" role="status">${icon('warn')}
      <div class="grow"><b>${esc(a.title)}</b><p class="sub">${a.html || esc(a.text || '')}</p></div>
      ${a.reboot ? `<button class="act" data-action="send-action" data-id="${esc(d.id)}" data-key="reboot" data-destructive="1" data-name="Restart">Restart</button>` : ''}
    </div>`,
    )
    .join('');
}

// One line under a name in the list.
function glance(d) {
  const [first] = alerts(d);
  if (first) return { text: d.online === false ? 'Offline' : first.title, warn: true };
  const get = k => (d.entities || []).find(e => e.key === k && has(e));
  const plain = e => fmtEntityValue(e).replace(/<[^>]*>/g, '');
  const bits = [];
  const status = get('device_status');
  const visit = momentOf(get('last_visit'));
  // Idle is what a box is nearly always doing; when it was last used is news.
  if (status && !(visit && plain(status) === 'idle')) bits.push(plain(status));
  if (visit) bits.push('last visit ' + relTime(visit));
  const litter = get('litter_percent');
  if (litter) bits.push('litter ' + plain(litter));
  const served = get('times_dispensed');
  const fed = momentOf(get('last_feed'));
  if (served && Number(served.value)) bits.push('fed ' + plain(served) + '× today');
  else if (fed) bits.push('last fed ' + relTime(fed));
  for (const [k, label] of [
    ['w5_filter', 'filter'],
    ['ctw3_filter', 'filter'],
    ['ctw3_battery', 'battery'],
    ['k3_liquid', 'liquid'],
    ['k3_battery', 'battery'],
  ]) {
    const e = get(k);
    if (e) bits.push(label + ' ' + plain(e));
  }
  const text = bits.join(', ') || 'Connected';
  return { html: text.charAt(0).toUpperCase() + text.slice(1), warn: false };
}

// ---------------- feeding ----------------
// The two portion counts are the device's own settings, the ones Home Assistant
// shows as numbers, so a step here is saved like any other setting.
const portionEntities = ents => ents.filter(e => /^hopper[12]_portions$/.test(e.key));

function stepper(id, e) {
  const v = Number(e.value) || 0;
  const label = 'Hopper ' + e.key[6];
  const step = n =>
    `<button type="button" data-action="portion-step" data-id="${esc(id)}" data-key="${esc(e.key)}" data-value="${v + n}" aria-label="One portion ${n < 0 ? 'less' : 'more'}, ${label}" ${
      v + n < Number(e.min) || v + n > Number(e.max) ? 'disabled' : ''
    }>${n < 0 ? '−' : '+'}</button>`;
  return `<div class="ctrl"><span>${label}</span><span class="stepper">${step(-1)}<b>${v}</b>${step(1)}</span></div>`;
}
function actionButton(d, a, cls = '') {
  return `<button class="act${a.destructive ? ' danger' : ''}${cls}" data-action="send-action" data-id="${esc(d.id)}" data-key="${esc(a.key)}" data-destructive="${a.destructive ? 1 : 0}" data-name="${esc(a.name)}">${esc(a.name)}</button>${a.description ? help(a.description) : ''}`;
}

// Restart has its place beside the device's name.
function actionsCard(d) {
  const all = (d.actions || []).filter(a => a.key !== 'reboot');
  const feed = all.find(a => a.key === 'feed');
  const portions = feed ? portionEntities(d.entities || []) : [];
  const daily = all.filter(a => !a.destructive && a !== feed);
  const rare = all.filter(a => a.destructive);
  if (!all.length) return '';
  return `<div class="card"><h3>${feed ? 'Feed now' : 'Actions'}${help(
    d.mqtt_connected
      ? 'This device has a live MQTT session, so a command reaches it immediately.'
      : "This device is not on MQTT, so a command waits in a queue until its next HTTP heartbeat — about 10 seconds. Nothing is lost, it just isn't instant.",
  )}</h3>
    ${portions.map(e => stepper(d.id, e)).join('')}
    ${feed ? `<div class="wide">${actionButton(d, { ...feed, name: 'Serve now' }, ' primary')}</div>` : ''}
    <div class="acts">${daily.map(a => actionButton(d, a)).join('')}</div>
    ${
      rare.length
        ? `<details class="adv" data-toggle="dev-sec" data-id="${esc(d.id)}" data-sec="rare" ${d.rareOpen ? 'open' : ''}><summary>Maintenance and resets</summary><div class="acts">${rare.map(a => actionButton(d, a)).join('')}</div></details>`
        : ''
    }
    <span class="cmd-out mut"></span></div>`;
}

// ---------------- today ----------------
//: deviceId -> {at, sessions, counts}. The day is read again at most this often:
//: a talkative device repaints this page every few seconds.
const TODAY = new Map();
const TODAY_EVERY_MS = 15000;
async function loadToday(id) {
  const had = TODAY.get(id);
  if (had && Date.now() - had.at < TODAY_EVERY_MS) return;
  TODAY.set(id, { ...(had || {}), at: Date.now() });
  const r = await api('timeline?filter=all&device=' + encodeURIComponent(id));
  if (r.error) return;
  TODAY.set(id, { at: Date.now(), sessions: r.sessions || [], counts: r.counts || {} });
}

const sessionText = s => {
  const what = s.kind === 'visit' ? 'Litter box visit' : s.label || s.event_kind || 'Event';
  return (s.pet_name ? s.pet_name + ', ' : '') + (s.pet_name ? what.toLowerCase() : what);
};

function todayCard(d) {
  const t = TODAY.get(d.id);
  if (!t || !t.sessions) return '';
  // A cat walking past a camera is most of a day; it is counted, not listed.
  const passing = t.sessions.filter(s => ['pet', 'motion'].includes(s.event_kind));
  const rows = t.sessions
    .filter(s => !passing.includes(s))
    .sort((a, b) => (b.display_ts ?? b.ts) - (a.display_ts ?? a.ts))
    .slice(0, 6);
  return `<div class="card"><h3>Today</h3>
    ${rows
      .map(
        s =>
          `<div class="tday"><time>${esc(
            new Date((s.display_ts ?? s.ts) * 1000).toLocaleTimeString([], {
              hour: '2-digit',
              minute: '2-digit',
            }),
          )}</time><span>${esc(sessionText(s))}</span></div>`,
      )
      .join('')}
    ${rows.length || passing.length ? '' : '<p class="mut">Nothing yet.</p>'}
    ${passing.length ? `<p class="sub">Seen on camera ${passing.length} time${passing.length > 1 ? 's' : ''}.</p>` : ''}
    <a data-action="goto-tab" data-tab="timeline">Open the timeline</a></div>`;
}

//: The newest picture of the day, behind the Watch live button.
function lastPicture(d) {
  const t = TODAY.get(d.id);
  const s = ((t && t.sessions) || []).find(x => x.media && x.media.snapshot_url);
  return s ? thumbUrl(s.media.snapshot_url) : '';
}

function cameraCard(d, live) {
  if (!d.is_camera) return '';
  const pic = lastPicture(d);
  const ready = d.streams && d.streams.rtsp;
  return `<div class="card"><h3>Camera</h3>
    <div class="shot">${pic ? `<img class="hide-on-error" src="${esc(pic)}" alt="Last picture of the day">` : ''}
      <div>${ready ? live : '<span class="mut">No live view right now.</span>'}</div></div>
    ${
      ready
        ? ''
        : `<p class="sub" style="margin:10px 0 0">Watching live needs <b>Local Camera Streaming</b>, on the <a data-action="goto-tab" data-tab="patchers">Patches</a> page. Recordings do not.</p>`
    }</div>`;
}

export { alertsHtml, glance, tiles, actionsCard, todayCard, cameraCard, loadToday };
