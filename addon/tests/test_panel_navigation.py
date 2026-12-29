"""The panel's address, its five sections, and a device's first page.

The markup half reads the template; the rest runs the real modules under node,
against the same DOM stub `test_panel_script_loads.py` loads the panel with.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_panel_script_loads import DOM_STUB

WEB = Path(__file__).resolve().parent.parent / "petkit_local" / "web"
JS_DIR = WEB / "static" / "js"
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _run(tmp_path, body: str) -> None:
    script = tmp_path / "t.mjs"
    imports = "".join(
        f"const {name} = await import({(JS_DIR / (name + '.js')).as_uri()!r});\n"
        for name in ("main", "overview", "route"))
    check = "const check = (ok, what) => { if (!ok) throw new Error(what); };\n"
    script.write_text(DOM_STUB + imports + check + body + "\nconsole.log('OK');\n",
                      encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert "OK" in r.stdout, r.stderr.strip()[-2000:]


def test_every_page_is_reachable_and_has_its_section():
    """Eight pages behind five entries: a page left out of the bar must be
    named under the entry that leads to it, or nothing lights up on it."""
    html = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    nav = (JS_DIR / "nav.js").read_text(encoding="utf-8")
    pages = re.findall(r"^  (\w+): load", nav, re.M)
    assert len(pages) == 8
    for page in pages:
        assert f'id="tab-{page}"' in html

    main_nav = html[html.index('id="mainNav"'):html.index("</nav>")]
    entries = re.findall(r'data-tab="(\w+)"', main_nav)
    assert entries == ["devices", "timeline", "pets", "patchers", "setup"]
    under = dict(re.findall(r"(\w+): '(\w+)'", nav[nav.index("const UNDER"):nav.index("let shown")]))
    assert set(pages) == set(entries) | set(under)
    assert set(under.values()) <= set(entries)


@NODE
def test_the_address_is_the_only_copy_of_where_the_panel_is(tmp_path):
    _run(tmp_path, """
const seen = [];
route.onRoute(p => seen.push(p.join('/')));
location.hash = '#devices/d7/camera';
check(route.parts().join() === 'devices,d7,camera', 'parts');
route.go('timeline');
check(location.hash === '#timeline', 'go changes the address');
check(seen.length === 0, 'and leaves the drawing to the hashchange it causes');
route.go('timeline');
check(seen.join() === 'timeline', 'the page already shown is refreshed');
""")


@NODE
def test_the_overview_says_what_needs_a_person(tmp_path):
    _run(tmp_path, """
const hopper = (n, value) => ({component: 'sensor', key: `hopper${n}_level`,
  name: `Hopper ${n}`, value, options: ['Empty', 'Has food'], option_values: [0, 2]});
const camera = {id: 7, online: true, is_camera: true, entities: [], actions: [{key: 'reboot'}],
  state: {ip: '192.0.2.7'}, config: {active_patchers: ['camera']}};

check(overview.alertsHtml({online: true, entities: [hopper(1, 2)]}) === '', 'all is well');
check(overview.alertsHtml({online: true, entities: [hopper(2, 0)]}).includes('Hopper 2 is empty'), 'hopper');
check(overview.alertsHtml({online: false, entities: []}).includes('offline'), 'offline');
const faulty = overview.alertsHtml({online: true, entities: [{key: 'error', value: 'hallB'}],
  faults: [{flag: 'hallB', text: 'The waste bin is not in place', advice: 'Push it <in>.'}]});
check(faulty.includes('The waste bin is not in place') && faulty.includes('Push it &lt;in&gt;.'), 'a fault says what to try');
check(!faulty.includes('hallB'), 'and is said once');
check(overview.alertsHtml({online: true, entities: [{key: 'error', value: 'E1'}]}).includes('E1'), 'one nobody explains');

