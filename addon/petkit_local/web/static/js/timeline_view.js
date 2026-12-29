import { BASE, esc } from './core.js';
import { icon } from './icons.js';
import { thumbUrl } from './media.js';

// What the Timeline's list looks like, as markup only: a day's sessions in, the
// summary and the keyed rows `timeline.js::reconcile` places out.

// Keyed by event_kind (NOT s.kind) — the pill is the thing the row is about.
const KIND_TAG = {
  toilet_visit: 'Toilet',
  pet: 'Appeared',
  motion: 'Motion',
  cleaning: 'Cleaning',
  error: 'Alert',
  feeding: 'Feeding',
  // A fountain's kinds. Without these the pill rendered the raw lowercase
  // string, so every W7H row was the one row on the page not in title case.
  drinking: 'Drinking',
  system: 'System',
};
const KIND_CLASS = { toilet_visit: 'visit', pet: 'pet', motion: 'pet', error: 'error' };
const kindTag = s => {
  const tag = KIND_TAG[s.event_kind] || (s.event_kind || 'event').replace(/_/g, ' ');
  return `<span class="tl-kind ${KIND_CLASS[s.event_kind] || ''}">${esc(tag)}</span>`;
};

const shownAt = s => s.display_ts ?? s.ts;
const hhmm = ts =>
  new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
const isPassing = s => s.event_kind === 'pet' || s.event_kind === 'motion';
// A feeder's `feeding` sessions are two things: an animal at the bowl, and the
// machine serving. The label is ours (`events/codes.py`), and a test holds the
// two families to it.
const isEating = s => s.event_kind === 'feeding' && /^Eating/.test(s.label || '');

// How a serving ended, in the words of `codes.FEED_RESULT` (same test).
const isMissed = s => /skipped|failed|blocked/.test(s.label || '');
const isServing = s => s.event_kind === 'feeding' && !isEating(s) && !/started/.test(s.label || '');

function lasted(sec) {
  const n = Math.round(sec);
  return n < 60 ? n + 's' : Math.floor(n / 60) + 'm ' + String(n % 60).padStart(2, '0') + 's';
}

// Every fact about the episode reads the same way: "label <b>value</b>",
// separated by · and kept unbreakable — the line used to wrap between "2.07"
// and "kg", which reads as two different numbers at a glance.
//
// The server-decoded facts (waste weight, litter level, yowling) are not a
// different KIND of thing from the duration and weight beside them: they are
// all just what this visit was. Anything less certain stays behind Debug.
function factsHtml(s) {
  const facts = [];
  if (s.kind === 'visit') {
    if (s.duration_sec != null) facts.push(`spent <b>${lasted(s.duration_sec)}</b>`);
    if (s.weight != null) facts.push(`weighed <b>${(s.weight / 1000).toFixed(2)} kg</b>`);
  } else if (isEating(s) && s.duration_sec) {
    facts.push(`for <b>${lasted(s.duration_sec)}</b>`);
  }
  for (const b of s.bits || []) {
    // "waste 42 g" / "litter 40%" / "yowled 12s" — bold from the first digit,
    // matching the pattern above. A bit with no number ("waste", "yowled")
    // has nothing to bold and is printed as-is.
    const m = String(b).match(/^(\D+?)\s+(\d.*)$/);
    facts.push(m ? `${esc(m[1])} <b>${esc(m[2])}</b>` : esc(b));
  }
  // What to try about a fault: a sentence, so it wraps like one.
  const advice = s.advice ? [`<span>${esc(s.advice)}</span>`] : [];
  return [...facts.map(f => `<span class="tl-nb">${f}</span>`), ...advice].join(' · ');
}

// What a session was, said of the animal when the device named it and as the
// device's own event when it did not. The label stays for anything else.
const what = s => (s.kind === 'visit' ? 'Litter box visit' : s.label || 'Event');
function titleHtml(s) {
  if (!s.pet_name) return `<b>${esc(what(s))}</b>`;
  const did =
    s.kind === 'visit'
      ? 'used the litter box'
      : isEating(s)
        ? 'ate'
        : isPassing(s)
          ? 'came by'
          : what(s).toLowerCase();
  return `<b>${esc(s.pet_name)}</b> ${esc(did)}`;
}
const avatar = s =>
  s.pet_photo_url
    ? `<img class="tl-av hide-on-error" src="${BASE}${esc(s.pet_photo_url)}" alt="">`
    : '';

function picture(s) {
  const m = s.media || {};
  const still = m.snapshot_url || m.highlight_url || m.playback_url;
  const film = m.highlight_url || m.preview_url || m.playback_url;
  if (!still)
    return m.video_pending ? '<span class="tl-pic"><span class="tl-spin"></span></span>' : '';
  return `<span class="tl-pic"><img class="hide-on-error" loading="lazy" src="${esc(thumbUrl(still))}" alt="">${film ? `<span class="tl-film">${icon('play')}</span>` : ''}</span>`;
}

// A row is a link to itself, so what is open is in the address: the phone's
// Back button closes the details instead of leaving the Timeline.
function rowHtml(s, { open, devices }) {
  const facts = factsHtml(s);
  return `<a class="tl-item${open === s.id ? ' on' : ''}" href="#timeline/${esc(s.id)}">
    <time>${esc(hhmm(shownAt(s)))}</time>
    ${picture(s)}
    <span class="tl-txt"><span>${avatar(s)}${titleHtml(s)}</span>${
      facts || devices
        ? `<small>${[facts, devices ? esc(s.device_name || '') : ''].filter(Boolean).join(' · ')}</small>`
        : ''
    }</span>
    ${kindTag(s)}</a>`;
}

