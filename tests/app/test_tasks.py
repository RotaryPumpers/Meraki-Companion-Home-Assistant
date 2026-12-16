"""Pairing, upkeep, first setup and recipes, all against a pretend machine."""

import hashlib
import io
import ipaddress
import json
import threading
import time
import zipfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from machine import Machine, Script
from meraki_bridge import setup, software
from meraki_bridge.software import Shelf
from meraki_bridge.store import Recorder
from meraki_bridge.tasks import Tasks
from stock import PUBLIC, Service, Stock, package
from test_bridge import tls  # noqa: F401
from test_engine import recipe, wait

HOST = "127.0.0.1"


@pytest.fixture
def rig(tls, tmp_path, monkeypatch):  # noqa: F811
    """A paired App, a machine and a shelf that holds a matching setup file."""
    monkeypatch.setattr("meraki_bridge.tasks.private_ipv4", str)
    monkeypatch.setattr("meraki_bridge.store.private_ipv4", str)
    monkeypatch.setattr(software, "MAX_MEMBER", 1 << 20)

    class Rig:
        pass

    rig = Rig()
    rig.service = Service(tls)
    rig.stock = Stock(tmp_path / "machine", rig.service.auth(), monkeypatch)
    rig.recorder = Recorder(
        HOST, rig.service.port, rig.service.auth(), tmp_path / "shots", tmp_path / "pairing.json"
    )
    rig.online, original = {}, setup.files

    def fetch(address, limit):
        if address not in rig.online:
            raise OSError
        return rig.online[address]

    def shelf(busy=False):
        tool = rig.stock.installer()
        capture = rig.stock.capture(busy).encode()
        monkeypatch.setattr(setup, "files", lend(original, capture))
        rig.capture = ("rp-capture-armv7", len(capture), hashlib.sha256(capture).hexdigest())
        made = package(tmp_path / "made.zip")
        known = dict(
            sha=hashlib.sha256(tool).hexdigest(),
            size=len(tool),
            package=hashlib.sha256(made.read_bytes()).hexdigest(),
        )
        kit = io.BytesIO()
        with zipfile.ZipFile(kit, "w") as out:
            out.write(made, "assets/RP-Machine-beta-0.3.0.zip")
            out.writestr("assets/installer-armv7", tool)
        rig.kit = kit
        return Shelf(tmp_path / "software", PUBLIC, {"beta-0.3.0": known}, fetch)

    def tasks(**options):
        network = lambda: (ipaddress.IPv4Interface("127.0.0.1/24"), None)  # noqa: E731
        made = Tasks(rig.recorder, shelf(**options), network)
        made.shell_port, made.control_port = rig.stock.port, rig.service.port
        made.pause, made.serve_port, made.capture = 0.01, 0, rig.capture
        rig.tasks = made
        return made

    rig.make = tasks
    tasks()
    yield rig
    rig.recorder.close()
    rig.service.close()
    rig.stock.close()


def lend(files, capture):
    """The package is too small to hold a working idle check, so it is swapped in here."""
    from contextlib import contextmanager
    from unittest.mock import patch

    @contextmanager
    def lending(kit, installer, address, port, public=None):
        original = zipfile.ZipFile.read

        def read(self, name, *rest):
            return capture if name == "rp-capture-armv7" else original(self, name, *rest)

        with patch.object(zipfile.ZipFile, "read", read):
            context = files(kit, installer, address, port)
            url = context.__enter__()
        try:
            yield url
        finally:
            context.__exit__(None, None, None)

    return lending


def done(tasks):
    wait(lambda: not tasks.job["running"], 20)
    return tasks.job


def stocked(rig):
    rig.kit.seek(0)
    return rig.tasks.take(rig.kit)


def installed(rig):
    folder = rig.stock.root / "customer/rotarypumpers-beta-recovery/pairing"
    folder.mkdir(parents=True)
    (rig.stock.root / "customer/rotarypumpers-beta").mkdir()
    (folder / "phone-pairing.json").write_text((rig.stock.root / "export").read_text())


# Pairing ------------------------------------------------------------------------


def test_pairs_after_a_new_installation(rig):
    installed(rig)
    rig.recorder.auth = dict(token="0" * 64, certificate_sha256="1" * 64)
    rig.tasks.pair({})
    assert done(rig.tasks)["ok"], rig.tasks.job
    assert rig.recorder.auth["token"] == rig.service.token
    saved = json.loads(rig.recorder.pairing_file.read_text())
    assert saved["host"] == HOST and rig.recorder.pairing_file.stat().st_mode & 0o77 == 0
    assert len(rig.stock.commands) == 1 and rig.service.maintenance == []
    assert rig.service.token not in json.dumps(rig.tasks.state())


