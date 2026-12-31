import { api, esc } from './core.js';
import { onAction, onInput } from './delegate.js';
import { AI_ENTITY_KEYS, ENTITY_SECTION } from './devices.js';
import { onRoute, go } from './route.js';

// Finding a setting or an action by its name, from any page. A result only ever
// LEADS to the control and points at it: nothing is sent from here, so a
// "Dump Litter" picked by mistake is a page opened, not a box emptied.

//: Words people look a control up by that its own name does not contain, matched
//: on the entity key. French is here because the panel is in English and not
//: everybody who uses it is. Only what helps find a control; not a translation.
const WORDS = [
  [/(^|_)light|indicator/, 'led lamp lumiere lampe voyant eclairage'],
  [/night_vision/, 'infrared dark nuit nocturne'],
  [/brightness/, 'dim luminosite lumiere'],
  [/display/, 'screen ecran affichage date heure'],
  [/volume|sound|voice/, 'noise loud mute speaker beep son bruit bip voix muet'],
  [/food_warn/, 'beep alert hungry empty bip alerte manque croquettes'],
  [/disturb|dnd|quiet/, 'dnd silent sleep night silence nuit ne pas deranger'],
  [/child_lock|click_ok/, 'buttons kids verrouillage enfant boutons bloquer'],
  [/camera|video|picture|snapshot|image|frame/, 'photo film images enregistrement'],
  [/microphone|no_sound/, 'audio sound listen micro son'],
  [
    /detection|recognition|move_/,
    'ai pet cat dog motion chat chien animal reconnaissance mouvement',
  ],
  [/feed|hopper|food|dispense|eat/, 'meal kibble portion bowl repas croquettes nourrir gamelle'],
  [/clean|auto_work|bury|downpos|avoid_repeat/, 'scoop poop nettoyage nettoyer litiere'],
  [/sand|litter/, 'sand litiere sable'],
  [/spray|deodor|n60/, 'smell odor odeur desodorisant parfum'],
  [/n50|desiccant|filter|reset_/, 'replace change consumable filtre remplacer remise a zero'],
  [/water|flow|flush|drain|refill|pump|fountain|smart_/, 'drink eau fontaine boire pompe'],
  [/kitten|underweight/, 'young small weight chaton poids'],
  [/reboot/, 'reboot power redemarrer relancer'],
  [/power/, 'on off allumer eteindre'],
  [/schedule|period|time|delay|interval/, 'hour plan horaire heure programme delai'],
];
// The key's own words too: it often keeps PetKit's name for what ours renames.
const wordsFor = key =>
  [key.replace(/_/g, ' '), ...WORDS.filter(([re]) => re.test(key)).map(([, w]) => w)].join(' ');

//: What is not one device's control: `[title, where, address, words]`.
const PAGES = [
  ['Timeline', 'Page', ['timeline'], 'history day events journal historique'],
  ['Pets', 'Page', ['pets'], 'cat dog weight chat chien poids'],
  ['Add a device', 'Devices', ['provision'], 'wifi bluetooth provision pair new ajouter appareil'],
  [
    'Patches',
    'Maintenance',
    ['patchers'],
    'live video talk firmware streaming certificate patch direct',
  ],
  ['Live traffic', 'Maintenance', ['log'], 'capture record log requests trafic journal limit'],
  ['Device logs', 'Maintenance', ['devlogs'], 'devrun debug journaux'],
  ['PetKit cloud', 'Settings', ['setup', 'cloud'], 'proxy mode official app relay nuage'],
  ['PetKit account', 'Settings', ['setup', 'cloud'], 'email password firmware compte mot de passe'],
  [
    'Phone app access',
    'Settings',
    ['setup', 'phone'],
    'password android sign in mot de passe telephone',
  ],
  [
    'Recordings',
    'Settings',
    ['setup', 'recordings'],
    'retention disk keep delete video conserver supprimer',
  ],
  ['Import configuration', 'Settings', ['setup', 'import'], 'petkit account cloud importer compte'],
  ['Server', 'Settings', ['setup', 'server'], 'version address about serveur adresse'],
];

