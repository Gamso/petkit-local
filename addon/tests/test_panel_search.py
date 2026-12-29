"""The panel's search box: what it finds, and that a result only leads there."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_panel_script_loads import DOM_STUB

WEB = Path(__file__).resolve().parent.parent / "petkit_local" / "web"
JS_DIR = WEB / "static" / "js"
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

DEVICES = """
const feeder = {id: 7, name: 'Kitchen', is_feeder: true, is_camera: true, supports_ai: true,
  actions: [{key: 'feed', name: 'Feed'}, {key: 'reboot', name: 'Restart', destructive: true}],
  entities: [
    {component: 'number', key: 'volume', name: 'Volume', value: 7, unit: '%', value_path: 'settings.volume'},
    {component: 'switch', key: 'indicator_light', name: 'Indicator Light', value: 0, value_path: 'settings.lightMode'},
    {component: 'switch', key: 'night_vision', name: 'Night Vision', value: null, value_path: 'settings.night'},
    {component: 'select', key: 'surplus_level', name: 'Surplus Level', value: 80,
     options: ['half', 'full'], option_values: [50, 80], value_path: 'settings.surplus'},
    {component: 'switch', key: 'capability_event_image', name: 'Snapshots', value: true, value_path: 'capabilities.eventImage'},
    {component: 'switch', key: 'pet_detection', name: 'Pet Detection', value: 1, value_path: 'settings.petDetection'},
    {component: 'sensor', key: 'hopper1_level', name: 'Hopper 1', value: 1, value_path: 'state.food1'},
  ]};
const box = {id: 9, name: 'Hall', is_litter: true, actions: [], entities: [
    {component: 'switch', key: 'indicator_light', name: 'Indicator Light', value: 1, value_path: 'settings.light'}]};
const fountain = {petkit_id: 5, name: 'Water', ble_type: 'ctw3', entities: [
    {component: 'button', key: 'ctw3_reset_filter', name: 'Reset Filter'},
    {component: 'number', key: 'ctw3_smart_work', name: 'Intermittent Run Time', value: 3}]};
const all = [...S.deviceEntries(feeder), ...S.deviceEntries(box), ...S.accessoryEntries(fountain), ...S.pageEntries()];
const names = q => S.search(all, q).map(e => (e.device ? e.device + '/' : '') + e.name);
const first = q => S.search(all, q)[0];
"""


def _run(tmp_path, body: str) -> str:
    script = tmp_path / "t.mjs"
    imports = (f"await import({(JS_DIR / 'main.js').as_uri()!r});\n"
               f"const S = await import({(JS_DIR / 'search.js').as_uri()!r});\n")
    check = "const check = (ok, what) => { if (!ok) throw new Error(what); };\n"
    script.write_text(DOM_STUB + imports + check + DEVICES + body + "\nconsole.log('OK');\n",
                      encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert "OK" in r.stdout, r.stderr.strip()[-2000:]
    return r.stdout


@NODE
def test_a_control_is_found_by_name_by_device_and_by_what_people_call_it(tmp_path):
    _run(tmp_path, """
check(first('vol').name === 'Volume', 'the start of a name');
check(names('indicator light').join() === 'Kitchen/Indicator Light,Hall/Indicator Light', names('indicator light').join());
check(names('hall light').join() === 'Hall/Indicator Light', 'every word has to fit');
check(names('litter light').join() === 'Hall/Indicator Light', 'the kind of device');
check(names('LUMIÈRE').includes('Kitchen/Indicator Light'), 'accents and case');
check(first('reboot').name === 'Restart', 'the key is a name too');
check(first('proxy').name === 'PetKit cloud', 'a page');
check(first('filtre').name === 'Reset Filter', 'an accessory');
check(names('zzz').length === 0 && names('  ').length === 0, 'nothing');
check(!names('hopper').includes('Kitchen/Hopper 1'), 'a reading is not a setting');
""")


@NODE
def test_a_result_leads_to_the_page_its_control_is_on(tmp_path):
    _run(tmp_path, """
const to = q => first(q).to.join('/');
check(to('volume') === 'devices/d7/settings', 'a control');
check(to('serve') === 'devices/d7/overview', 'an action');
check(to('snapshots') === 'devices/d7/settings' && first('snapshots').find.includes('data-cap="eventImage"'), 'a capability has its own row');
check(to('pet detection') === 'pets', 'the AI switches are on the Pets page');
check(to('intermittent') === 'devices/a5/settings', "a fountain's timing");
check(to('reset filter') === 'devices/a5/overview', "a fountain's action");
""")


@NODE
def test_a_result_shows_the_value_and_sends_nothing(tmp_path):
    _run(tmp_path, """
check(first('volume').value === '7 %', 'number');
check(first('surplus').value === 'full', 'select');
check(first('kitchen indicator').value === 'Off', 'switch');
check(first('night').value === '', 'unknown is not off');
const row = S.resultHtml({...first('restart'), name: '<b>x'}, 0, true);
check(row.includes('data-action="find-pick"') && !row.includes('send-action'), 'leads, does not act');
check(row.includes('&lt;b&gt;x'), 'escaped');
""")


@NODE
def test_every_settings_section_and_page_of_the_panel_is_listed(tmp_path):
    out = _run(tmp_path, "console.log(JSON.stringify(S.PAGES.map(p => p[2])));")
    listed = json.loads(out.splitlines()[0])
    setup = (JS_DIR / "setup.js").read_text(encoding="utf-8")
    block = setup[setup.index("const SECTIONS"):]
    sections = re.findall(r"^  \['(\w+)', '", block[:block.index("];")], re.M)
    assert len(sections) >= 5
    assert {s for p, *rest in listed for s in rest} == set(sections)
    nav = (JS_DIR / "nav.js").read_text(encoding="utf-8")
    assert {p[0] for p in listed} | {"devices"} == set(re.findall(r"^  (\w+): load", nav, re.M))
