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
// The feeder doing as it was told (surplus control), not a fault.
const isHeld = s => /bowl not empty/.test(s.label || '');
const isShort = s => /incomplete/.test(s.label || '');
const isServing = s => s.event_kind === 'feeding' && !isEating(s) && !/started/.test(s.label || '');

function lasted(sec) {
  const n = Math.round(sec);
  return n < 60 ? n + 's' : Math.floor(n / 60) + 'm ' + String(n % 60).padStart(2, '0') + 's';
}

// "3 portions (1 + 2)". Only a dual hopper counts in portions: a single one
// reports in a unit of its own (`events/sessions.py::served_amounts`). Nothing
// for a meal that put out nothing, which its label already says.
function portionsHtml(served) {
  if (!served || !served.total || (served.hopper1 == null && served.hopper2 == null)) return '';
  const each = [served.hopper1, served.hopper2].map(n => (n == null ? '?' : Number(n)));
  return `${plural(Number(served.total), 'portion', 'portions')} (${each.join(' + ')})`;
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
  const portions = portionsHtml(s.served);
  if (portions) facts.push(portions);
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
function placedAt(s) {
  const shown = new Date(shownAt(s) * 1000);
  const filed = new Date(s.ts * 1000);
  return shown.toDateString() === filed.toDateString() ? shown : filed;
}
const partOf = s => PARTS.find(([from]) => placedAt(s).getHours() >= from);

// The fold of a whole day's passages, among folds named by a session's id.
const SEEN_FOLD = 0;

// "Jazzy and Louki", then whoever the camera could not name.
function whoHtml(run) {
  const named = new Map(run.filter(s => s.pet_name).map(s => [s.pet_name, s]));
  const names = [...named.values()].map(s => `${avatar(s)}<b>${esc(s.pet_name)}</b>`);
  if (run.some(s => !s.pet_name)) names.push(names.length ? 'others' : '<b>Someone</b>');
  return names.length > 1 ? names.slice(0, -1).join(', ') + ' and ' + names.at(-1) : names[0];
}

function foldHtml(run, { key, title, sub }, view) {
  const isOpen = view.folds.has(key) || run.some(x => x.id === view.named);
  return `<details class="tl-fold" data-toggle="tl-fold" data-id="${esc(key)}" ${isOpen ? 'open' : ''}>
        <summary class="tl-item"><time>${esc(hhmm(shownAt(run[0])))}</time>${picture(run[0])}
          <span class="tl-txt"><span>${title}</span><small>${sub}</small></span>
          <span class="tl-show">Show ${run.length}</span></summary>
        ${run.map(x => rowHtml(x, view)).join('')}</details>`;
}

// The day, newest first, as keyed items: a heading per part of the day and a row
// per session. Animals that only walked past a camera are most of a day's
// sessions and the least of its news, so they share one folded row at the end.
//
// A list of nothing else (the "Pet" filter) is laid out by part of the day too,
// with a folded row per run of passages. The key of such a fold is its OLDEST
// passage, which stays the same while new ones are added on top of it, so an
// open one stays open.
function dayItems(sessions, view) {
  const items = [];
  const all = [...sessions].sort((a, b) => shownAt(b) - shownAt(a));
  const rest = all.filter(s => !isPassing(s));
  const passages = rest.length ? all.filter(isPassing) : [];
  // One passage is a row like any other.
  const tucked = passages.length > 1;
  const list = tucked ? rest : all;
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
    items.push({
      key: 'g' + oldest.id,
      html: foldHtml(
        run,
        {
          key: oldest.id,
          title: `${whoHtml(run)} came by ${run.length} times`,
          sub: `since ${esc(hhmm(shownAt(oldest)))}`,
        },
        view,
      ),
    });
  }
  if (tucked) {
    items.push({ key: 'h-seen', html: '<h3 class="tl-part">Seen on camera</h3>' });
    items.push({
      key: 'seen',
      html: foldHtml(
        passages,
        {
          key: SEEN_FOLD,
          title: `${whoHtml(passages)} came by ${passages.length} times`,
          sub: `last at ${esc(hhmm(shownAt(passages[0])))}`,
        },
        view,
      ),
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

// What a mark on the ribbon is about, in the order the legend lists them.
const MARKS = [
  ['food', 'Food'],
  ['water', 'Water'],
  ['litter', 'Litter box'],
  ['held', 'Meal skipped, bowl not empty'],
  ['problem', 'Problem'],
  ['seen', 'Seen on camera'],
];
function markOf(s) {
  if (isPassing(s)) return 'seen';
  if (isServing(s) && isHeld(s)) return 'held';
  if (s.event_kind === 'error' || (isServing(s) && (isMissed(s) || isShort(s)))) return 'problem';
  if (s.event_kind === 'feeding') return isEating(s) || isServing(s) ? 'food' : null;
  if (s.event_kind === 'drinking') return 'water';
  return s.kind === 'visit' || s.event_kind === 'cleaning' ? 'litter' : null;
}
// Whether a session is something an animal did, rather than its device.
const isAnimal = s =>
  s.kind === 'visit' || isPassing(s) || isEating(s) || s.event_kind === 'drinking';

function servedText(of) {
  const servings = of.filter(isServing);
  const missed = servings.filter(isMissed).length;
  const short = servings.filter(isShort).length;
  if (!servings.length) return '';
  return [
    `served ${plural(servings.length - missed, 'time', 'times')}`,
    short && `<b>${short}</b> incomplete`,
    missed && `<b>${missed}</b> not served`,
  ]
    .filter(Boolean)
    .join(' · ');
}

const inDay = at => ((at.getHours() + at.getMinutes() / 60) / 24) * 100;

// A day at a glance: a line per pet, one for the animals nobody could name and
// one per device, each with its day in a few words and a mark per session where
// it happened. Counted from the very sessions listed below it, so it is not
// shown under a kind filter, where those left would count a partial day and call
// it the day. `now` is passed for today only: what is after it is not a quiet
// evening, it is an evening that has not happened.
//
// The unnamed share a line without being one animal, so it gives no weight.
//
// The marks are a shortcut to rows that are all in the list, so they are kept
// from the keyboard and from screen readers rather than read out 50 times.
function summaryHtml(sessions, now) {
  const lanes = new Map();
  const used = new Set();
  const oldestFirst = [...sessions].sort((a, b) => shownAt(a) - shownAt(b));
  for (const s of oldestFirst) {
    const mark = markOf(s);
    if (!mark) continue;
    used.add(mark);
    const [rank, name] = !isAnimal(s)
      ? [2, s.device_name || 'Device']
      : s.pet_name
        ? [0, s.pet_name]
        : [1, 'Not recognised'];
    const key = rank + name;
    if (!lanes.has(key)) lanes.set(key, { rank, name, of: [] });
    lanes.get(key).of.push(s);
  }
  if (!lanes.size) return '';
  const rows = [...lanes.values()]
    .sort((a, b) => a.rank - b.rank || a.name.localeCompare(b.name))
    .map(({ rank, name, of }) => {
      const seen = of.filter(isPassing).length;
      const text =
        rank === 2
          ? servedText(of)
          : petDay(rank === 1 ? of.map(s => ({ ...s, weight: null })) : of) ||
            `seen ${plural(seen, 'time', 'times')}`;
      const photo = rank === 0 && of.find(s => s.pet_photo_url);
      // Passages first and problems last: what matters most is never underneath.
      const above = s => ({ seen: 0, problem: 2 })[markOf(s)] ?? 1;
      const marks = [...of]
        .sort((a, b) => above(a) - above(b))
        .map(s => {
          const at = placedAt(s);
          const tip = [hhmm(at / 1000), rank === 0 ? name : '', what(s)].filter(Boolean).join(' ');
          return `<a class="rb-m ${markOf(s)}" tabindex="-1" href="#timeline/${esc(s.id)}" style="left:${inDay(at).toFixed(1)}%" title="${esc(tip)}"></a>`;
        })
        .join('');
      return `<div class="rb-lane"><div class="rb-who"><span>${photo ? avatar(photo) : ''}${esc(name)}</span>${text ? `<small>${text}</small>` : ''}</div>
        <div class="rb-track" aria-hidden="true">${marks}${now ? `<i class="rb-now" style="left:${inDay(now).toFixed(1)}%"></i>` : ''}</div></div>`;
    });
  const legend = MARKS.filter(([k]) => used.has(k)).map(
    ([k, label]) => `<span><i class="rb-k ${k}"></i>${label}</span>`,
  );
  return `<div class="card rb">${rows.join('')}
    <div class="rb-lane rb-axis" aria-hidden="true"><div class="rb-who"></div><div class="rb-hours">${[0, 6, 12, 18, 24].map(h => `<span style="left:${(h / 24) * 100}%">${String(h).padStart(2, '0')}:00</span>`).join('')}</div></div>
    <div class="rb-legend" aria-hidden="true">${legend.join('')}</div></div>`;
}

export {
  dayItems,
  summaryHtml,
  petDay,
  isPassing,
  factsHtml,
  kindTag,
  avatar,
  titleHtml,
  what,
  shownAt,
};