const PARTS = [
  [18, 'evening', 'Evening'],
  [12, 'afternoon', 'Afternoon'],
  [6, 'morning', 'Morning'],
  [0, 'night', 'Night'],
];
// By the time shown, unless that is in another day than the one the server filed
// it under: a feeder whose clock is two seconds ahead closes this evening's list
// with a row at 00:00, which is not this day's night.
function partOf(s) {
  const shown = new Date(shownAt(s) * 1000);
  const filed = new Date(s.ts * 1000);
  const at = shown.toDateString() === filed.toDateString() ? shown : filed;
  return PARTS.find(([from]) => at.getHours() >= from);
}

// "Jazzy and Louki", then whoever the camera could not name.
function whoHtml(run) {
  const named = new Map(run.filter(s => s.pet_name).map(s => [s.pet_name, s]));
  const names = [...named.values()].map(s => `${avatar(s)}<b>${esc(s.pet_name)}</b>`);
  if (run.some(s => !s.pet_name)) names.push(names.length ? 'others' : '<b>Someone</b>');
  return names.length > 1 ? names.slice(0, -1).join(', ') + ' and ' + names.at(-1) : names[0];
}

// The day, newest first, as keyed items: a heading per part of the day, a row
// per session, and one folded row for animals that kept walking past a camera. The key of a fold is its OLDEST passage, which stays the same while
// new ones are added on top of it, so an open one stays open.
function dayItems(sessions, view) {
  const items = [];
  const list = [...sessions].sort((a, b) => shownAt(b) - shownAt(a));
  let part = null;
  for (let i = 0; i < list.length; i++) {
    const s = list[i];
    const p = partOf(s);
    if (p !== part) {
      part = p;
      items.push({ key: 'h-' + p[1], html: `<h3 class="tl-part">${p[2]}</h3>` });
    }
    const run = [s];
    while (
      isPassing(s) &&
      list[i + 1] &&
      list[i + 1].event_kind === s.event_kind &&
      list[i + 1].device_id === s.device_id &&
      partOf(list[i + 1]) === p
    )
      run.push(list[++i]);
    if (run.length === 1) {
      items.push({ key: 's' + s.id, html: rowHtml(s, view) });
      continue;
    }
    const oldest = run[run.length - 1];
    const who = whoHtml(run);
    const isOpen = view.folds.has(oldest.id) || run.some(x => x.id === view.named);
    items.push({
      key: 'g' + oldest.id,
      html: `<details class="tl-fold" data-toggle="tl-fold" data-id="${esc(oldest.id)}" ${isOpen ? 'open' : ''}>
        <summary class="tl-item"><time>${esc(hhmm(shownAt(s)))}</time>${picture(s)}
          <span class="tl-txt"><span>${who} came by ${run.length} times</span><small>since ${esc(hhmm(shownAt(oldest)))}</small></span>
          <span class="tl-show">Show ${run.length}</span></summary>
        ${run.map(x => rowHtml(x, view)).join('')}</details>`,
    });
  }
  return items;
}

const plural = (n, one, many) => `<b>${n}</b> ${n === 1 ? one : many}`;

/** One pet's day in a few words, from its sessions; '' when it did nothing. */
function petDay(of) {
  const count = f => of.filter(f).length;
  const [meals, drinks, visits] = [
    count(isEating),
    count(s => s.event_kind === 'drinking'),
    count(s => s.kind === 'visit'),
  ];
  const weighed = of.filter(s => s.kind === 'visit' && s.weight != null);
  const last = weighed.sort((a, b) => shownAt(b) - shownAt(a))[0];
  return [
    meals && 'ate ' + plural(meals, 'time', 'times'),
    drinks && 'drank ' + plural(drinks, 'time', 'times'),
    visits && plural(visits, 'litter visit', 'litter visits'),
    last && `<b>${(last.weight / 1000).toFixed(2)} kg</b>`,
  ]
    .filter(Boolean)
    .join(' · ');
}

// A day in a few numbers, counted from the very sessions listed below it. Not
// shown under a kind filter, where the sessions left would count a partial day
// and call it the day.
function summaryHtml(sessions) {
  const pets = new Map();
  for (const s of sessions) {
    if (!s.pet_name) continue;
    if (!pets.has(s.pet_name)) pets.set(s.pet_name, []);
    pets.get(s.pet_name).push(s);
  }
  const tiles = [];
  for (const [name, of] of pets) {
    const text = petDay(of);
    if (!text) continue;
    const photo = of.find(s => s.pet_photo_url);
    tiles.push(
      `<div class="reading"><div class="t-k">${photo ? avatar(photo) : ''}${esc(name)}</div><div class="tl-sum">${text}</div></div>`,
    );
  }
  const servings = sessions.filter(isServing);
  const missed = servings.filter(isMissed).length;
  const served = servings.length - missed;
  const passed = sessions.filter(isPassing).length;
  if (servings.length)
    tiles.push(
      `<div class="reading"><div class="t-k">Feeder</div><div class="tl-sum">served ${plural(served, 'time', 'times')}${missed ? ' · ' + plural(missed, 'not served', 'not served') : ''}</div></div>`,
    );
  if (passed)
    tiles.push(
      `<div class="reading"><div class="t-k">Camera</div><div class="tl-sum">seen ${plural(passed, 'time', 'times')}</div></div>`,
    );
  return tiles.length ? `<div class="readings">${tiles.join('')}</div>` : '';
}

export { dayItems, summaryHtml, petDay, factsHtml, kindTag, avatar, titleHtml, what, shownAt };