def test_a_pairing_that_does_not_work_is_not_saved(rig):
    installed(rig)
    before = rig.recorder.auth
    rig.service.token = "c" * 64
    rig.tasks.pair({})
    assert not done(rig.tasks)["ok"]
    assert rig.recorder.auth is before and not rig.recorder.pairing_file.exists()


def test_stock_machine_has_no_pairing(rig):
    rig.tasks.pair({"host": HOST})
    assert "Set up your Meraki first" in done(rig.tasks)["text"]


@pytest.mark.parametrize("extra", [{"private_key_pem": "x"}, {"token": "short"}, {"port": 1}])
def test_odd_pairing_files_are_refused(rig, extra):
    installed(rig)
    path = rig.stock.root / "customer/rotarypumpers-beta-recovery/pairing/phone-pairing.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), **extra)))
    rig.tasks.pair({})
    assert not done(rig.tasks)["ok"]


def test_finds_the_machine(rig, monkeypatch):
    rig.tasks.network = lambda: (ipaddress.IPv4Interface("127.0.0.2/24"), None)
    rig.tasks.find()
    assert HOST in (done(rig.tasks)["found"] or [])


# Recording steps aside ----------------------------------------------------------


def test_recording_steps_aside_and_returns(rig, tls):  # noqa: F811
    listener = Machine(tls, Script().idle(3).rows, hold=True)
    rig.recorder.port = listener.port
    rig.recorder.set_stay(True)
    wait(lambda: len(listener.acks) >= 6)
    with rig.recorder.away():
        assert not rig.recorder.payload()["recording"] and not rig.recorder.start()
        assert rig.recorder.stay
        with pytest.raises(ValueError, match="busy"):
            with rig.recorder.away():
                pass
    wait(lambda: listener.connections == 2)
    assert rig.recorder.payload()["recording"]
    rig.recorder.phase = "brewing"
    with pytest.raises(ValueError, match="finished"):
        with rig.recorder.away():
            pass
    rig.recorder.phase = None
    rig.recorder.close()
    listener.close()


def test_one_task_at_a_time(rig):
    gate = threading.Event()
    rig.tasks.begin("look", lambda: gate.wait(5) and "Fine")
    with pytest.raises(ValueError, match="busy"):
        rig.tasks.look()
    gate.set()
    assert done(rig.tasks)["text"] == "Fine"
    rig.tasks.clear()
    assert rig.tasks.state()["job"] is None


# Software -----------------------------------------------------------------------


def test_only_genuine_packages(rig, tmp_path):
    shelf = rig.tasks.shelf
    with open(package(tmp_path / "a.zip", "beta-0.4.0"), "rb") as file:
        assert shelf.put(file) == "beta-0.4.0"
    stranger = Ed25519PrivateKey.generate()
    for bad in (
        package(tmp_path / "b.zip", key=stranger),
        package(tmp_path / "c.zip", spoil="rp-capture-armv7"),
    ):
        with open(bad, "rb") as file, pytest.raises(ValueError, match="not genuine"):
            shelf.put(file)
    with pytest.raises(ValueError, match="can't be read"):
        shelf.put(io.BytesIO(b"hello"))
    assert shelf.version == "beta-0.4.0" and not shelf.can_install


def test_signature_check_matches_a_known_library():
    for i in range(6):
        key = Ed25519PrivateKey.from_private_bytes(bytes([i + 1]) * 32)
        public, message = key.public_key().public_bytes_raw(), b"message %d" % i
        signature = key.sign(message)
        assert software.signed(message, signature, public)
        assert not software.signed(message + b"!", signature, public)
        assert not software.signed(message, signature[:32] + bytes(32), public)
        high = int.from_bytes(signature[32:], "little") + software.L
        assert not software.signed(message, signature[:32] + high.to_bytes(32, "little"), public)
    assert not software.signed(b"x", bytes(64), bytes([1]) + bytes(31))


def publish(rig, tmp_path, version, name="RP-Machine-{}.zip", **flags):
    data = package(tmp_path / "online.zip", version).read_bytes()
    name = name.format(version)
    assets = [dict(name=n, browser_download_url="u/" + n) for n in (name, name + ".sha256")]
    rig.online[software.RELEASES] = json.dumps([dict(assets=assets, **flags)]).encode()
    rig.online["u/" + name] = data
    rig.online["u/" + name + ".sha256"] = (hashlib.sha256(data).hexdigest() + "  " + name).encode()
    return data


