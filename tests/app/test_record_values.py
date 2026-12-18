"""Record regressions use only invented cup readings."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

from meraki_bridge.flow import first_drip
from meraki_bridge.journal import summarize
from meraki_bridge.store import Recorder
from meraki_bridge.web import PAGES


def js(expression):
    source = Path(__file__).parents[2] / "meraki_companion/rootfs/app/www/record-values.js"
    return json.loads(
        subprocess.check_output(
            [
                shutil.which("node"),
                "-e",
                f"const v=require({json.dumps(str(source))}); console.log(JSON.stringify({expression}));",
            ],
            text=True,
        )
    )


def test_ring_continues_at_completion():
    assert js("[['grind','ground'],['brew','saved']].map(([a,b])=>v.continues(a,b) ? .73 : 0)") == [
        0.73,
        0.73,
    ]
    assert js("v.continues('ground','brew')") is False


def test_final_drips_uses_saved_stop_clock(tmp_path):
    recorder = Recorder("localhost", 0, {}, tmp_path)
    recorder.brew = SimpleNamespace(stop_bounds=[22, 22.5], duration=22.0)
    stopped = recorder.payload()["live"]["stopped_seconds"]
    assert stopped == 22.0
    assert js(f"[22.5,23,24.5].map(t=>v.seconds('settling',[[t,36.2]],{stopped}))") == [22.0] * 3


def test_first_drip_requires_observed_tare_and_sustained_rise():
    rows = [[0, 0], [0.5, 0], [1, 0.1], [1.5, 0.4], [2, 0.6]]
    assert first_drip(rows, 3) == 1.5
    assert js(f"v.firstDrip({json.dumps(rows)},3)") == 1.5
    for missing in (
        [[0, 4], [0.5, 5], [1, 6]],
        [[0, 0], [0.5, 0], [1, 0]],
        [[0, 0], [0.5, 0], [1, 0], [2.5, 0.5], [3, 0.7]],
    ):
        assert first_drip(missing, 4) is None
        assert js(f"v.firstDrip({json.dumps(missing)},4)") is None


def test_saved_summary_omits_unknown_first_drip():
    first = SimpleNamespace(preferences=bytes(9), r=[0] * 112, utc="2026-01-01T00:00:00Z")
    brew = SimpleNamespace(
        first=first,
        samples=[[0, 5], [0.5, 6], [1, 7]],
        stop_weight=7,
        duration=22,
        start_bounds=[0, 0.5],
        stop_bounds=[22, 22.5],
        gaps=[],
        grind=None,
        errors=set(),
        no_flow=False,
        tank_removed=False,
    )
    summary = summarize(brew, None, None, "UTC", first.utc)
    assert "first_drip_s" not in summary
    assert summary["stop_elapsed"] == 22
    brew.samples = [[0, 0], [0.5, 0], [1, 0.1], [1.5, 0.4], [2, 0.6]]
    assert summarize(brew, None, None, "UTC", first.utc)["first_drip_s"] == 1.5


def test_record_helper_is_served_with_dashboard():
    assert PAGES["record-values.js"] == "text/javascript"
