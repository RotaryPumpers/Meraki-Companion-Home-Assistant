"""Whole sessions against a pretend machine, plus import and export."""

import base64
import json
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from machine import Machine, Script
from meraki_bridge import backup
from meraki_bridge.store import Recorder
from meraki_bridge.web import PART_LIMIT, web_server
from test_bridge import finished, tls  # noqa: F401

BAG = dict(
    id="02000000-0000-4000-8000-000000000001",
    name="Synthetic Beans",
    brand="Example Roaster",
    roast_date="2026-01-02",
)
PHOTO = b"\xff\xd8synthetic\xff\xd9"


def recipe(**extra):
    base = dict(
        id="01000000-0000-4000-8000-000000000001",
        name="Morning",
        dose_g=18,
        yield_g=36,
        brew_c=92,
        grind=12,
        bag_id=BAG["id"],
    )
    return dict(base, **extra)


def wait(condition, seconds=8):
    until = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < until, "Timed out"
        time.sleep(0.01)


@pytest.fixture
def run(tls, tmp_path):  # noqa: F811
    made = []

    def go(script, *, stay=True, setup=None, folder="shots", **options):
        machine = Machine(tls, script.rows, hold=stay, **options)
        recorder = Recorder("127.0.0.1", machine.port, machine.auth(), tmp_path / folder)
        recorder.backoff = (0.05,)
        made.append((machine, recorder))
        if setup:
            setup(recorder)
        if stay:
            recorder.set_stay(True)
            wait(lambda: len(machine.acks) >= len(script.rows))
        else:
            assert recorder.start()
            finished(recorder)
        return recorder, machine

    yield go
    for machine, recorder in made:
        recorder.close()
        machine.close()


def kinds(recorder):
    return [event["kind"] for event in reversed(recorder.care_summary()["events"])]


def test_a_day_at_the_machine(run):
    def setup(recorder):
        recorder.library.put_photo(PHOTO)
        recorder.recipe_save(dict(recipe=recipe(), bag=BAG))
        recorder.recipe_select(dict(id=recipe()["id"]))

    script = Script().idle(4).grind().brew(cup=1204).idle(130).flush().steam().hot_water()
    script.grind(dose=18.4).brew(grams=40).idle(4).backflush()
    recorder, _ = run(script, setup=setup)
    assert kinds(recorder) == ["group_flush", "steam", "hot_water", "backflush"]
    newest, first = recorder.history()
    assert (first["weight"], newest["weight"]) == (36.2, 40)
    shot = recorder.saved_shot(first["id"])
    assert shot["grind"]["settled_dose_g"] == 18.1
    assert shot["grind"]["duration_estimate_s"] == 8
    assert shot["stop_elapsed"] == pytest.approx(28.5)
    # The cup's own weight before the scale zeroed is not part of the shot.
    assert max(row[1] for row in shot["samples"]) <= 36.2
    assert shot["dose_target"] == 18 and shot["yield_target"] == 36
    assert shot["recipe"]["name"] == "Morning" and shot["bag"]["brand"] == "Example Roaster"
    totals = recorder.care_summary()["totals"]
    assert (totals["shots"], totals["grinds"], totals["ground_g"]) == (2, 2, 36.5)
    assert recorder.payload()["recording"] and recorder.payload()["stay"]
    # A used grind is not attached to a second brew.
    script = Script().idle(2).grind().brew().brew(grams=30)
    recorder, _ = run(script, folder="second")
    second, first = recorder.history()
    assert recorder.saved_shot(first["id"])["grind"] and recorder.saved_shot(second["id"])["grind"] is None
    assert recorder.payload()["status"] == "Shot saved" and recorder.payload()["phase"] == "ready"


