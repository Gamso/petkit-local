import { BASE, api, clock, esc } from './core.js';
import { onAction, onChange, onToggle } from './delegate.js';
import { icon } from './icons.js';
import { mediaThumbs, mediaUrl, observeLazyVideos, thumbUrl, _has } from './media.js';
import { parts } from './route.js';
import {
  dayItems,
  isPassing,
  summaryHtml,
  factsHtml,
  kindTag,
  avatar,
  titleHtml,
  what,
  shownAt,
} from './timeline_view.js';

// ---------------- Timeline ----------------
let TL_DATE = null,
  TL_FILTER = 'all',
  TL_DEVICE = '',
  TL_PET = '';
//: The day on screen, for the details pane, and the folded rows opened by hand.
let TL_SESSIONS = [],
  TL_PETS = [];
const TL_FOLDS = new Set();
// Debug state lives at module scope on purpose. A card whose data changed is
// rebuilt from markup (see `reconcile`), so anything held on its elements is
// lost — but a global survives, and detailsHtml() re-renders open panels
// straight from the cache. An event's content never changes after ingest, so
// caching it for the session is safe and means a live refresh costs no
// requests and shows no flicker. A card whose data did NOT change is reused
// untouched, which is what keeps a panel opened by `toggleDebug` open.
let TL_DEBUG = false;
const TL_DBG_OPEN = new Set();
const TL_DBG_CACHE = new Map();
try {
  TL_DEBUG = localStorage.getItem('tlDebug') === '1';
} catch (_) {
  /* private mode */
}
// The server cuts a timeline day at LOCAL midnight, so "today" here must mean
// the same thing. toISOString() is UTC, so east of Greenwich it named
// tomorrow's date late in the evening and yesterday's just after midnight —
// the date picker and the data it fetched disagreed about which day it was.
function todayLocal() {
  const d = new Date();
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

// A pet filter chip, carrying the same mugshot the cards below it show — the
// first registered face, which is what `_pet_badge` uses server-side. A photo
// that fails to load hides itself rather than leaving a broken-image glyph in
// the middle of the chip.
function petChip(p) {
  const face = (p.faces || [])[0];
  return `<button class="chip-btn${String(p.id) === TL_PET ? ' on' : ''}" data-action="tl-pet" data-k="${esc(p.id)}">${
    face
      ? `<img class="chip-av hide-on-error" src="${BASE}${esc(face.url)}" alt="">`
      : '<span class="chip-av chip-av-none">🐾</span>'
  }${esc(p.name)}</button>`;
}

// --- rendering without tearing the view down -------------------------------
//
// loadTimeline runs 400ms after EVERY websocket event and media frame, so on
// an install with several talkative devices it runs continuously. Replacing
// #timelineView wholesale meant a playing <video> restarted, an open
// <details> collapsed the instant it was opened, and a <select> held open by
// the pointer closed underneath it — reported from a four-device install and
// invisible on a quiet one, where the same code runs a handful of times a day.
//
// Two rules keep it usable, and the second matters as much as the first:
// reconcile the cards by id and REUSE the node when its markup is unchanged,
// and never write to the DOM unless the value actually differs. Reassigning a
// count to the number it already held is what closes an open dropdown.

/** Assign only on change — see the note above about writing to a live DOM. */
function setText(el, text) {
  if (el && el.textContent !== text) el.textContent = text;
}
function setFlag(el, cls, on) {
  if (el && el.classList.contains(cls) !== on) el.classList.toggle(cls, on);
}

function setPressed(el, on) {
  setFlag(el, 'on', on);
  if (el.getAttribute('aria-pressed') !== String(on)) el.setAttribute('aria-pressed', String(on));
}

//: Last markup rendered per card id, so an unchanged card can be left alone.
//: Keyed the same way `reconcile` keys the DOM, and pruned with it.
const TL_CARD_HTML = new Map();

/** Move any still-valid <video> from the old details into their replacement.
 *
 * Details that changed at all are rebuilt from HTML, which would restart a
 * video that is playing and whose source did not change. Matching on `data-src`
 * keeps the element itself, playback position included. Moving one pauses it,
 * so the caller plays the ones returned once they are back in the page.
 */
function adoptVideos(oldCard, fresh) {
  const mine = new Map();
  const playing = [];
  oldCard.querySelectorAll('video[data-src]').forEach(v => {
    mine.set(v.dataset.src, v);
    if (!v.paused) playing.push(v);
  });
  fresh.querySelectorAll('video[data-src]').forEach(v => {
    const kept = mine.get(v.dataset.src);
    if (kept) v.replaceWith(kept);
  });
  return playing;
}

/** Make `container`'s children match `items`, reusing every unchanged node.
 *
 * `appendChild` MOVES an existing node rather than copying it, so walking the
 * new order and appending each node both orders the list and preserves the
 * nodes that were kept.
 */
function reconcile(container, items) {
  const existing = new Map();
  for (const el of Array.from(container.children)) {
    const k = el.dataset && el.dataset.tlkey;
    if (k) existing.set(k, el);
    else el.remove();
  }
  for (const { key, html } of items) {
    let node = existing.get(key);
    if (node && TL_CARD_HTML.get(key) === html) {
      existing.delete(key);
    } else {
      const tmp = document.createElement('div');
      tmp.innerHTML = html;
      const fresh = tmp.firstElementChild;
      if (!fresh) continue;
      fresh.dataset.tlkey = key;
      if (node) {
        existing.delete(key);
        node.remove();
      }
      node = fresh;
      TL_CARD_HTML.set(key, html);
    }
    container.appendChild(node);
  }
  for (const [k, el] of existing) {
    el.remove();
    TL_CARD_HTML.delete(k);
  }
}

// One chip per bucket `sessions.filter_counts` fills. Feeding, drinking and
// cleaning used to have no chip, so a feeder's and a fountain's cards belonged
// to no filter at all — visible under "All" and unreachable from anywhere else.
const TL_FILTERS = [
  ['all', 'All'],
  ['pet', 'Pet'],
  ['toileting', 'Toileting'],
  ['feeding', 'Feeding'],
  ['drinking', 'Drinking'],
  ['cleaning', 'Cleaning'],
  ['health_alert', 'Health Alert'],
  ['fault', 'Faults'],
];

// Which chips are worth the width. A device family that produced nothing today
// contributes a permanent zero, and eight of those pushed the row off the edge
// of the card — so a chip with no events is only shown while it is the one
// selected, which it has to be or you could not get back off it.
function visibleFilters(counts) {
  return TL_FILTERS.filter(([k]) => k === 'all' || k === TL_FILTER || (counts && counts[k]));
}

function controlsHtml(ds, pets, counts) {
  return `<div class="tl-controls" data-tlkey="controls">
    <div class="tl-day">
      <button class="act" data-action="tl-shift" data-n="-1" aria-label="Previous day">${icon('back')}</button>
      <h2 id="tlTitle"></h2>
      <button class="act tl-fwd" id="tlNext" data-action="tl-shift" data-n="1" aria-label="Next day">${icon('back')}</button>
      <input type="date" id="tlDate" value="${esc(TL_DATE)}" data-change="tl-date" aria-label="Go to a day">
      <span class="grow"></span>
      ${
        ds.length > 1
          ? `<select id="tlDevice" data-change="tl-device" aria-label="Device">
        <option value="">All devices</option>
        ${ds.map(d => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join('')}
      </select>`
          : ''
      }
    </div>
    <div class="tl-filterbar">
      ${
        pets.length
          ? `<div class="chips" role="group" aria-label="Filter by pet">
        <button class="chip-btn" data-action="tl-pet" data-k="">All pets</button>
        ${pets.map(petChip).join('')}
      </div>`
          : ''
      }
      <div class="chips" role="group" aria-label="Filter by kind">
        ${visibleFilters(counts)
          .map(
            ([k, label]) =>
              `<button class="chip-btn" data-action="tl-filter" data-k="${k}">${esc(label)}<span class="chip-n"></span></button>`,
          )
          .join('')}
      </div>
      <span class="grow"></span>
      <label class="mut tl-dbgtog"><input type="checkbox" data-change="tl-debug"> Debug info</label>
    </div>
  </div>`;
}

/** "Today", "Yesterday", or the day itself. */
// The last day something happened, so an empty one is not a dead end.
function emptyDay(last) {
  if (TL_FILTER !== 'all')
    return '<div class="card"><p class="mut">Nothing of this kind on this day.</p></div>';
  return `<div class="card tl-none"><p class="mut">No activity on this day.</p>${
    last
      ? `<p>Last event before it: <b>${esc(dayTitle(last.date))}</b> at ${esc(clock(last.ts))}</p>
      <button class="act" data-action="tl-goto" data-k="${esc(last.date)}">Go to that day</button>`
      : ''
  }</div>`;
}

function dayTitle(iso) {
  const day = new Date(iso + 'T12:00:00');
  const ago = Math.round((new Date(todayLocal() + 'T12:00:00') - day) / 86400000);
  if (ago === 0) return 'Today';
  if (ago === 1) return 'Yesterday';
  return day.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' });
}

/** Bring the controls up to date without replacing any of them.
 *
 * The selected-state and the counts change on every refresh; the option list
 * and the pet chips almost never do. Rebuilding the card for a count would
 * close the device dropdown mid-click, which is exactly the reported bug.
 */
function patchControls(card, data) {
  const date = card.querySelector('#tlDate');
  if (date && date.value !== TL_DATE) date.value = TL_DATE;
  setText(card.querySelector('#tlTitle'), dayTitle(TL_DATE));
  const next = card.querySelector('#tlNext');
  if (next) {
    const stop = TL_DATE >= todayLocal();
    if (next.disabled !== stop) next.disabled = stop;
  }
  const sel = card.querySelector('#tlDevice');
  if (sel && sel.value !== TL_DEVICE) sel.value = TL_DEVICE;
  const dbg = card.querySelector('input[data-change="tl-debug"]');
  if (dbg && dbg.checked !== TL_DEBUG) dbg.checked = TL_DEBUG;
  card.querySelectorAll('[data-action="tl-pet"]').forEach(b => {
    setPressed(b, (b.dataset.k || '') === TL_PET);
  });
  card.querySelectorAll('[data-action="tl-filter"]').forEach(b => {
    setPressed(b, b.dataset.k === TL_FILTER);
    setText(b.querySelector('.chip-n'), String(data.counts[b.dataset.k] ?? 0));
  });
}

async function loadTimeline() {
  if (!TL_DATE) TL_DATE = todayLocal();
  const [ds, pd] = await Promise.all([api('devices'), api('pets').catch(() => ({}))]);
  const pets = pd.pets || [];
  // A pet that has been deleted must not keep filtering the view to nothing.
  if (TL_PET && !pets.some(p => String(p.id) === TL_PET)) TL_PET = '';
  const q = new URLSearchParams({ filter: TL_FILTER, date: TL_DATE });
  if (TL_DEVICE) q.set('device', TL_DEVICE);
  if (TL_PET) q.set('pet', TL_PET);
  const data = await api('timeline?' + q.toString());
  const v = document.getElementById('timelineView');

  let controls = v.querySelector('[data-tlkey="controls"]');
  // Only the option list and the chip set justify rebuilding this card; the
  // selections and counts are patched in place below.
  const shape = controlsHtml(ds, pets, data.counts);
  if (!controls || TL_CARD_HTML.get('controls') !== shape) {
    const tmp = document.createElement('div');
    tmp.innerHTML = shape;
    const fresh = tmp.firstElementChild;
    if (controls) controls.replaceWith(fresh);
    else v.prepend(fresh);
    controls = fresh;
    TL_CARD_HTML.set('controls', shape);
  }
  patchControls(controls, data);

  // Under the controls: the day in numbers, then the list with the details of
  // one row beside it (over it, on a phone).
  let list = v.querySelector('#tlBody');
  if (!list) {
    list = document.createElement('div');
    list.id = 'tlBody';
    list.innerHTML =
      '<div id="tlSummary"></div><div class="tl-cols"><div id="tlList"></div><aside id="tlSide" aria-label="Details"></aside></div>';
    v.appendChild(list);
  }
  // The container ships with a "…" placeholder in index.html, and it is a TEXT
  // node. Reassigning innerHTML used to wipe it; inserting our own elements
  // beside it does not, so it sat between the controls and the first card.
  // Anything here that is not ours is left over from before we owned the view.
  for (const node of [...v.childNodes]) {
    if (node !== controls && node !== list) node.remove();
  }
  TL_SESSIONS = data.sessions || [];
  TL_PETS = pets;
  setMarkup(
    list.querySelector('#tlSummary'),
    TL_FILTER === 'all'
      ? summaryHtml(TL_SESSIONS, TL_DATE === todayLocal() ? new Date() : null)
      : '',
  );
  // Only worth repeating the device name per row when there's more than one.
  const s = selected();
  // A phone shows the list alone until a row is opened, so none is marked.
  const beside = window.matchMedia('(min-width: 761px)').matches;
  const view = {
    open: s && (beside || named() === s.id) ? s.id : null,
    named: named(),
    folds: TL_FOLDS,
    devices: ds.length > 1 && !TL_DEVICE,
  };
  const items = TL_SESSIONS.length
    ? dayItems(TL_SESSIONS, view)
    : [
        {
          key: 'empty',
          html: emptyDay(data.previous),
        },
      ];
  reconcile(list.querySelector('#tlList'), items);
  showDetails(s);
  observeLazyVideos();
}

/** Rewrite an element only when its markup changed, keeping its videos. */
function setMarkup(el, html) {
  if (el._html === html) return;
  const fresh = document.createElement('div');
  fresh.innerHTML = html;
  const playing = adoptVideos(el, fresh);
  el.replaceChildren(...fresh.childNodes);
  el._html = html;
  playing.forEach(p => p.isConnected && p.play().catch(() => {}));
}

// ---------------- the details of one row ----------------
// `#timeline/<id>` names it. With none named, a wide screen shows the newest one
// that has something to look at; a phone shows the list alone.
const named = () => {
  const [tab, id] = parts();
  return tab === 'timeline' && id ? Number(id) : null;
};
function selected() {
  const id = named();
  const asked = TL_SESSIONS.find(s => s.id === id);
  if (asked) return asked;
  const filmed = TL_SESSIONS.filter(s => s.media && _has(s.media)).sort(
    (a, b) => shownAt(b) - shownAt(a),
  );
  // Not a passage, which the list keeps folded, unless there is nothing else.
  return filmed.find(s => !isPassing(s)) || filmed[0] || null;
}
//: Which of a session's videos is shown, by session id.
const TL_SOURCE = new Map();
function showDetails(s) {
  const side = document.getElementById('tlSide');
  if (!side) return;
  setFlag(side, 'open', !!s && named() === s.id);
  setMarkup(side, s ? detailsHtml(s) : '');
}
const redrawDetails = () => {
  showDetails(selected());
  observeLazyVideos();
};
onAction('tl-source', el => {
  TL_SOURCE.set(Number(el.dataset.id), el.dataset.k);
  redrawDetails();
});
onToggle('tl-fold', el => {
  const id = Number(el.dataset.id);
  if (el.open) TL_FOLDS.add(id);
  else TL_FOLDS.delete(id);
});

function playerHtml(s) {
  const m = s.media || {};
  const sources = [
    ['Recording', m.playback_url],
    ['Timelapse', m.preview_url],
    ['Clip', m.highlight_url],
  ].filter(([, url]) => url);
  if (!sources.length) {
    if (m.snapshot_url)
      return `<img class="tl-film-box hide-on-error" src="${esc(mediaUrl(m.snapshot_url))}" alt="">${m.video_pending ? '<p class="mut">The video is still being put together.</p>' : ''}`;
    return m.video_pending
      ? '<div class="tl-film-box tl-wait"><span class="tl-spin"></span>Video processing…</div>'
      : '';
  }
  const pick = sources.find(([k]) => k === TL_SOURCE.get(s.id)) || sources[0];
  const poster = thumbUrl(m.snapshot_url || pick[1]);
  return `<video class="tl-film-box" controls playsinline preload="none" data-src="${esc(mediaUrl(pick[1]))}" src="${esc(mediaUrl(pick[1]))}" poster="${esc(poster)}"></video>
    ${
      sources.length > 1
        ? `<div class="chips tl-sources" role="group" aria-label="Video">${sources
            .map(
              ([k]) =>
                `<button class="chip-btn${k === pick[0] ? ' on' : ''}" aria-pressed="${k === pick[0]}" data-action="tl-source" data-id="${esc(s.id)}" data-k="${k}">${k}</button>`,
            )
            .join('')}</div>`
        : ''
    }
    ${m.video_pending ? '<p class="mut">The full recording is still being put together.</p>' : ''}`;
}

//: Mirrors pets.js::MAX_FACES: past it the server refuses another photo.
const MAX_FACES = 6;
function facePhotoHtml(s) {
  const still = s.media && s.media.snapshot_url;
  if (!still) return '';
  const open = TL_PETS.filter(p => (p.faces || []).length < MAX_FACES);
  const [mine] = open.filter(p => p.id === s.pet_id);
  // Named, it can only be that pet's; unnamed, whoever is looking knows best.
  const offered = mine ? [mine] : s.pet_id ? [] : open;
  return offered
    .map(
      p =>
        `<button class="act" data-action="crop-from" data-id="${esc(p.id)}" data-name="${esc(p.name)}" data-src="${esc(mediaUrl(still))}">Use as a photo of ${esc(p.name)}</button>`,
    )
    .join('');
}

function detailsHtml(s) {
  const m = s.media || {};
  const subs = s.sub_events || [];
  const steps = subs.filter(e => !e.detail),
    detail = subs.filter(e => e.detail);
  const row = e => tlRow(e.ts, esc(e.label || e.event_type || ''), e.media, e.id);
  const film = m.playback_url || m.preview_url || m.highlight_url || m.snapshot_url;
  const stills = mediaThumbs({ waste: m.waste, health: m.health });
  const facts = factsHtml(s);
  return `<a class="back tl-close" href="#timeline">${icon('back')}Timeline</a>
    ${playerHtml(s)}
    <h3>${avatar(s)}${titleHtml(s)} ${kindTag(s)}</h3>
    ${facts ? `<p class="tl-facts">${facts}</p>` : ''}
    <p class="mut">${esc(s.device_name || '')} · ${esc(new Date(shownAt(s) * 1000).toLocaleString())}</p>
    ${stills ? `<div class="tl-media">${stills}</div>` : ''}
    <div class="acts">${film ? `<a class="act" href="${esc(mediaUrl(film))}" download>Download</a>` : ''}${facePhotoHtml(s)}</div>
    ${TL_DEBUG ? tlRow(shownAt(s), esc(what(s)), null, s.id) : ''}
    ${steps.map(row).join('')}
    ${detail.length ? `<details class="tl-more" ${TL_DEBUG ? 'open' : ''}><summary>show ${detail.length} more step${detail.length > 1 ? 's' : ''}</summary>${detail.map(row).join('')}</details>` : ''}`;
}

function tlShiftDay(n) {
  const d = new Date(TL_DATE + 'T00:00:00Z');
  d.setUTCDate(d.getUTCDate() + n);
  TL_DATE = d.toISOString().slice(0, 10);
  loadTimeline();
}
function tlSetDate(v) {
  TL_DATE = v;
  loadTimeline();
}
function tlSetFilter(k) {
  TL_FILTER = k;
  loadTimeline();
}
function tlSetDevice(v) {
  TL_DEVICE = v;
  loadTimeline();
}
onAction('tl-shift', el => tlShiftDay(Number(el.dataset.n)));
onAction('tl-filter', el => tlSetFilter(el.dataset.k));
onChange('tl-date', el => tlSetDate(el.value));
onAction('tl-goto', el => tlSetDate(el.dataset.k));
onChange('tl-device', el => tlSetDevice(el.value));
onAction('tl-pet', el => {
  TL_PET = el.dataset.k;
  loadTimeline();
});
onChange('tl-debug', el => {
  TL_DEBUG = el.checked;
  if (!TL_DEBUG) TL_DBG_OPEN.clear();
  try {
    localStorage.setItem('tlDebug', TL_DEBUG ? '1' : '0');
  } catch (_) {}
  loadTimeline();
});
onAction('tl-dbg', el => toggleDebug(Number(el.dataset.id)));

function hhmmss(ts) {
  return ts ? new Date(ts * 1000).toLocaleTimeString() : '';
}

// One step of an episode: its time, its title, and any media below it. In debug
// mode it also carries an "i" toggle, and the panel that opens is emitted as a
// SIBLING of the row: the row is a two-column grid, so a panel nested inside it
// would be trapped in the narrow content column.
function tlRow(ts, titleHtml, media, id) {
  const dbg = TL_DEBUG && id != null;
  return `<div class="tl-row">
    <div class="tl-t">${hhmmss(ts)}</div>
    <div>${titleHtml}${dbg ? ` <button class="tl-dbgbtn" data-action="tl-dbg" data-id="${esc(id)}" title="Show what the device actually reported">i</button>` : ''}${media && _has(media) ? `<div class="tl-media">${mediaThumbs(media)}</div>` : ''}</div>
  </div>${dbg ? `<div class="tl-dbg" data-dbg="${esc(id)}">${TL_DBG_OPEN.has(id) ? dbgBody(TL_DBG_CACHE.get(id)) : ''}</div>` : ''}`;
}

async function toggleDebug(id) {
  const box = document.querySelector(`[data-dbg="${CSS.escape(String(id))}"]`);
  if (!box) return;
  if (TL_DBG_OPEN.has(id)) {
    TL_DBG_OPEN.delete(id);
    box.innerHTML = '';
    return;
  }
  TL_DBG_OPEN.add(id);
  if (TL_DBG_CACHE.has(id)) {
    box.innerHTML = dbgBody(TL_DBG_CACHE.get(id));
    return;
  }
  box.innerHTML = '<p class="mut">loading…</p>';
  const d = await api('timeline/' + id);
  TL_DBG_CACHE.set(id, d);
  // The whole view may have been re-rendered while the request was in flight,
  // so re-find the container instead of writing into a detached node — and
  // check the panel is still meant to be open, in case it was toggled shut.
  const live = document.querySelector(`[data-dbg="${CSS.escape(String(id))}"]`);
  if (live && TL_DBG_OPEN.has(id)) live.innerHTML = dbgBody(d);
}

// A decoded field's grade is the honest part of this panel: it says whether we
// are reading a value we have confirmed, one we inferred from captures, one
// the firmware names but we have never seen, or one we are passing through
// without understanding it at all.
function dbgGrade(g) {
  return `<span class="tl-grade ${esc(g || 'unknown')}">${esc(g || 'unknown')}</span>`;
}

// A timestamp row is rendered HERE, from its raw epoch, so the whole page
// speaks one timezone: the reader's. The server's own formatting uses the
// container's zone, which on an install running UTC put "12:19:58 +0000" one
// row below a card headed "2:20:19 PM" — the same instant, described twice,
// two hours apart. Anything the server did not flag keeps its rendered text.
function fieldText(f) {
  if (!f.epoch) return f.text;
  const n = Number(f.raw);
  return Number.isFinite(n) && n > 0 ? new Date(n * 1000).toLocaleString() : f.text;
}

function dbgBody(d) {
  if (!d) return '<p class="mut">loading…</p>';
  if (d.error) return `<p class="mut">${esc(d.error)}</p>`;
  const e = d.event || {},
    c = d.code;

  const decoded = (d.decoded || [])
    .map(
      f =>
        `<tr>
      <td>${esc(f.label)}</td><td><b>${esc(fieldText(f))}</b></td>
      <td class="mut"><code>${esc(JSON.stringify(f.raw))}</code></td>
      <td>${dbgGrade(f.grade)}</td></tr>` +
        (f.note
          ? `<tr class="tl-note"><td></td><td colspan="3" class="mut">${esc(f.note)}</td></tr>`
          : ''),
    )
    .join('');

  const meta = [
    ['Event id', e.id],
    ['Code', e.event_type],
    ['Kind', e.event_kind],
    ['Transport', e.source],
    ['Device', [e.device_id, e.device_type].filter(Boolean).join(' · ')],
    ['Received', e.ts ? new Date(e.ts * 1000).toLocaleString() : ''],
    ['Episode', e.related_event],
    ['Parent episode', e.parent_event],
    ['Dedup key', e.event_uid],
    // Reported vs resolved. A ref with no pet means the box is still matching
    // against faces cached from PetKit's cloud — bind it in the Pets tab.
    ['Reported pet id', e.pet_ref],
    ['Pet', e.pet_name || e.pet_id],
    ['Match score', e.score],
  ]
    .filter(([, v]) => v !== null && v !== undefined && v !== '')
    .map(([k, v]) => `<tr><td>${esc(k)}</td><td colspan="3"><code>${esc(v)}</code></td></tr>`)
    .join('');

  const codeBlock = c
    ? `<table class="tl-dbgt">
      <tr><td>Means</td><td colspan="2"><b>${esc(c.label)}</b></td><td>${dbgGrade(c.grade)}</td></tr>
      ${c.firmware ? `<tr><td>Firmware</td><td colspan="3"><code>${esc(c.firmware)}</code></td></tr>` : ''}
      ${c.note ? `<tr class="tl-note"><td></td><td colspan="3" class="mut">${esc(c.note)}</td></tr>` : ''}
    </table>`
    : '<p class="mut">This code is in no table yet — it will read as a bare "Event N".</p>';

  return `<div class="tl-dbgin">
    <h4>What this code means</h4>${codeBlock}
    <h4>Decoded payload</h4>${
      decoded
        ? `<table class="tl-dbgt">${decoded}</table>`
        : '<p class="mut">The device sent no content.</p>'
    }
    <h4>Event record</h4><table class="tl-dbgt">${meta}</table>
    <details class="adv"><summary>Raw content JSON</summary><pre>${esc(JSON.stringify(d.content || {}, null, 2))}</pre></details>
    <details class="adv"><summary>Raw state snapshot</summary><pre>${esc(JSON.stringify(d.state || {}, null, 2))}</pre></details>
  </div>`;
}

let _timelineT = null;
function scheduleTimeline() {
  const tab = document.getElementById('tab-timeline');
  if (!tab || tab.classList.contains('hidden')) return; // not looking at it — nothing to refresh
  clearTimeout(_timelineT);
  _timelineT = setTimeout(loadTimeline, 400);
}

export { loadTimeline, scheduleTimeline };