def test_updates_the_machine(rig, tmp_path):
    data = publish(rig, tmp_path, "beta-0.4.0")
    rig.tasks.look()
    assert "ready to install" in done(rig.tasks)["text"]
    assert rig.tasks.state()["software"]["update"] == "beta-0.4.0"

    def finish(op):
        rig.service.version, rig.service.last = "beta-0.4.0", {"status": "healthy"}

    rig.service.after = finish
    rig.tasks.update({})
    assert done(rig.tasks)["ok"], rig.tasks.job
    assert rig.service.maintenance == [("update", data)]


def test_drafts_and_damaged_downloads_are_ignored(rig, tmp_path):
    publish(rig, tmp_path, "beta-0.4.0", draft=True)
    assert rig.tasks.shelf.newest() is None
    publish(rig, tmp_path, "beta-0.4.0")
    rig.online["u/RP-Machine-beta-0.4.0.zip"] += b"x"
    rig.tasks.update({})
    assert "incomplete" in done(rig.tasks)["text"]
    assert rig.service.maintenance == []


def test_update_that_rolls_back_is_reported(rig, tmp_path):
    publish(rig, tmp_path, "beta-0.4.0")
    rig.service.last = {"status": "healthy", "at": "before"}
    rig.service.after = lambda op: setattr(rig.service, "last", {"status": "rolled_back"})
    rig.tasks.update({})
    assert "went back to beta-0.3.0" in done(rig.tasks)["text"]


def test_refusal_is_plain(rig, tmp_path):
    publish(rig, tmp_path, "beta-0.4.0")
    rig.service.reply = {"status": "refused", "reason": "/customer/secret path"}
    rig.tasks.update({})
    assert done(rig.tasks)["text"].startswith("The machine was not ready")


def test_downloads_stay_on_github():
    for address in ("http://github.com/x", "https://example.com/x", "file:///etc/passwd"):
        with pytest.raises(OSError):
            software.download(address, 10)


def test_removes_companion(rig):
    installed(rig)
    (rig.stock.root / "started").touch()

    def gone(op):
        import shutil

        (rig.stock.root / "started").unlink()
        for name in ("rotarypumpers-beta", "rotarypumpers-beta-recovery"):
            shutil.rmtree(rig.stock.root / "customer" / name)

    rig.service.after = gone
    with pytest.raises(ValueError, match="Confirm"):
        rig.tasks.remove({})
    rig.tasks.remove({"confirm": "remove"})
    assert "back to stock" in done(rig.tasks)["text"]
    assert not rig.recorder.paired() and rig.service.maintenance == [("remove", b"")]


def test_unconfirmed_removal_keeps_the_pairing(rig):
    installed(rig)
    (rig.stock.root / "customer/demo.sh").write_text("modified")
    rig.tasks.remove({"confirm": "remove"})
    assert "not confirmed" in done(rig.tasks)["text"] and rig.recorder.paired()


# First setup --------------------------------------------------------------------

YES = {"host": HOST, "label": True, "board": True}


def network(tasks, port):
    tasks.network = lambda: (ipaddress.IPv4Interface("127.0.0.1/24"), port)


@pytest.fixture
def ready(rig):
    assert stocked(rig) == {"version": "beta-0.3.0", "can_install": True}
    rig.recorder.unpair()
    network(rig.tasks, 8097)
    return rig


def test_sets_up_a_stock_machine(ready):
    tasks, stock = ready.tasks, ready.stock
    tasks.check({"host": HOST})
    assert done(tasks)["ok"], tasks.job
    assert stock.actions() == []
    tasks.install(YES)
    assert done(tasks)["ok"], tasks.job
    assert stock.actions() == ["--self-test", "--plan", "--stage", "--activate", "--confirm-live"]
    assert ready.recorder.paired() and ready.recorder.auth["token"] == ready.service.token
    assert tasks.backup.read_text() == "#!/bin/sh\nstock\n"
    assert tasks.backup.stat().st_mode & 0o77 == 0
    assert not list(stock.root.glob("rp-phone*"))


@pytest.mark.parametrize("missing", ["label", "board"])
def test_setup_needs_both_checks(ready, missing):
    with pytest.raises(ValueError, match="Confirm both"):
        ready.tasks.install(dict(YES, **{missing: False}))


def test_setup_needs_its_file(rig):
    with pytest.raises(ValueError, match="setup file"):
        rig.tasks.install(YES)


@pytest.mark.parametrize(
    "path, words",
    [("proc/77/exe", "display version 1.1.1-70"), ("customer/demo.sh", "already set up")],
)
def test_unknown_machines_are_left_alone(ready, path, words):
    (ready.stock.root / path).write_text("other")
    ready.tasks.install(YES)
    assert words in done(ready.tasks)["text"]
    assert ready.stock.actions() == [] and not any("wget" in c for c in ready.stock.commands)