def test_live_values_for_the_animations(run):
    script = Script().idle(2).grind(dose=18)
    script.rows = script.rows[:14]
    recorder, _ = run(script)
    data = recorder.payload()
    assert data["phase"] == "grinding" and data["status"] == "Grinding"
    assert 0 < data["live"]["dose"] < data["live"]["dose_target"] == 18
    assert data["live"]["grind_elapsed"] == pytest.approx(4.75)

    script = Script().idle(2).grind().brew(seconds=20)
    script.rows = script.rows[:-20]
    recorder, _ = run(script, folder="second")
    data = recorder.payload()
    assert data["phase"] == "brewing"
    assert 0 < data["live"]["weight"] < data["live"]["yield_target"] == 36
    assert data["flow"] > 0 and len(data["samples"]) > 10


def test_small_pours_and_cleaning_are_not_shots(run):
    recorder, _ = run(Script().idle(2).brew(seconds=4, grams=1).idle(2).backflush().idle(5))
    assert recorder.payload()["count"] == 0
    assert kinds(recorder) == ["backflush"]
    assert not list(recorder.directory.glob("*.partial"))


def test_connecting_mid_brew_waits_for_the_next_shot(run):
    script = Script().brew(seconds=10).idle(3).brew(grams=38)
    recorder, _ = run(script)
    assert [shot["weight"] for shot in recorder.history()] == [38]
    recorder, _ = run(Script().brew(), stay=False, folder="second")
    assert "already underway" in recorder.payload()["status"]


def test_one_shot_lets_go_of_the_machine(run):
    recorder, machine = run(Script().idle(2).grind().brew().idle(30), stay=False)
    assert recorder.payload()["status"] == "Shot saved"
    assert not recorder.payload()["recording"]
    assert machine.connections == 1


def test_warm_up_graph(run):
    recorder, _ = run(Script(uptime=5).warm_up(6).idle(60))
    heat = recorder.care_summary()["heat"]
    assert heat["ready"] and heat["utc"]
    assert heat["points"][0][0] == 5
    assert heat["points"][-1][0] == pytest.approx(364.5, abs=3)
    assert heat["points"][-1][1:4] == pytest.approx([92.1, 91.4, 131.0], abs=1)
    restored = Recorder(None, 1, {}, recorder.directory)
    again = restored.care_summary()["heat"]
    assert (again["points"], again["utc"]) == (heat["points"], heat["utc"])


def test_stay_connected_reconnects_and_survives_a_restart(run, tls, tmp_path):  # noqa: F811
    machine = Machine(tls, Script().idle(2).rows)
    recorder = Recorder("127.0.0.1", machine.port, machine.auth(), tmp_path / "shots")
    recorder.backoff = (0.02,)
    recorder.set_stay(True)
    wait(lambda: machine.connections >= 3)
    recorder.close()
    assert recorder.stay
    again = Recorder("127.0.0.1", machine.port, machine.auth(), tmp_path / "shots")
    again.backoff = (0.02,)
    again.resume()
    seen = machine.connections
    wait(lambda: machine.connections > seen)
    assert again.disconnect()
    finished(again)
    assert not again.stay
    # Off then straight back on must listen again.
    again.set_stay(True)
    again.set_stay(False)
    again.set_stay(True)
    seen = machine.connections
    wait(lambda: machine.connections > seen)
    again.close()
    machine.close()


def test_lost_connection_mid_shot_keeps_the_readings(run):
    script = Script().idle(2).brew()
    script.rows = script.rows[:30]
    recorder, machine = run(script, stay=False)
    assert recorder.payload()["count"] == 0
    assert len(list(recorder.directory.glob("*.partial"))) == 1
    assert machine.connections == 1