const fold = s =>
  String(s == null ? '' : s)
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase();

const isSwitch = e => e.component === 'switch';
function valueOf(e) {
  if (e.value === null || e.value === undefined || e.value === '') return '';
  if (isSwitch(e)) return e.value === true || String(e.value) === '1' ? 'On' : 'Off';
  if (e.component === 'number') return e.value + (e.unit ? ' ' + e.unit : '');
  if (e.component !== 'select') return '';
  const values =
    e.option_values && e.option_values.length
      ? e.option_values
      : (e.options || []).map((_, i) => i);
  const at = values.findIndex(v => String(v) === String(e.value));
  return at < 0 ? '' : e.options[at];
}

// Where a control is shown, and how to point at it there. Media capabilities
// have rows of their own, and a camera's AI switches are on the Pets page.
function placeOf(d, e) {
  const row = `[data-id="${d.id}"][data-key="${e.key}"]`;
  const path = e.value_path || '';
  if (path.startsWith('capabilities.'))
    return {
      page: 'Settings',
      to: ['devices', 'd' + d.id, 'settings'],
      find: `[data-id="${d.id}"][data-cap="${path.slice(13)}"]`,
    };
  if (d.supports_ai && AI_ENTITY_KEYS.includes(e.key))
    return { page: 'Pets', to: ['pets'], find: '#petsView ' + row };
  if (ENTITY_SECTION[e.component] === 'schedules')
    return { page: 'Schedule', to: ['devices', 'd' + d.id, 'schedule'], find: row };
  return { page: 'Settings', to: ['devices', 'd' + d.id, 'settings'], find: row };
}

// People say "feeder" more readily than the model's name.
const KINDS = {
  feeder: 'feeder distributeur',
  litter: 'litter box toilet bac litiere toilettes',
  fountain: 'fountain fontaine',
  spray: 'spray air purifier desodorisant',
};

function deviceEntries(d) {
  const at = (name, page, words, find) => ({
    name,
    device: d.name,
    where: page,
    to: ['devices', 'd' + d.id, page.toLowerCase()],
    words,
    find,
  });
  const out = [
    { name: d.name, device: '', where: 'Device', to: ['devices', 'd' + d.id], words: '' },
  ];
  for (const a of d.actions || [])
    out.push({
      // The feed button is labelled for what it does with the portions above it.
      ...at(
        a.key === 'feed' ? 'Serve now' : a.name,
        'Overview',
        wordsFor(a.key),
        `[data-action="send-action"][data-id="${d.id}"][data-key="${a.key}"]`,
      ),
      action: true,
    });
  for (const e of d.entities || []) {
    if (!['controls', 'schedules'].includes(ENTITY_SECTION[e.component])) continue;
    const p = placeOf(d, e);
    out.push({
      name: e.name.replace(' (JSON)', ''),
      device: d.name,
      where: p.page,
      to: p.to,
      find: p.find,
      value: valueOf(e),
      words: wordsFor(e.key),
    });
  }
  if (d.is_feeder || (d.schedules || []).length)
    out.push(
      at('Schedules', 'Schedule', 'plan hours meals quiet horaires programme repas', '.sched-card'),
    );
  if (d.is_camera)
    out.push(at('Camera & media', 'Camera', 'live watch talk stream rtsp direct regarder parler'));
  if (d.timezoneInfo)
    out.push(
      at(
        'Timezone',
        'Settings',
        'clock utc hour fuseau horaire heure',
        '[data-action="set-timezone"]',
      ),
    );
  out.push(
    at(
      'Pair an accessory',
      'Settings',
      'bluetooth ble fountain spray appairer accessoire',
      '[data-sec="blepair"]',
    ),
  );
  out.push(
    at(
      'Firmware updates',
      'Advanced',
      'version latest upgrade mise a jour',
      `[data-action="firmware-check"][data-key="d${d.id}"]`,
    ),
  );
  if (d.logInfo)
    out.push(
      at('Collect debug logs', 'Advanced', 'devrun journaux', '[data-change="set-log-upload"]'),
    );
  out.push(
    at('Remove device', 'Advanced', 'delete forget supprimer retirer', '[data-sec="danger"]'),
  );
  const kind = d.is_feeder ? KINDS.feeder : d.is_litter ? KINDS.litter : KINDS.fountain;
  return out.map(e => ({ ...e, kind }));
}