def test_busy_machine_is_left_alone(ready):
    ready.make(busy=True)
    stocked(ready)
    network(ready.tasks, 8097)
    ready.tasks.install(YES)
    assert "busy" in done(ready.tasks)["text"]
    assert ready.stock.actions() == [] and ready.stock.files() == ["demo.sh"]


def test_full_machine_is_left_alone(ready):
    plan = dict(json.loads((ready.stock.root / "plan").read_text()), storage_headroom_ok=False)
    (ready.stock.root / "plan").write_text(json.dumps(plan))
    ready.tasks.install(YES)
    assert "Nothing was installed" in done(ready.tasks)["text"]
    assert ready.stock.actions() == ["--self-test", "--plan"]


@pytest.mark.parametrize("step, undo", [("--stage", "--abort-prepared"), ("--activate", "--abort-prepared")])
def test_failed_setup_is_undone_once(ready, step, undo):
    (ready.stock.root / f"fail{step}").touch()
    ready.tasks.install(YES)
    assert "back to stock" in done(ready.tasks)["text"]
    assert ready.stock.actions()[-1] == undo and ready.stock.actions().count(step) == 1
    assert ready.stock.files() == ["demo.sh"] and not ready.recorder.paired()


def test_unconfirmed_undo_says_so(ready):
    for step in ("--stage", "--abort-prepared"):
        (ready.stock.root / f"fail{step}").touch()
    ready.tasks.install(YES)
    assert "recovery kit" in done(ready.tasks)["text"]


def test_nothing_is_undone_once_it_runs(ready):
    ready.service.token = "c" * 64
    ready.tasks.install(YES)
    text = done(ready.tasks)["text"]
    assert "Use Pair" in text and "do not set it up again" in text.lower()
    assert ready.stock.actions()[-1] == "--activate" and not ready.recorder.paired()


def test_late_confirmation_keeps_the_pairing(ready):
    (ready.stock.root / "fail--confirm-live").touch()
    ready.tasks.install(YES)
    assert "installed and paired" in done(ready.tasks)["text"] and ready.recorder.paired()


def test_short_download_stops_before_anything_is_installed(ready, monkeypatch):
    name, size, sha = ready.tasks.capture
    ready.tasks.capture = (name, size + 1, sha)
    ready.tasks.install(YES)
    assert "did not arrive complete" in done(ready.tasks)["text"]
    assert ready.stock.actions() == []
    assert sum("wget" in c for c in ready.stock.commands) == 4


# Recipes ------------------------------------------------------------------------


@pytest.fixture
def cook(rig):
    row = recipe(brew_c=92, yield_g=38, dose_g=18.5, preinfusion_mode="on", home_color="steel_blue")
    del row["bag_id"]
    rig.recorder.recipe_save({"recipe": row})
    rig.row = row
    return rig


def sent(rig):
    return [q["type"] for q in rig.service.asked if q["type"].startswith("set_")]


def test_puts_a_recipe_on_the_machine(cook):
    cook.tasks.apply(cook.row)
    assert done(cook.tasks)["ok"], cook.tasks.job
    assert sent(cook) == ["set_temperature", "set_yield", "set_dose", "set_preinfusion", "set_home"]
    assert cook.service.values == dict(celsius=92, yield_raw=380, dose_raw=185)
    assert cook.service.preinfusion["enabled"] is True
    assert cook.service.asked[-1]["home"] == {"color": "steel_blue", "name": "Morning"}
    assert len({q["id"] for q in cook.service.asked}) == len(cook.service.asked)
    assert "grinder to 12" in cook.tasks.job["text"]
    assert cook.recorder.library.selected == cook.row["id"]
    assert cook.tasks.change is None and not cook.tasks.file.exists()


def test_preinfusion_is_left_alone_when_not_set(cook):
    cook.recorder.recipe_save({"recipe": dict(cook.row, preinfusion_mode="keep")})
    cook.tasks.apply(cook.row)
    assert done(cook.tasks)["ok"] and "set_preinfusion" not in sent(cook)
    assert not any(q["type"] == "get_preinfusion" for q in cook.service.asked)


@pytest.mark.parametrize("change", [{"brew_c": 92.5}, {"brew_c": 97}, {"yield_g": 36.5}, {"dose_g": 31}])
def test_values_the_machine_cannot_take(cook, change):
    cook.recorder.recipe_save({"recipe": dict(cook.row, **change)})
    with pytest.raises(ValueError, match="The machine takes"):
        cook.tasks.apply(cook.row)
    assert cook.service.asked == []


