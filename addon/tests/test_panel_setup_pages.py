"""Settings in sections, and the command the Add a device page writes."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local import ble_provision
from petkit_local.devices.ble import BLERegistry
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app
from tests.test_panel_script_loads import DOM_STUB

WEB = Path(__file__).resolve().parent.parent / "petkit_local" / "web"
JS_DIR = WEB / "static" / "js"


async def test_the_provisioning_script_is_downloaded_from_the_panel():
    app = create_panel_app(DeviceRegistry(), BLERegistry(), EventHub(),
                           {"api_url": "http://x/6/"}, None)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        r = await client.get("/api/ble_provision.py")
        assert r.status == 200
        assert await r.read() == Path(ble_provision.__file__).read_bytes()
        assert "attachment" in r.headers["Content-Disposition"]
    finally:
        await client.close()
    html = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    # Relative, or it leaves the prefix Home Assistant's Ingress serves us under.
    assert 'href="api/ble_provision.py"' in html


@pytest.mark.skipif(not (shutil.which("node") and shutil.which("sh")), reason="needs node and a shell")
def test_the_command_the_page_writes_is_one_the_script_accepts(tmp_path, monkeypatch):
    """The page and the script are two files: a flag renamed in one is a command
    that fails on a computer nobody here can see."""
    cases = [
        {"ssid": 'Caf\u00e9 "du $coin" `x` \\\\ y', "server": "http://192.0.2.10/6/", "tz": "-5",
         "zone": "America/New_York"},
        {"ssid": "MyWifi", "server": "http://192.0.2.10/6/", "tz": "5.75", "zone": "Asia/Kathmandu"},
    ]
    script = tmp_path / "t.mjs"
    script.write_text(DOM_STUB + f"""
const {{provisionCommand}} = await import({(JS_DIR / 'provision.js').as_uri()!r});
console.log(JSON.stringify({json.dumps(cases)}.map(provisionCommand)));
""", encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]

    seen = []

    async def run(args, *_rest):
        seen.append(args)
        return 0

    monkeypatch.setattr(ble_provision, "run", run)
    monkeypatch.setenv("WIFI_PASS", "not-a-real-password")
    for case, command in zip(cases, json.loads(r.stdout), strict=True):
        # Split by a real shell: `shlex` does not unescape what sh does.
        words = subprocess.run(["sh"], input="printf '%s\\n' " + command.splitlines()[-1],
                               capture_output=True, encoding="utf-8", timeout=60).stdout.splitlines()
        assert words[:2] == ["python3", "ble_provision.py"]
        ble_provision.main(words[2:])
        args = seen[-1]
        assert (args.ssid, args.server, args.zone) == (case["ssid"], case["server"], case["zone"])
        assert float(args.tz) == float(case["tz"])


def test_every_settings_section_is_drawn():
    js = (JS_DIR / "setup.js").read_text(encoding="utf-8")
    table = js[js.index("const SECTIONS"):js.index("const sectionList")]
    keys = re.findall(r"^  \['(\w+)'", table, re.M)
    drawn = js[js.index("const draw = {"):js.index("const html = await draw")]
    assert keys == re.findall(r"^    (\w+):", drawn, re.M)