def test_care_log(tmp_path):
    recorder = Recorder(None, 1, {}, tmp_path / "shots")
    recorder.care_action(dict(do="backflush", cycles=2))
    recorder.care_action(dict(do="descale"))
    time.sleep(0.002)
    utc = recorder.care_summary()["events"][0]["utc"]
    water = dict(do="water", utc=utc, amount_l=3.785, water="distilled_minerals", product="Example")
    recorder.care_action(water)
    recorder.care_action(dict(do="profile", water="ro_plain", product="", hardness_ppm=40))
    recorder.care_action(dict(do="reminder", days=14, shots=40))
    care = recorder.care_summary()
    assert care["totals"]["water_l"] == 3.785 and care["profile"]["hardness_ppm"] == 40
    assert care["reminder"]["days"] == 14 and care["shots_since_backflush"] == 0
    for bad in (
        dict(do="backflush", cycles=3),
        dict(water, amount_l=0),
        dict(water, water="sea"),
        dict(water, utc="2001-01-01T00:00:00Z"),
        dict(do="reminder", days=0, shots=1),
        dict(do="nonsense"),
        dict(do="delete", id="unknown"),
    ):
        with pytest.raises(ValueError):
            recorder.care_action(bad)
    recorder.care_action(dict(do="delete", id=care["events"][0]["id"]))
    assert len(recorder.care_summary()["events"]) == 2
    recorder.log_care(dict(kind="steam", duration_s=9, utc=utc))
    auto = next(e for e in recorder.care_summary()["events"] if e["kind"] == "steam")
    with pytest.raises(ValueError):
        recorder.care_action(dict(do="delete", id=auto["id"]))


def test_backup_round_trip(run, tmp_path):
    def setup(recorder):
        key = recorder.library.put_photo(PHOTO)
        recorder.recipe_save(dict(recipe=recipe(record_photo=key), bag=BAG))
        recorder.recipe_select(dict(id=recipe()["id"]))

    recorder, _ = run(Script(uptime=5).warm_up(1).grind().brew(cup=900).steam(), setup=setup)
    key = recorder.history()[0]["id"]
    recorder.save_review(dict(id=key, notes="Sweet", rating=4, favourite=True))
    recorder.care_action(dict(do="backflush", cycles=1))
    root = json.loads(json.dumps(recorder.export_backup()))
    assert root["format"] == "meraki-companion-backup-v2"
    shot = root["shots"][0]
    assert shot["notes"] == "Sweet" and shot["favourite"] and shot["complete"]
    assert shot["samples"][0]["uptime"] >= shot["start_bounds"][1]
    assert all(not any(row["registers"][80:104]) for row in shot["samples"])
    text = json.dumps(root)
    assert "a" * 64 not in text and "token" not in text and "127.0.0.1" not in text
    assert root["recipes"]["photos"] == {recipe_photo(root): base64.b64encode(PHOTO).decode()}

    other = Recorder(None, 1, {}, tmp_path / "other")
    result = other.import_backup(root)
    assert (result["shots"], result["recipes"], result["skipped"]) == (1, 1, 0)
    copy = other.saved_shot(other.history()[0]["id"])
    mine = recorder.saved_shot(key)
    assert copy["source"] == "phone" and copy["notes"] == "Sweet"
    assert copy["settled_yield"] == mine["settled_yield"] and copy["stop_weight"] == mine["stop_weight"]
    assert [row[:2] for row in copy["samples"]] == [row[:2] for row in mine["samples"]]
    assert other.care_summary()["totals"] == recorder.care_summary()["totals"]
    assert other.care_summary()["heat"]["points"] == recorder.care_summary()["heat"]["points"]
    assert other.library.photo(recipe_photo(root)) == PHOTO
    # An imported shot is not a new shot, so it must not set off automations.
    assert other.payload()["last_saved"] is None
    again = other.import_backup(root)
    assert (again["shots"], again["known"], again["recipes"]) == (0, 1, 0)
    assert len(other.care_summary()["events"]) == len(root["care"]["events"])
    reexport = other.export_backup()
    assert reexport["shots"][0]["samples"] == shot["samples"]
    assert Recorder(None, 1, {}, tmp_path / "other").history() == other.history()


def recipe_photo(root):
    return root["recipes"]["recipes"][0]["record_photo"]