function accessoryEntries(a) {
  const id = a.petkit_id;
  const at = page => ['devices', 'a' + id, page];
  const out = [
    { name: a.name, device: '', where: 'Accessory', to: ['devices', 'a' + id], words: '' },
  ];
  for (const e of a.entities || []) {
    const action = e.component === 'button';
    if (!action && !['switch', 'number', 'select'].includes(e.component)) continue;
    // Timings are on the accessory's Settings page, the rest on its first one.
    const page = e.component === 'number' ? 'Settings' : 'Overview';
    out.push({
      name: e.name,
      device: a.name,
      where: page,
      to: at(page.toLowerCase()),
      find: `[data-id="${id}"][data-key="${e.key}"]`,
      value: action ? '' : valueOf(e),
      words: wordsFor(e.key),
      action,
    });
  }
  if (a.firmware_check_supported)
    out.push({
      name: 'Firmware updates',
      device: a.name,
      where: 'Advanced',
      to: at('advanced'),
      find: `[data-action="firmware-check"][data-key="a${id}"]`,
      words: 'version latest upgrade mise a jour',
    });
  out.push({
    name: 'Edit the pairing',
    device: a.name,
    where: 'Settings',
    to: at('settings'),
    find: '[data-sec="edit"]',
    words: 'secret mac bluetooth poll modifier appairage',
  });
  const kind = a.ble_type === 'k3' ? KINDS.spray : KINDS.fountain;
  return out.map(e => ({ ...e, kind }));
}

const pageEntries = () =>
  PAGES.map(([name, where, to, words]) => ({ name, device: '', where, to, words }));

const someWord = (text, w) =>
  fold(text)
    .split(/[^a-z0-9]+/)
    .some(x => x.startsWith(w));

//: How well one word of the question fits an entry, 0 for not at all. The
//: control's own name counts most, then its device's, then the extra words.
function fits(e, w) {
  if (fold(e.name).startsWith(w)) return 8;
  if (someWord(e.name, w)) return 6;
  if (someWord(e.device + ' ' + (e.kind || ''), w)) return 3;
  if (someWord(e.words, w)) return 2;
  return w.length > 2 && fold(e.name).includes(w) ? 1 : 0;
}

const MAX_RESULTS = 30;
// Every word has to fit, so "feeder volume" is one control and not two lists.
function search(entries, question) {
  const ws = fold(question)
    .split(/[^a-z0-9]+/)
    .filter(Boolean);
  if (!ws.length) return [];
  const out = [];
  entries.forEach((e, at) => {
    const each = ws.map(w => fits(e, w));
    if (each.every(Boolean)) out.push({ e, at, score: each.reduce((a, b) => a + b, 0) });
  });
  return out
    .sort((a, b) => b.score - a.score || a.at - b.at)
    .slice(0, MAX_RESULTS)
    .map(x => x.e);
}

function resultHtml(e, i, on) {
  const where = [e.device, e.where].filter(Boolean).join(' · ');
  return `<li role="option" id="find-${i}" aria-selected="${on}" class="${on ? 'on' : ''}" data-action="find-pick" data-i="${i}">
    <span class="grow"><b>${esc(e.name)}</b><small>${esc(where)}</small></span>
    ${e.action ? '<span class="badge">action</span>' : e.value ? `<span class="mut">${esc(e.value)}</span>` : ''}</li>`;
}

// ---------------- The box ----------------
const box = () => document.getElementById('find');
const field = () => document.getElementById('findField');
let ENTRIES = [];
let RESULTS = [];
let AT = 0;