const dark = overview.alertsHtml(camera);
check(dark.includes('No live video') && dark.includes('data-key="reboot"'), 'dark camera');
check(overview.alertsHtml({...camera, state: {ip: '192.0.2.7', streamAvailable: true}}) === '', 'served');
check(overview.alertsHtml({...camera, config: {}}) === '', 'a camera never patched is not at fault');

// Device text is markup nowhere.
const evil = {component: 'sensor', key: 'error', name: 'Error', value: '<img src=x>'};
check(!overview.alertsHtml({online: true, entities: [evil]}).includes('<img'), 'escaped alert');
const line = overview.glance({online: true, entities: [{...evil, key: 'device_status'}]});
check(!(line.html || '').includes('<img'), 'escaped line');
""")


@NODE
def test_portions_stop_at_the_devices_own_limits(tmp_path):
    _run(tmp_path, """
const portion = value => ({component: 'number', key: 'hopper1_portions', name: 'Hopper 1 Portions',
  value, min: 0, max: 10});
const card = v => overview.actionsCard({id: 7, entities: [portion(v)],
  actions: [{key: 'feed', name: 'Feed'}, {key: 'reboot', name: 'Restart'}]});
const off = html => (html.match(/data-action="portion-step"[^>]*disabled/g) || []).length;
check(off(card(5)) === 0, 'both ways in the middle');
check(off(card(0)) === 1 && off(card(10)) === 1, 'one way at each end');
check(card(5).includes('Serve now') && !card(5).includes('Restart'), 'restart is beside the name');
""")


@NODE
def test_a_count_of_nothing_gives_way_to_a_date(tmp_path):
    _run(tmp_path, """
const at = Date.now() / 1000 - 4 * 86400;
const used = n => ({key: 'used_times', name: 'Times Used', value: n});
const visit = {key: 'last_visit', name: 'Last Visit', device_class: 'timestamp', value: new Date(at * 1000).toISOString()};
const idle = {key: 'device_status', name: 'Device Status', value: 'idle'};
const none = overview.tiles([used(0), visit]);
check(none.includes('4 days ago') && !none.includes('Times Used'), 'the last visit instead of 0');
check(overview.tiles([used(0)]).includes('Times Used'), 'nothing to say instead');
const some = overview.tiles([used(3), visit]);
check(some.includes('Times Used') && some.includes('Last Visit'), 'both');
const line = overview.glance({online: true, entities: [idle, used(0), visit]});
check(line.html === 'Last visit 4 days ago', line.html);
const fed = overview.glance({online: true, entities: [
  {key: 'times_dispensed', value: 0}, {...visit, key: 'last_feed'}]});
check(fed.html === 'Last fed 4 days ago', fed.html);
""")


@NODE
def test_how_long_ago_is_said_in_words(tmp_path):
    _run(tmp_path, f"""
const core = await import({(JS_DIR / 'core.js').as_uri()!r});
const real = Date.now;
const now = new Date(2026, 11, 29, 9, 0).getTime();
Date.now = () => now;
const D = Date;
globalThis.Date = class extends D {{ constructor(...a) {{ super(...(a.length ? a : [now])); }} static now() {{ return now; }} }};
const ago = (...a) => core.relTime(new D(...a).getTime() / 1000);
check(ago(2026, 11, 29, 8, 48) === '12 min ago', 'minutes');
check(ago(2026, 11, 29, 8, 0) === '1 hour ago', 'one hour');
check(ago(2026, 11, 28, 23, 0) === '10 hours ago', 'last night');
check(ago(2026, 11, 28, 12, 0) === 'yesterday', ago(2026, 11, 28, 12, 0));
check(ago(2026, 11, 25, 22, 11) === '4 days ago', 'calendar days, not 3 times 24 hours');
check(core.relTime(0) === 'never', 'never');
check(core.dayAndTime(new D(2026, 11, 25, 22, 11).getTime() / 1000).startsWith('Friday'), 'the day by name');
""")