def test_import_clash_keeps_both(tmp_path):
    recorder = Recorder(None, 1, {}, tmp_path / "shots")
    recorder.recipe_save(dict(recipe=recipe(), bag=BAG))
    incoming = dict(
        format="rp-companion-recipes",
        version=1,
        recipes=[recipe(name="Changed"), recipe(id="01000000-0000-4000-8000-000000000002", name="New")],
        bags=[dict(BAG, name="Other beans")],
    )
    assert recorder.import_backup(incoming)["recipes"] == 2
    catalog = recorder.catalog()
    assert [r["name"] for r in catalog["recipes"]] == ["Morning", "Changed", "New"]
    assert len({r["id"] for r in catalog["recipes"]}) == 3
    bags = {b["id"]: b["name"] for b in catalog["bags"]}
    assert [bags[r["bag_id"]] for r in catalog["recipes"]] == [
        "Synthetic Beans",
        "Other beans",
        "Other beans",
    ]


def test_bad_import_changes_nothing(tmp_path):
    recorder = Recorder(None, 1, {}, tmp_path / "shots")
    good = dict(format="rp-companion-recipes", version=1, recipes=[recipe()])
    for bad in (
        {},
        "text",
        dict(format="meraki-companion-backup-v9", shots=[]),
        dict(good, version=2),
        dict(format=backup.FULL, recipes={"format": "other"}),
    ):
        with pytest.raises((ValueError, KeyError)):
            recorder.import_backup(bad)
    assert recorder.catalog()["recipes"] == [] and recorder.history() == []
    result = recorder.import_backup([dict(start_utc="bad", samples=[]), {"samples": 3}])
    assert (result["shots"], result["skipped"]) == (0, 2)


def test_unfinished_phone_shot_has_a_picture_and_no_identity(tmp_path):
    rows = [dict(uptime=10 + i / 2, weight_g=i / 4, registers=[7] * 112) for i in range(12)]
    shot = dict(start_utc="2026-10-28T15:00:00Z", samples=rows, device_identity="secret", complete=False)
    recorder = Recorder(None, 1, {}, tmp_path / "shots")
    assert recorder.import_backup([shot])["shots"] == 1
    assert recorder.image(recorder.history()[0]["id"]).startswith(b"\x89PNG")
    exported = recorder.export_backup()["shots"][0]
    assert "device_identity" not in exported and not any(exported["samples"][0]["registers"][80:104])


def test_import_accepts_offset_times_and_skips_only_bad_entries(tmp_path):
    at = "2026-10-28T15:00:00.123456+00:00"
    care = Recorder(None, 1, {}, tmp_path / "empty").export_backup()["care"]
    care["events"] = [
        dict(id="one", kind="backflush", cycles=1, utc=at, source="auto"),
        dict(id="two", kind="descale", utc="2026-11-01T08:00:00-08:00"),
        dict(id="bad", kind="backflush", cycles="many", utc=at),
        dict(id="worse", kind="descale", utc=None),
    ]
    usage = dict(
        version=1,
        brews={at: 1, "2026-11-02T15:00:00Z": 1, "yesterday": 1},
        grinds={at: 18.1},
        machine_periods=[dict(start_utc=at, end_utc="2026-11-01T00:00:00Z", shots=1, grinds=1)],
        periods_updated_utc="2026-11-01T00:00:00Z",
    )
    root = dict(
        format=backup.FULL,
        shots=[],
        bags=[BAG, dict(BAG, id="x")],
        recipes=dict(
            format="rp-companion-recipes",
            version=1,
            recipes=[recipe(), recipe(id="01000000-0000-4000-8000-000000000002", dose_g=-1)],
            photos={"0" * 64: "AAAA"},
        ),
        care=care,
        usage_totals=usage,
        last_heat_up=dict(points=[]),
    )
    recorder = Recorder(None, 1, {}, tmp_path / "shots")
    result = recorder.import_backup(root)
    assert result["recipes"] == 1 and result["care"]
    assert result["problems"] == [
        "1 recipe",
        "the bag photos",
        "1 bag",
        "2 entries in your Care history",
        "1 entry in your totals",
        "the warm-up graph",
    ]
    summary = recorder.care_summary()
    assert [event["id"] for event in summary["events"]] == ["two", "one"]
    assert summary["totals"]["shots"] == 1 and summary["totals"]["previous"][0]["shots"] == 1
    root.update(care={"version": 2}, usage_totals="broken")
    problems = recorder.import_backup(root)["problems"]
    assert "your Care history" in problems and "your totals" in problems
    assert Recorder(None, 1, {}, tmp_path / "shots").care_summary() == summary


