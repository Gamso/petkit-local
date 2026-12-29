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
const serve = (h, m) => at(h, m, {{event_kind: 'feeding', label: 'Feeding completed'}});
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
const list = [serve(8, 0), cat(9, 0, 'Milo'), cat(9, 5, null), cat(9, 9, 'Nala'), eat(9, 30, 'Milo'), cat(10, 0, 'Milo')];
let items = day(list);
check(items.map(i => i.key).join() === 'h-morning,s6,s5,g2,s1', items.map(i => i.key).join());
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


def test_a_device_clock_past_midnight_opens_no_second_night(tmp_path):
    """Two headings under one key would leave one of them behind."""
    _run(tmp_path, """
const evening = at(23, 59, {label: 'Feeding completed', event_kind: 'feeding'});
evening.display_ts = evening.ts + 62;
const keys = day([evening, cat(20, 0, 'Milo'), cat(1, 0, 'Milo')]).map(i => i.key);
check(keys.join() === 'h-evening,s1,s2,h-night,s3', keys.join());
""")


def test_the_summary_counts_the_day_it_is_shown_above(tmp_path):
    _run(tmp_path, """
const visit = (h, g) => at(h, 0, {kind: 'visit', event_kind: 'toilet_visit', pet_name: 'Milo', weight: g});
const html = view.summaryHtml([eat(8, 0, 'Milo'), eat(9, 0, 'Milo'), eat(9, 30, null), serve(7, 0),
  visit(10, 4100), visit(20, 4250), cat(11, 0, 'Nala')]);
const text = html.replace(/<[^>]*>/g, ' ').replace(/ +/g, ' ');
check(text.includes('ate 2 times · 2 litter visits · 4.25 kg'), text);
check(text.includes('served 1 time') && text.includes('seen 1 time'), text);
check(!text.includes('Nala'), 'a cat only seen is in the camera count');
const missed = view.summaryHtml([serve(7, 0), at(12, 0, {event_kind: 'feeding', label: 'Feeding skipped (bowl not empty)'})]);
check(missed.includes('served <b>1</b> time · <b>1</b> not served'), missed);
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