def test_a_lost_answer_is_never_sent_again(cook):
    def lose(request):
        if request["type"] == "set_yield":
            cook.service.process(request)
            raise ConnectionAbortedError

    cook.service.hook = lose
    cook.tasks.apply(cook.row)
    assert not done(cook.tasks)["ok"]
    assert sent(cook) == ["set_temperature", "set_yield"]
    state = cook.tasks.state()["change"]
    assert "Stopped at Yield" in state["text"] and "Already set: Temperature" in state["text"]
    with pytest.raises(ValueError, match="last recipe change"):
        cook.tasks.apply(cook.row)
    # The same after a restart. Asking sends no change.
    cook.make()
    assert cook.tasks.state()["change"] == state
    cook.service.hook = lambda request: None
    cook.service.epoch = "d" * 32
    cook.tasks.result()
    assert "confirms Yield at 38 g" in done(cook.tasks)["text"]
    assert sent(cook) == ["set_temperature", "set_yield"]
    cook.tasks.checked()
    assert cook.tasks.change is None
    cook.tasks.apply(cook.row)
    assert done(cook.tasks)["ok"]


def test_stops_when_the_machine_restarts(cook):
    cook.service.hook = lambda q: q["type"] == "set_temperature" and setattr(cook.service, "epoch", "d" * 32)
    cook.tasks.apply(cook.row)
    assert "restarted" in done(cook.tasks)["text"] and sent(cook) == ["set_temperature"]


@pytest.mark.parametrize("wrong", [{"celsius": 88}, {"dose_raw": 0}, {"status": "incomplete"}])
def test_every_step_must_be_confirmed(cook, wrong):
    process = cook.service.process
    cook.service.process = lambda q: dict(process(q), **(wrong if q["type"] == "set_yield" else {}))
    cook.tasks.apply(cook.row)
    assert not done(cook.tasks)["ok"] and sent(cook)[-1] == "set_yield"


def test_old_software_and_wrong_pairing_change_nothing(cook):
    cook.service.able = {"recipe_return_home": False}
    cook.tasks.apply(cook.row)
    assert "newer Companion software" in done(cook.tasks)["text"]
    cook.recorder.auth = dict(cook.recorder.auth, certificate_sha256="1" * 64)
    cook.tasks.apply(cook.row)
    assert "new pairing" in done(cook.tasks)["text"] and "Nothing was changed" in cook.tasks.job["text"]
    assert sent(cook) == [] and cook.tasks.change is None


def test_home_name_is_only_cosmetic(cook):
    process = cook.service.process
    cook.service.process = lambda q: {"status": "error"} if q["type"] == "set_home" else process(q)
    cook.tasks.apply(cook.row)
    assert done(cook.tasks)["ok"] and "Only the name" in cook.tasks.job["text"]


def test_machine_text_is_never_shown(cook):
    process = cook.service.process
    bad = {"status": "incomplete", "message": "secret 10.0.0.9"}
    cook.service.process = lambda q: bad if q["type"] == "set_dose" else process(q)
    cook.tasks.apply(cook.row)
    done(cook.tasks)
    assert "secret" not in json.dumps(cook.tasks.state())


# The dashboard ------------------------------------------------------------------


def test_only_the_dashboard_can_press_the_buttons(cook):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from meraki_bridge.web import web_server

    servers = [
        web_server(HOST, 0, cook.recorder, mode=mode, api_token="t", ingress_peer=HOST, tasks=given)
        for mode, given in (("ingress", cook.tasks), ("api", None))
    ]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(server, path, body=b"{}", marked=True):
        headers = {"Authorization": "Bearer t"}
        if marked:
            headers["X-Meraki-Action"] = path
        url = f"http://{HOST}:{server.server_address[1]}/"
        try:
            with urlopen(Request(url + path, body, headers), timeout=10) as answer:
                return answer.status
        except HTTPError as error:
            return error.code

    page, api = servers
    body = json.dumps({"id": cook.row["id"]}).encode()
    assert post(page, "task/apply", body, marked=False) == 404
    assert post(api, "task/apply", body) == 404 and post(api, "task/remove") == 404
    assert cook.service.asked == []
    assert post(page, "task/apply", body) == 202
    time.sleep(0.05)
    assert done(cook.tasks)["ok"]
    url = f"http://{HOST}:{api.server_address[1]}/state"
    state = json.load(urlopen(Request(url, headers={"Authorization": "Bearer t"}), timeout=5))
    assert "tasks" not in state
    for server in servers:
        server.shutdown()
        server.server_close()