def test_web_edits_uploads_and_downloads(tmp_path):
    recorder = Recorder(None, 1, {}, tmp_path / "shots")
    server = web_server(
        "127.0.0.1", 0, recorder, mode="ingress", api_token="t" * 20, ingress_peer="127.0.0.1"
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        request = Request(f"http://127.0.0.1:{server.server_port}/{path}", data=body)
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, response.read(), response.headers
        except HTTPError as error:
            return error.code, error.read(), error.headers

    status, body, _ = call("photo", PHOTO)
    key = json.loads(body)["id"]
    assert status == 202 and call(f"photos/{key}")[1] == PHOTO
    assert call("photo", b"not a photo")[0] == 400
    assert call("recipe-save", dict(recipe=recipe(record_photo=key), bag=BAG))[0] == 202
    status, body, _ = call("recipe-save", dict(recipe=recipe(dose_g="lots")))
    assert status == 400 and json.loads(body)["error"] == "Check the dose"
    status, body, _ = call("recipe-save", dict(recipe=recipe(id="../x")))
    assert status == 400 and "Check what you entered" in json.loads(body)["error"]
    assert json.loads(call("recipes")[1])["bags"][0]["name"] == "Synthetic Beans"
    status, exported, headers = call("export/recipes")
    assert 'filename="RP-Companion-Recipes-' in headers["Content-Disposition"]

    assert call("recipe-delete", dict(id=recipe()["id"]))[0] == 202
    padded = exported + b" " * (PART_LIMIT + 10)
    assert call("import-part?part=0", padded[:PART_LIMIT])[0] == 202
    assert call("import-part?part=2", b"x")[0] == 400
    assert call("import-part?part=1", padded[PART_LIMIT:])[0] == 202
    status, body, _ = call("import", b"")
    assert status == 202 and json.loads(body)["recipes"] == 1
    assert call("import", b"")[0] == 400
    assert call("import-part?part=0", b"not json")[0] == 202
    assert json.loads(call("import", b"")[1])["error"] == "This is not a Companion backup"

    for path in ("shots/../instance-id", "photos/" + "0" * 64, "shots/shot-unknown.jsonl", "nope"):
        assert call(path)[0] == 404
    assert call("stay", {"on": "yes"})[0] == 400
    assert call("nope", {})[0] == 404
    assert json.loads(call("care")[1])["totals"]["shots"] == 0
    server.stopping.set()
    server.shutdown()
    server.server_close()


def test_old_grinds_do_not_stop_an_import_and_a_second_import_repairs(tmp_path):
    rows = [dict(uptime=10 + i, weight_g=i, registers=[7] * 112) for i in range(31)]
    grinds = [
        dict(settled_dose_g=18.1),
        dict(start_utc="2026-10-28T15:01:00Z", settled_dose_g=None),
        dict(start_utc="yesterday", settled_dose_g=18.1),
        dict(start_utc="2026-10-28T15:03:00Z", settled_dose_g=18.2),
    ]
    shots = [
        dict(
            start_utc=f"2026-10-28T15:1{i}:00Z",
            samples=rows,
            duration_estimate_s=28.0,
            grind_workflow=grind,
            notes=f"Note {i}",
            favourite=i == 0,
        )
        for i, grind in enumerate(grinds)
    ]
    recorder = Recorder(None, 1, {}, tmp_path / "shots")
    result = recorder.import_backup(shots)
    assert (result["shots"], result["notes"], result["problems"]) == (4, 4, [])
    totals = recorder.care_summary()["totals"]
    assert (totals["shots"], totals["grinds"], totals["ground_g"]) == (4, 1, 18.2)
    # What 0.4.1 left behind: the shots, without their notes. One was written again by hand.
    keys = [row["id"] for row in recorder.history()]
    recorder.save_reviews({keys[0]: dict(notes="Mine", rating=5, favourite=False)})
    again = recorder.import_backup(shots)
    assert (again["shots"], again["known"], again["notes"]) == (0, 4, 3)
    assert recorder.saved_shot(keys[0])["notes"] == "Mine"
    assert recorder.saved_shot(keys[3])["notes"] == "Note 0" and recorder.saved_shot(keys[3])["favourite"]
    assert recorder.care_summary()["totals"] == totals


def test_failed_import_names_the_place_but_not_the_data(tmp_path, monkeypatch):
    recorder = Recorder(None, 1, {}, tmp_path / "shots")

    def broken(root):
        raise ValueError("Invalid isoformat string: 'private'")

    monkeypatch.setattr(recorder, "import_backup", broken)
    server = web_server(
        "127.0.0.1", 0, recorder, mode="ingress", api_token="t" * 20, ingress_peer="127.0.0.1"
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/" % server.server_address[1]
    try:
        urlopen(Request(base + "import-part?part=0", data=b"{}"), timeout=5).read()
        with pytest.raises(HTTPError) as caught:
            urlopen(Request(base + "import", data=b"", method="POST"), timeout=5)
        text = json.loads(caught.value.read())["error"]
        assert "ValueError in" in text and "private" not in text
    finally:
        server.shutdown()
        server.server_close()


def test_status_recovers_after_a_dropout(tls, tmp_path):  # noqa: F811
    rows = Script().idle(3).rows
    first = Machine(tls, rows)
    recorder = Recorder("127.0.0.1", first.port, first.auth(), tmp_path / "shots")
    recorder.backoff = (0.05,)
    recorder.set_stay(True)
    wait(lambda: recorder.payload()["phase"] == "ready" or first.connections >= 2)
    port = first.port
    first.close()
    wait(lambda: "busy" in recorder.status or "closed" in recorder.status)
    second = Machine(tls, rows, port=port, hold=True)
    wait(lambda: len(second.acks) >= len(rows))
    wait(lambda: recorder.status == "Waiting for a shot")
    recorder.close()
    second.close()


def test_manifest_keys_are_in_the_order_home_assistant_wants():
    root = Path(__file__).parents[2]
    keys = list(json.loads((root / "custom_components/meraki_espresso/manifest.json").read_text()))
    assert keys[:2] == ["domain", "name"] and keys[2:] == sorted(keys[2:])


def test_taste_is_kept_and_exported(run):
    recorder, _ = run(Script().idle().grind().brew().idle())
    key = recorder.payload()["last_saved"]
    recorder.save_review({"id": key, "taste": "Balanced"})
    # Saving a favourite later must not lose the taste.
    recorder.save_review({"id": key, "favourite": True})
    assert recorder.history()[0]["taste"] == "Balanced"
    assert recorder.saved_shot(key)["taste"] == "Balanced"
    assert recorder.export_backup()["shots"][0]["taste"] == "Balanced"
    with pytest.raises(ValueError, match="taste"):
        recorder.save_review({"id": key, "taste": "Chocolate"})
    recorder.save_review({"id": key, "taste": ""})
    assert recorder.history()[0]["taste"] == ""


def test_warm_up_is_announced_while_it_is_watched(run):
    cold = Script(uptime=5).warm_up(6)
    cold.rows = cold.rows[:120]
    recorder, _ = run(cold)
    assert 55 < recorder.payload()["warming"] < 70
    recorder, _ = run(Script().idle(3), folder="warm")
    assert recorder.payload()["warming"] is None
    assert recorder.payload()["live"]["heating"] == [100, 100]
