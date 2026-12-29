"""The Pets page: the 30-day weight, and what is said of a pet's photos."""
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from petkit_local.devices.ble import BLERegistry
from petkit_local.devices.registry import DeviceRegistry
from petkit_local.web.hub import EventHub
from petkit_local.web.panel import create_panel_app
from tests.test_panel_script_loads import DOM_STUB

JS_DIR = Path(__file__).resolve().parent.parent / "petkit_local" / "web" / "static" / "js"
BOX = 7


async def test_the_weight_history_is_a_months_visits_oldest_first(pet_registry, event_store):
    now = time.time()
    cat = await pet_registry.create("Milo", device_ids=[BOX], weight=4.0)
    other = await pet_registry.create("Nala", device_ids=[BOX], weight=6.0)

    async def report(days_ago, grams, pet_id, code="10"):
        await event_store.record_event({
            "device_id": BOX, "device_type": "t4", "event_type": code,
            "event_kind": "toilet_visit", "ts": now - days_ago * 86400,
            "event_uid": f"{days_ago}-{pet_id}-{code}", "content_json": {"pet_weight": grams},
            "pet_id": pet_id})

    await report(40, 3900, cat["id"])
    await report(20, 4000, cat["id"])
    await report(1, 4100, cat["id"])
    await report(1, 2500, cat["id"], code="9")      # a reading mid-visit, not its result
    await report(2, 6000, other["id"])

    app = create_panel_app(DeviceRegistry(), BLERegistry(), EventHub(),
                           {"api_url": "http://x/6/"}, None, event_store=event_store,
                           pet_registry=pet_registry)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        body = await (await client.get(f"/api/pets/{cat['id']}/weights")).json()
        assert [grams for _, grams in body["weights"]] == [4000, 4100]
        assert body["weights"][0][0] == pytest.approx(now - 20 * 86400)
        assert (await client.get("/api/pets/999/weights")).status == 404
    finally:
        await client.close()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_chart_has_one_point_a_day_inside_its_frame(tmp_path):
    script = tmp_path / "t.mjs"
    script.write_text(DOM_STUB + f"""
const c = await import({(JS_DIR / 'weight_chart.js').as_uri()!r});
const check = (ok, what) => {{ if (!ok) throw new Error(what); }};
const noon = d => new Date(2026, 0, d, 12).getTime() / 1000;
const points = c.daily([[noon(3), 4000], [noon(3) + 60, 4100], [noon(3) + 120, 9000], [noon(9), 4300]]);
check(points.map(p => p.g).join() === '4100,4300', 'the median of a day');
check(c.changeText(points).startsWith('+0.20 kg since'), c.changeText(points));
check(c.changeText([points[0], {{ts: noon(9), g: 4120}}]).startsWith('stable'), 'scale noise');
check(c.changeText([points[0]]) === '' && c.weightChart([points[0]]) === '', 'one day is no trend');
const svg = c.weightChart(points, noon(30));
const xy = svg.match(/polyline points="([^"]*)"/)[1].split(' ').map(p => p.split(',').map(Number));
check(xy.length === 2 && xy.every(([x, y]) => x >= 0 && x <= 300 && y >= 0 && y <= 52), svg);
check(xy[0][0] < xy[1][0] && xy[0][1] > xy[1][1], 'time to the right, heavier is higher');
console.log('OK');
""", encoding="utf-8")
    r = subprocess.run(["node", str(script)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert "OK" in r.stdout, r.stderr.strip()[-2000:]


def test_photos_are_judged_together_and_told_apart_only_when_they_differ():
    js = (JS_DIR / "pets.js").read_text(encoding="utf-8")
    status = js[js.index("function photosStatus("):js.index("function photoBadges(")]
    assert "f.waiting_for" in status and "f.accepted_by" in status
    assert status.index("waiting.length") < status.index("All ${faces.length} accepted")
