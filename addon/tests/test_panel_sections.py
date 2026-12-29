"""A device's settings, sorted by subject (`static/js/sections.js`)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import petkit_local.ha.entities as entity_modules
from petkit_local.ha.discovery import EntityDef
from tests.test_panel_script_loads import DOM_STUB

JS_DIR = Path(__file__).resolve().parent.parent / "petkit_local" / "web" / "static" / "js"
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _run(tmp_path, body: str) -> None:
    script = tmp_path / "t.mjs"
    script.write_text(
        DOM_STUB
        + f"const {{sectionsOf, sectionCards}} = await import({(JS_DIR / 'sections.js').as_uri()!r});\n"
        + "const check = (ok, what) => { if (!ok) throw new Error(what); };\n"
        + "const sw = (key, value = 1) => ({key, name: key, component: 'switch', value});\n"
        + body + "\nconsole.log('OK');\n", encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert "OK" in r.stdout, r.stderr.strip()[-2000:]


def _setting_keys() -> set[str]:
    """Every switch, number and select the server can publish."""
    import importlib
    import pkgutil
    keys = set()
    for module in pkgutil.iter_modules(entity_modules.__path__):
        found = importlib.import_module(f"{entity_modules.__name__}.{module.name}")
        for value in vars(found).values():
            for e in value if isinstance(value, (list, tuple)) else ():
                if isinstance(e, EntityDef) and e.component in ("switch", "number", "select"):
                    keys.add(e.key)
    return keys


@NODE
def test_every_setting_is_shown_once_and_none_is_left_in_other(tmp_path):
    # Shown elsewhere: the uploads have rows of their own, and an accessory's
    # everyday controls are on its first page.
    elsewhere = {k for k in _setting_keys()
                 if k.startswith("capability_")
                 or re.match(r"(w5|ctw3)_(power|mode|light|dnd|child_lock|working)$", k)
                 or k == "ctw3_brightness"}
    keys = sorted(_setting_keys() - elsewhere)
    assert len(keys) > 60
    _run(tmp_path, f"""
const keys = {json.dumps(keys)};
for (const is_litter of [true, false]) {{
  const s = sectionsOf(keys.map(k => sw(k)), {{id: 1, is_litter}});
  const shown = s.flatMap(x => x.rows.map(r => r.e.key));
  check(shown.length === keys.length && new Set(shown).size === keys.length, 'each one once');
  const other = s.find(x => x.title === 'Other').rows.map(r => r.e.key);
  check(!other.length, 'no section for ' + other);
}}
""")


@NODE
def test_a_setting_nobody_sorted_still_shows(tmp_path):
    _run(tmp_path, """
const html = sectionCards([sw('auto_work'), sw('brand_new')], {id: 1, is_litter: true});
check(html.includes('<h3>Other</h3>') && html.includes('data-key="brand_new"'), html);
check(!html.includes('Meals'), 'an empty section is not drawn');
""")


@NODE
def test_a_setting_that_depends_on_another_sits_under_it(tmp_path):
    _run(tmp_path, """
const rows = keys => sectionsOf(keys.map(k => sw(k)), {id: 1, is_litter: true})
  .flatMap(s => s.rows).map(r => r.e.key + (r.under ? '<' : ''));
check(rows(['click_ok', 'child_lock']).join() === 'child_lock,click_ok<', 'under its parent');
check(rows(['click_ok']).join() === 'click_ok', 'alone without it');
""")


@NODE
def test_quiet_hours_are_about_cleaning_only_on_a_litter_box(tmp_path):
    _run(tmp_path, """
const of = is_litter => sectionsOf([sw('disturb_mode')], {id: 1, is_litter}).find(s => s.rows.length).title;
check(of(true) === 'Cleaning', of(true));
check(of(false) === 'Buttons and lights', of(false));
check(!sectionCards([sw('disturb_mode')], {id: 1}).includes('No automatic cleaning'), 'nor said to be');
""")


@NODE
def test_the_rows_keep_the_toggle_and_what_the_writes_need(tmp_path):
    _run(tmp_path, """
const html = sectionCards([{...sw('child_lock'), name: '<b>x</b>'}], {id: 7}, 'ble',
  {'What it records': {help: '', rows: '<i data-cap="fullVideo"></i>'}, Meals: false});
check(html.includes('class="sw"') && html.includes('data-change="set-entity-switch"'), 'a toggle');
check(html.includes('data-id="7" data-key="child_lock" data-kind="ble"'), 'its address');
check(html.includes('Locks the buttons'), 'a line under the name');
check(!html.includes('<b>x</b>'), 'device text is escaped');
check(html.includes('What it records') && html.includes('data-cap="fullVideo"'), 'the uploads');
""")
