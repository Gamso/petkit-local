"""How the Timeline lays a day out (`static/js/timeline_view.js`), run in node."""
import shutil
import subprocess
from pathlib import Path

import pytest

from petkit_local.events import codes
from tests.test_panel_script_loads import DOM_STUB

JS_DIR = Path(__file__).resolve().parent.parent / "petkit_local" / "web" / "static" / "js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

PRELUDE = f"""
await import({(JS_DIR / 'main.js').as_uri()!r});
const view = await import({(JS_DIR / 'timeline_view.js').as_uri()!r});
const check = (ok, what) => {{ if (!ok) throw new Error(what); }};
let id = 0;
const at = (h, m, extra) => ({{id: ++id, kind: 'x', device_id: 1, bits: [], media: null,
  ts: new Date(2026, 0, 5, h, m).getTime() / 1000, ...extra}});
const cat = (h, m, pet_name, extra = {{}}) => at(h, m, {{event_kind: 'pet', label: 'Pet detected', pet_name, ...extra}});
const eat = (h, m, pet_name) => at(h, m, {{event_kind: 'feeding', label: 'Eating done', pet_name, duration_sec: 163}});
const serve = (h, m, extra = {{}}) => at(h, m, {{event_kind: 'feeding', label: 'Feeding completed', ...extra}});
const day = (list, extra = {{}}) => view.dayItems(list, {{open: null, named: null, folds: new Set(), ...extra}});
"""