// Read when the box opens rather than kept: it is opened from any page, and a
// value shown beside a result should be the one the device has now.
async function readEntries() {
  ENTRIES = ENTRIES.length ? ENTRIES : pageEntries();
  const [ds, ble] = await Promise.all([api('devices'), api('ble')]);
  const details = await Promise.all((Array.isArray(ds) ? ds : []).map(d => api('devices/' + d.id)));
  ENTRIES = [
    ...details.filter(d => !d.error).flatMap(deviceEntries),
    ...((ble && ble.accessories) || []).flatMap(accessoryEntries),
    ...pageEntries(),
  ];
  drawResults();
}

function drawResults() {
  const asked = field().value.trim();
  RESULTS = search(ENTRIES, asked);
  AT = Math.min(AT, Math.max(0, RESULTS.length - 1));
  document.getElementById('findList').innerHTML = RESULTS.map((e, i) =>
    resultHtml(e, i, i === AT),
  ).join('');
  const note = document.getElementById('findNote');
  note.classList.toggle('hidden', !!RESULTS.length);
  note.textContent = asked
    ? `Nothing called “${asked}”.`
    : 'A setting, an action or a page: volume, child lock, restart, schedule…';
  if (RESULTS.length) field().setAttribute('aria-activedescendant', 'find-' + AT);
  else field().removeAttribute('aria-activedescendant');
}

function openFind() {
  if (box().open) return;
  AT = 0;
  field().value = '';
  box().showModal();
  drawResults();
  readEntries();
}
function move(by) {
  if (!RESULTS.length) return;
  AT = (AT + by + RESULTS.length) % RESULTS.length;
  drawResults();
  document.getElementById('find-' + AT).scrollIntoView({ block: 'nearest' });
}
function pick(e) {
  if (!e) return;
  box().close();
  pointAt(e.find);
  go(...e.to);
}

// ---------------- Pointing at what was found ----------------
// The page is drawn once its data has arrived, and drawn again on every change
// the device reports, so the control is looked for repeatedly for a moment
// rather than once.
const LOOK_MS = 6000;
const SHOW_MS = 2500;
let LOOKING = 0;
function pointAt(find) {
  clearInterval(LOOKING);
  if (!find) return;
  const start = Date.now();
  let seen = 0;
  LOOKING = setInterval(() => {
    const el = [...document.querySelectorAll(find)].find(x => !x.closest('section.hidden'));
    const now = Date.now();
    if (seen ? now - seen > SHOW_MS : now - start > LOOK_MS) {
      clearInterval(LOOKING);
      document.querySelectorAll('.found').forEach(x => x.classList.remove('found'));
      return;
    }
    if (!el) return;
    for (let d = el.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
    const row = el.closest('.ctrl') || el;
    row.classList.add('found');
    if (!seen) {
      seen = now;
      row.scrollIntoView({ block: 'center' });
    }
  }, 120);
}

onAction('find-open', openFind);
onAction('find-close', () => box().close());
// The dialog covers itself with its own content, so a click whose target IS the
// dialog landed beside it.
onAction('find-backdrop', (el, ev) => ev.target === el && el.close());
onAction('find-pick', el => pick(RESULTS[Number(el.dataset.i)]));
onInput('find-field', () => {
  AT = 0;
  drawResults();
});
onRoute(() => box() && box().open && box().close());

document.addEventListener('keydown', ev => {
  const open = box() && box().open;
  if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.key.toLowerCase() === 'k') {
    ev.preventDefault();
    return open ? box().close() : openFind();
  }
  if (!open) {
    if (ev.key !== '/' || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.target.closest('input,textarea,select,[contenteditable],dialog')) return;
    ev.preventDefault();
    return openFind();
  }
  // Enter also ends a word being composed on some keyboards; that one is not ours.
  if (ev.isComposing || ev.target !== field()) return;
  const step = { ArrowDown: 1, ArrowUp: -1 }[ev.key];
  if (step) {
    ev.preventDefault();
    move(step);
  } else if (ev.key === 'Enter') {
    ev.preventDefault();
    pick(RESULTS[AT]);
  }
});

export { PAGES, search, deviceEntries, accessoryEntries, pageEntries, resultHtml };