def _run(tmp_path, body: str) -> None:
    script = tmp_path / "t.mjs"
    script.write_text(DOM_STUB + PRELUDE + body + "\nconsole.log('OK');\n", encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert "OK" in r.stdout, r.stderr.strip()[-2000:]


def test_passages_in_a_row_become_one_row_that_stays_the_same_one(tmp_path):
    _run(tmp_path, """
// Nothing but passages, as under the "Pet" filter: they are the list.
const list = [cat(8, 0, 'Milo', {device_id: 2}), cat(9, 0, 'Milo'), cat(9, 5, null), cat(9, 9, 'Nala')];
let items = day(list);
check(items.map(i => i.key).join() === 'h-morning,g2,s1', items.map(i => i.key).join());
const fold = items.find(i => i.key === 'g2').html;
check(fold.includes('<b>Nala</b>') && fold.includes('<b>Milo</b> and others came by 3 times'), fold);
check(!/<details[^>]*open/.test(fold), 'folded by default');
// A new passage joins the row under the same key, so an open one stays open.
items = day([...list, cat(9, 12, 'Nala')], {folds: new Set([2])});
const grown = items.find(i => i.key === 'g2').html;
check(grown.includes('4 times') && /<details[^>]*open/.test(grown), 'grown and open');
// Opened from its address, a passage must be visible.
check(/<details[^>]*open/.test(day(list, {named: 3}).find(i => i.key === 'g2').html), 'named inside');
// Two cameras, or two parts of the day, are two stories.
check(day([cat(9, 0, 'Milo'), cat(9, 1, 'Milo', {device_id: 2})]).length === 3, 'devices');
check(day([cat(11, 59, 'Milo'), cat(12, 0, 'Milo')]).map(i => i.key[0]).join('') === 'hshs', 'parts');
""")


def test_passages_do_not_bury_the_day(tmp_path):
    _run(tmp_path, """
const list = [serve(8, 0), cat(9, 0, 'Milo'), cat(9, 5, null), eat(9, 30, 'Milo'), cat(20, 0, 'Nala')];
let items = day(list);
check(items.map(i => i.key).join() === 'h-morning,s4,s1,h-seen,seen', items.map(i => i.key).join());
const seen = items.at(-1).html;
check(seen.includes('came by 3 times') && seen.includes('Show 3'), seen);
check(!/<details[^>]*open/.test(seen), 'folded by default');
// Opened by hand, or because the address or a mark of the ribbon names one.
check(/<details[^>]*open/.test(day(list, {folds: new Set([0])}).at(-1).html), 'stays open');
check(/<details[^>]*open/.test(day(list, {named: 3}).at(-1).html), 'named inside');
// A single one hides nothing by being in its place.
check(day([serve(8, 0), cat(9, 0, 'Milo')]).map(i => i.key[0]).join('') === 'hss', 'one');
""")


def test_a_dual_hoppers_meal_says_its_portions(tmp_path):
    _run(tmp_path, """
const facts = served => view.factsHtml(serve(8, 0, {served})).replace(/<[^>]*>/g, '');
check(facts({total: 3, hopper1: 1, hopper2: 2}) === '3 portions (1 + 2)', facts({total: 3, hopper1: 1, hopper2: 2}));
check(facts({total: 1, hopper1: 1, hopper2: null}) === '1 portion (1 + ?)', 'a hopper left out');
// A single hopper reports a unit of its own, and a skipped meal says so already.
check(facts({total: 10, hopper1: null, hopper2: null}) === '', 'single hopper');
check(facts({total: 0, hopper1: 0, hopper2: 0}) === '' && facts(null) === '' && facts(undefined) === '', 'nothing');
""")


def test_the_ribbon_puts_each_session_on_its_line_at_its_hour(tmp_path):
    _run(tmp_path, """
const list = [eat(6, 0, 'Nala'), eat(18, 0, 'Milo'), cat(12, 0, null), serve(12, 0, {device_name: 'Feeder'}),
  serve(17, 0, {device_name: 'Feeder', label: 'Feeding incomplete (result 9)'}),
  at(3, 0, {event_kind: 'system', label: 'Light on', device_name: 'Box'})];
const html = view.summaryHtml(list);
const names = [...html.matchAll(/rb-who"><span>([^<]*)/g)].map(m => m[1]);
check(names.join() === 'Milo,Nala,Not recognised,Feeder', names.join());
const marks = [...html.matchAll(/rb-m (\\w+)"[^>]*timeline.(\\d+)"[^>]*left:([\\d.]+)%/g)].map(m => m.slice(1).join(' '));
check(marks.join() === 'food 2 75.0,food 1 25.0,seen 3 50.0,food 4 50.0,problem 5 70.8', marks.join());
check(!html.includes('rb-now'), 'a past day has no now');
check(view.summaryHtml(list, new Date(2026, 0, 5, 18, 0)).includes('rb-now" style="left:75.0%'), 'now');
const kinds = view.summaryHtml([serve(8, 0, {label: 'Feeding skipped (bowl not empty)'}), serve(9, 0, {label: 'Feeding skipped (hoppers empty)'})]);
check(/rb-m held[^>]*timeline.7"/.test(kinds) && /rb-m problem[^>]*timeline.8"/.test(kinds), 'held back is not a fault ' + kinds);
const unnamed = view.summaryHtml([at(3, 0, {kind: 'visit', event_kind: 'toilet_visit', weight: 620})]);
check(unnamed.includes('litter visit') && !unnamed.includes('kg'), 'several animals have no one weight');
check(html.includes('Food</span>') && !html.includes('Water</span>'), 'the legend names what is there');
""")


def test_a_device_clock_past_midnight_opens_no_second_night(tmp_path):
    """Two headings under one key would leave one of them behind."""
    _run(tmp_path, """
const evening = at(23, 59, {label: 'Feeding completed', event_kind: 'feeding'});
evening.display_ts = evening.ts + 62;
const keys = day([evening, eat(20, 0, 'Milo'), eat(1, 0, 'Milo')]).map(i => i.key);
check(keys.join() === 'h-evening,s1,s2,h-night,s3', keys.join());
check(view.summaryHtml([evening]).includes('left:99.9%'), 'nor a mark at the start of the day');
""")


def test_the_summary_counts_the_day_it_is_shown_above(tmp_path):
    _run(tmp_path, """
const visit = (h, g) => at(h, 0, {kind: 'visit', event_kind: 'toilet_visit', pet_name: 'Milo', weight: g});
const html = view.summaryHtml([eat(8, 0, 'Milo'), eat(9, 0, 'Milo'), eat(9, 30, null), serve(7, 0),
  visit(10, 4100), visit(20, 4250), cat(11, 0, 'Nala')]);
const text = html.replace(/<[^>]*>/g, ' ').replace(/ +/g, ' ');
check(text.includes('ate 2 times · 2 litter visits · 4.25 kg'), text);
check(text.includes('served 1 time') && text.includes('Nala seen 1 time'), text);
const missed = view.summaryHtml([serve(7, 0), at(12, 0, {event_kind: 'feeding', label: 'Feeding skipped (bowl not empty)'})]);
check(missed.includes('served <b>1</b> time · <b>1</b> not served'), missed);
const short = view.summaryHtml([serve(7, 0), serve(8, 0, {label: 'Feeding incomplete (result 9)'})]);
check(short.includes('served <b>2</b> times · <b>1</b> incomplete'), short);
check(view.summaryHtml([]) === '', 'an empty day says nothing');
""")


def test_nothing_a_device_or_a_pet_is_called_becomes_markup(tmp_path):
    _run(tmp_path, """
const evil = '<img src=x>';
const list = [cat(9, 0, evil, {device_name: evil}), cat(9, 1, evil, {device_name: evil}),
  at(10, 0, {event_kind: evil, label: evil, bits: [evil + ' 3 g']}), eat(11, 0, evil)];
const html = day(list, {devices: true}).map(i => i.html).join('') + view.summaryHtml(list);
check(html.includes('&lt;img') && !html.includes(evil), html);
""")


def test_eating_and_serving_are_told_apart_by_labels_that_exist():
    """The summary counts "ate" and "served" from one `event_kind`, by whether
    the label starts with "Eating": rewording a label must not merge the two."""
    for device_type in ("d4h", "d4sh"):
        assert codes.lookup("eat_over", device_type).label.startswith("Eating")
        assert not codes.lookup("feed_over", device_type).label.startswith("Eating")
    for result, words in codes.FEED_RESULT.items():
        assert (result == 0) != any(w in words for w in ("skipped", "failed", "blocked"))
