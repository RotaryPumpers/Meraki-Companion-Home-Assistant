"""Build 145 setup/removal cases ported against invented machines only."""

import copy
import hashlib
import io
import json
import tarfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from meraki_bridge import removal, setup
from meraki_bridge.recovery import Receiver, verify_archive
from meraki_bridge.shell import Stop
from meraki_bridge.software import Shelf
from test_bridge import tls  # noqa: F401
from test_tasks import HOST, YES, done, ready, rig  # noqa: F401


def idle(**changes):
    regs = [0] * 112
    regs[33] = 0x101
    regs[80:83] = [0x3556, 0x312E, 0x342E]
    regs[67], regs[49], regs[61] = 120, 122, 60
    for k, v in changes.items():
        regs[int(k)] = v
    return "\n".join(
        [json.dumps(dict(type="metadata", display_sha256=setup.DISPLAY, pid="77"))]
        + [json.dumps(dict(type="sample", seq=i, registers=regs)) for i in range(10)]
        + ["RP_IDLE_RC=0"]
    )


@pytest.mark.parametrize("volts", [85, 100, 120, 135])
def test_electrical_window_matches_approved_build145(volts):
    setup.require_supported(setup.electrical_samples(idle(**{"49": volts}), "77"))


@pytest.mark.parametrize("change", [{"49": 84}, {"49": 136}, {"67": 220}, {"61": 50}, {"80": 0}])
def test_wrong_electrical_stops(change):
    with pytest.raises(Stop, match="85–135"):
        setup.require_supported(setup.electrical_samples(idle(**change), "77"))


@pytest.mark.parametrize("register", [6, 16, 22, 24, 52, 33])
def test_real_activity_is_refused(register):
    with pytest.raises(Stop, match="activity"):
        setup.electrical_samples(idle(**{str(register): 0x40 if register == 33 else 1}), "77")


@pytest.mark.parametrize("change", ["sequence", "identity", "exit", "short"])
def test_incomplete_idle_is_refused(change):
    text = idle()
    if change == "sequence":
        text = text.replace('"seq": 5', '"seq": 4')
    elif change == "identity":
        text = text.replace('"pid": "77"', '"pid": "78"')
    elif change == "exit":
        text = text.replace("RP_IDLE_RC=0", "RP_IDLE_RC=2")
    else:
        text = "\n".join(text.splitlines()[:-2]) + "\nRP_IDLE_RC=0"
    with pytest.raises(Stop):
        setup.electrical_samples(text, "77")


def test_retained_plan_requires_verified_readiness():
    from stock import PLAN

    plan = dict(PLAN, state="uninstalled", install_preflight=dict(ready=True, kind="retained"))
    setup.check_plan(json.dumps(plan))
    for bad in (
        dict(plan, install_preflight={}),
        dict(plan, transaction_pending=True),
        dict(plan, memory_headroom_ok=False),
        dict(plan, install_preflight=dict(ready=False, kind="retained")),
    ):
        with pytest.raises(Stop):
            setup.check_plan(json.dumps(bad))


def test_bundled_files_are_the_pinned_build145_bytes(tmp_path):
    shelf = Shelf(tmp_path).bundled()
    root = Path(__file__).parents[2] / "meraki_companion/rootfs/app/phone-setup"
    manifest = json.loads((root / "SHA256.json").read_text())
    assert set(manifest) == {"RP-Machine-beta-0.3.0.zip", "installer-armv7", "service-return-armv7"}
    for name, row in manifest.items():
        raw = (root / name).read_bytes()
        assert len(raw) == row["size"] and hashlib.sha256(raw).hexdigest() == row["sha256"]
    assert shelf.can_install
    assert shelf.installers["beta-0.3.0"]["sha"] == manifest["installer-armv7"]["sha256"]
    assert removal.SHA == manifest["service-return-armv7"]["sha256"]
    assert not shelf.fetch.__name__ == "called"


def test_setup_simulator_modified_stock_then_install(ready):  # noqa: F811
    stock = ready.stock
    original = (stock.root / "customer/demo.sh").read_bytes()
    (stock.root / "customer/demo.sh").write_text("synthetic modified startup")
    ready.tasks.install(YES)
    assert not done(ready.tasks)["ok"]
    assert not stock.actions()
    print("SIMULATOR PASS: modified startup refused; no installer action")
    (stock.root / "customer/demo.sh").write_bytes(original)
    ready.tasks.install(YES)
    result = done(ready.tasks)
    assert result["ok"], result["text"]
    assert ready.recorder.paired()
    assert stock.actions() == ["--self-test", "--plan", "--stage", "--activate", "--confirm-live"]
    assert ready.tasks.backup.read_bytes() == original
    print("SIMULATOR PASS: stock startup installed; backup verified before changes; pairing saved")


class MemoryStore:
    def __init__(self):
        self.state = None

    def load(self):
        return copy.deepcopy(self.state)

    def save(self, state):
        self.state = copy.deepcopy(state)

    def clear(self):
        self.state = None


class World:
    def __init__(self):
        self.store = MemoryStore()
        self.boot = 1
        self.hardware = ":".join(f"{n:02x}" for n in range(6))
        self.phase = "not_prepared"
        self.fail = None
        self.restarts = True
        self.after_finish = False
        self.stalls = 0
        self.calls = []
        self.messages = []

    def stamp(self):
        return self.hardware + " " + str(uuid.UUID(int=self.boot))

    @contextmanager
    def open(self, host, clean):
        world = self

        class Machine:
            def stamp(self):
                if world.stalls:
                    world.stalls -= 1
                    raise TimeoutError
                return world.stamp()

            def action(self, action):
                world.calls.append(action)
                if world.fail == action:
                    raise Stop("Synthetic failure")
                if action == "plan":
                    return dict(type="service_return_plan", version=removal.VERSION, phase=world.phase)
                if action == "prepare":
                    world.phase = "prepared"
                if action == "finish":
                    assert world.boot >= 2
                    world.phase = "not_prepared"
                    if world.after_finish:
                        world.boot += 1
                if action == "verify":
                    assert world.boot >= 3
                return dict(
                    type="service_return_result",
                    version=removal.VERSION,
                    action=action,
                    status="verified",
                    factory_reset_performed=False,
                    restart_required=action in ("prepare", "finish"),
                )

            def backup(self):
                world.calls.append("backup")
                if world.fail == "backup":
                    raise Stop("Synthetic backup failure")
                return dict(file="synthetic", sha256="invented")

        yield Machine()

    def delay(self):
        if self.restarts:
            self.boot += 1

    def run(self, clean=False):
        removal.Workflow(self.store, self.open, self.messages.append, self.delay, attempts=3).run(
            "localhost", clean
        )

    def saved(self, phase, **extra):
        self.store.save(
            dict(
                host="localhost",
                hardware=self.hardware,
                boot=str(uuid.UUID(int=2)),
                phase=phase,
                backup={},
                clean=False,
                **extra,
            )
        )


def test_removal_simulator_backup_and_two_boots():
    w = World()
    w.run()
    assert w.store.state is None and w.boot == 3
    assert (
        w.calls.index("backup") < w.calls.index("prepare") < w.calls.index("finish") < w.calls.index("verify")
    )
    print(
        "SIMULATOR PASS: service-return removal restored stock after verified backup and two manual restart identities"
    )


@pytest.mark.parametrize("step", ["clear-abandoned", "backup", "prepare", "finish", "verify"])
def test_removal_failure_never_reports_success(step):
    w = World()
    w.fail = step
    with pytest.raises(Stop):
        w.run()
    if step == "backup":
        assert "prepare" not in w.calls
    if step in ("finish", "verify"):
        assert w.store.state is not None


def test_removal_timeout_resumes_without_repeating_prepare():
    w = World()
    w.restarts = False
    with pytest.raises(Stop, match="Restart"):
        w.run()
    assert "finish" not in w.calls and w.store.state
    w.boot = 2
    w.restarts = True
    w.run()
    assert w.calls.count("prepare") == 1 and w.calls.count("finish") == 1


def test_removal_rejects_a_different_machine():
    w = World()
    w.restarts = False
    with pytest.raises(Stop):
        w.run()
    w.hardware = ":".join(f"{n:02x}" for n in range(6, 12))
    w.boot = 2
    with pytest.raises(Stop, match="different machine"):
        w.run()
    assert "finish" not in w.calls


@pytest.mark.parametrize("phase", ["finishing", "restart2", "verifying"])
def test_removal_resumes_each_saved_phase(phase):
    w = World()
    w.boot = 3
    w.phase = "prepared" if phase == "finishing" else "not_prepared"
    w.saved(phase)
    w.run()
    assert not w.store.state
    assert "prepare" not in w.calls and "backup" not in w.calls
    if phase == "restart2":
        assert w.boot == 4  # Legacy state conservatively requires another boot.
    if phase == "verifying":
        assert w.calls == ["verify"]


def test_boot_before_finish_does_not_count_as_second_restart():
    w = World()
    w.boot = 3
    w.phase = "prepared"
    w.saved("finishing")
    w.run()
    assert w.boot == 4


def test_second_restart_already_done_is_accepted():
    w = World()
    w.after_finish = True
    w.run()
    assert w.boot == 3 and any("already done" in m for m in w.messages)


def test_malformed_finish_boot_does_not_verify():
    w = World()
    w.saved("restart2", finishBoot="invalid")
    with pytest.raises(Stop, match="boot identity"):
        w.run()
    assert "verify" not in w.calls


def test_removal_mode_cannot_change():
    w = World()
    w.restarts = False
    with pytest.raises(Stop):
        w.run(True)
    with pytest.raises(Stop, match="mode"):
        w.run(False)


def test_second_restart_stalled_shell_is_bounded_and_resumes():
    w = World()
    w.boot = 3
    w.stalls = 2
    w.saved("restart2", finishBoot=str(uuid.UUID(int=2)))
    w.run()
    assert w.calls == ["verify"]


def recovery_archive():
    raw = b"synthetic startup\n"
    manifest = dict(
        schema=1,
        files=[
            dict(Path="customer/demo.sh", Kind="file", Size=len(raw), SHA=hashlib.sha256(raw).hexdigest())
        ],
    )
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as out:
        for name, data in [
            ("recovery-manifest.json", json.dumps(manifest).encode()),
            ("customer/demo.sh", raw),
        ]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            out.addfile(info, io.BytesIO(data))
    return b.getvalue()


def test_backup_receipt_is_reverified_on_resume(tmp_path):
    store = removal.Store(tmp_path)
    store.backups.mkdir()
    name = "removal-" + str(uuid.uuid4()) + ".tar.gz"
    p = store.backups / name
    p.write_bytes(recovery_archive())
    verify_archive(p)
    store.save(dict(backup=dict(file=name, sha256=hashlib.sha256(p.read_bytes()).hexdigest())))
    assert store.load()
    p.write_bytes(b"changed")
    with pytest.raises(Stop, match="missing or changed"):
        store.load()


def test_encrypted_backup_matches_phone_protocol(tmp_path):
    import base64
    import hmac
    from email.message import Message

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    receiver = Receiver(tmp_path)
    raw = recovery_archive()
    key = __import__("secrets").token_bytes(32)
    public = serialization.load_der_public_key(base64.b64decode(receiver.public))
    wrapped = base64.b64encode(
        public.encrypt(
            key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
        )
    ).decode()
    encrypted = b"".join(
        AESGCM(key).encrypt(i.to_bytes(12, "big"), raw[at : at + 32768], None)
        for i, at in enumerate(range(0, len(raw), 32768))
    )
    headers = Message()
    for k, v in {
        "X-RP-Bytes": str(len(raw)),
        "X-RP-Key": wrapped,
        "Content-Length": str(len(encrypted)),
        "X-RP-Auth": hmac.new(
            bytes.fromhex(receiver.token), f"rp-backup-v1\n{wrapped}\n{len(raw)}".encode(), hashlib.sha256
        ).hexdigest(),
    }.items():
        headers[k] = v
    results = []
    request = SimpleNamespace(
        headers=headers,
        rfile=io.BytesIO(encrypted),
        wfile=io.BytesIO(),
        connection=SimpleNamespace(settimeout=lambda _: None),
        send_response=lambda code: results.append(code),
        send_header=lambda *a: None,
        end_headers=lambda: None,
        send_error=lambda *a: results.append(a[0]),
    )
    receiver.receive(request)
    assert results == [200] and receiver.path.read_bytes() == raw
    receipt = receiver.verified(
        "RP_PRIVATE_BACKUP_VERIFIED sha256=" + hashlib.sha256(raw).hexdigest() + " machine_files_modified=no"
    )
    assert receipt["file"] == receiver.path.name
    assert receiver.path.stat().st_mode & 0o77 == 0
    with pytest.raises(Stop):
        receiver.verified("not verified")


def test_removal_stager_refuses_unknown_or_symlink(tmp_path):
    class Shell:
        def run(self, command):
            return "RP_TOOL_SHA=" + hashlib.sha256(b"invented unknown").hexdigest()

    with pytest.raises(Stop, match="unrecognized"):
        removal.Tool(Shell(), "unused").stage()

    class Link:
        def run(self, command):
            return "RP_TOOL_UNSAFE"

    with pytest.raises(Stop, match="identity"):
        removal.Tool(Link(), "unused").stage()


def test_template_has_exact_install_warning_and_requires_acknowledgement():
    from meraki_bridge import install_warning

    assert install_warning.TITLE == "Before you install"
    assert "You install at your own risk." in install_warning.TEXT
    assert "US 120 V machine with display 1.1.1-70 and controller 5.1.4" in install_warning.TEXT
    source = (Path(__file__).parents[2] / "meraki_companion/rootfs/app/www/app.js").read_text()
    assert "id: 'install-accept'" in source
    assert "disabled: true" in source and "install.disabled = !tick.checked" in source


def test_guarded_stager_reuses_only_approved_idle_tool():
    class Shell:
        def __init__(self):
            self.commands = []

        def run(self, c):
            self.commands.append(c)
            if "RP_TOOL_SHA=" in c:
                return "RP_TOOL_SHA=" + removal.SHA
            if c.startswith("if { command -v readlink"):
                return "OK"
            if "--self-test" in c:
                return (
                    "RP_SERVICE_RETURN_SELF_TEST_OK version="
                    + removal.VERSION
                    + " device_access=no catalog_paths=99"
                )
            return ""

    shell = Shell()
    tool = removal.Tool(shell, "unused")
    tool.stage()
    tool.close()
    assert not any("wget" in c for c in shell.commands)
    assert "--self-test" in shell.commands[-2] or any("--self-test" in c for c in shell.commands)
    assert "sha256sum <" in shell.commands[-1] and "readlink" in shell.commands[-1]


def test_stager_rejects_running_approved_tool():
    class Shell:
        def run(self, c):
            return "RP_TOOL_SHA=" + removal.SHA if "RP_TOOL_SHA=" in c else "BUSY"

    with pytest.raises(Stop, match="already running"):
        removal.Tool(Shell(), "unused").stage()


def test_boot_check_never_sends_power_or_serial_commands():
    source = (Path(__file__).parents[2] / "meraki_companion/rootfs/app/meraki_bridge/removal.py").read_text()
    assert 'shell.run("reboot' not in source and 'shell.run("poweroff' not in source
    assert "/dev/tty" not in source


def test_applied_recipe_survives_restart_and_invalidates_on_new_reading(rig):  # noqa: F811
    import time

    from meraki_bridge.tasks import Tasks
    from test_engine import recipe

    row = recipe(brew_c=92, yield_g=38, dose_g=18.5, preinfusion_mode="on")
    row.pop("bag_id", None)
    rig.recorder.recipe_save({"recipe": row})
    rig.tasks.apply({"id": row["id"]})
    assert done(rig.tasks)["ok"]
    assert rig.tasks.state()["applied_recipe"] == row["id"]
    restarted = Tasks(rig.recorder, rig.tasks.shelf, rig.tasks.network)
    assert restarted.state()["applied_recipe"] == row["id"]
    rig.recorder.live = dict(target=92, yield_target=38, dose_target=18.5, preinfusion=True)
    rig.recorder.updated = time.monotonic()
    assert restarted.applied_state() == row["id"]
    rig.recorder.live["yield_target"] = 40
    assert restarted.applied_state() is None and not restarted.applied_file.exists()


def test_another_applied_recipe_replaces_the_record_badge(rig):  # noqa: F811
    from test_engine import recipe

    row = recipe()
    row.pop("bag_id", None)
    rig.recorder.recipe_save({"recipe": row})
    rig.tasks.apply({"id": row["id"]})
    assert done(rig.tasks)["ok"]
    newer = dict(row, id=str(uuid.uuid4()), name="Another synthetic recipe", yield_g=40)
    rig.recorder.recipe_save({"recipe": newer})
    rig.tasks.apply({"id": newer["id"]})
    assert done(rig.tasks)["ok"] and rig.tasks.applied_state() == newer["id"]
    assert rig.tasks.applied_state() != row["id"]


def test_service_return_transport_end_to_end(rig, tmp_path, monkeypatch):  # noqa: F811
    """Real local file/backup transports and shells; the executable is a pretend machine tool."""
    import sys

    from stock import script
    from test_tasks import installed, network

    installed(rig)
    root = rig.stock.root
    (root / "proc/meminfo").write_text("MemAvailable: 45000 kB\n")
    hardware = ":".join(f"{i:02x}" for i in range(6))
    for name, text in [
        ("sys/class/net/wlan0/address", hardware),
        ("proc/sys/kernel/random/boot_id", str(uuid.UUID(int=1))),
    ]:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n")
    raw_backup = recovery_archive()
    package = tmp_path / "invented-recovery.tar.gz"
    package.write_bytes(raw_backup)
    fake = tmp_path / "service-return"
    body = """import sys,json,pathlib,hashlib,base64,secrets,hmac,urllib.request,shutil
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
root=pathlib.Path(ROOT);args=sys.argv[1:];phase=root/'removal-phase'
if '--self-test' in args:
 print('RP_SERVICE_RETURN_SELF_TEST_OK version=VERSION device_access=no catalog_paths=99');raise SystemExit
act=args[args.index('--action')+1]
if act=='plan':
 print(json.dumps(dict(type='service_return_plan',version='VERSION',phase=phase.read_text() if phase.exists() else 'not_prepared')));print('Synthetic trailing tool text');raise SystemExit
if act=='backup':
 def arg(k):return args[args.index(k)+1]
 raw=pathlib.Path(ARCHIVE).read_bytes();der=base64.b64decode(arg('--backup-key'))
 assert hashlib.sha256(der).hexdigest()==arg('--backup-pin')
 key=secrets.token_bytes(32);public=serialization.load_der_public_key(der)
 wrapped=base64.b64encode(public.encrypt(key,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))).decode()
 encrypted=b''.join(AESGCM(key).encrypt(i.to_bytes(12,'big'),raw[at:at+32768],None) for i,at in enumerate(range(0,len(raw),32768)))
 auth=hmac.new(bytes.fromhex(arg('--backup-token')),f'rp-backup-v1\\n{wrapped}\\n{len(raw)}'.encode(),hashlib.sha256).hexdigest()
 request=urllib.request.Request(arg('--backup-url'),data=encrypted,headers={'X-RP-Bytes':str(len(raw)),'X-RP-Key':wrapped,'X-RP-Auth':auth},method='POST')
 result=json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=5))
 assert result['verified'] and result['sha256']==hashlib.sha256(raw).hexdigest()
 print('RP_PRIVATE_BACKUP_VERIFIED sha256='+result['sha256']+' machine_files_modified=no')
if act=='prepare':
 (root/'customer/demo.sh').write_text('#!/bin/sh\\nstock\\n');phase.write_text('prepared')
if act=='finish':
 assert (root/'proc/sys/kernel/random/boot_id').read_text().strip()!=str(__import__('uuid').UUID(int=1))
 shutil.rmtree(root/'customer/rotarypumpers-beta');phase.write_text('not_prepared')
if act=='verify':
 assert not (root/'customer/rotarypumpers-beta').exists()
 assert (root/'customer/demo.sh').read_text()=='#!/bin/sh\\nstock\\n'
 if '--remove-tool' in args:pathlib.Path(__file__).unlink()
print(json.dumps(dict(type='service_return_result',version='VERSION',action=act,status='verified',factory_reset_performed=False,restart_required=act in ('prepare','finish'))))
print('Synthetic trailing tool text')
"""
    body = (
        body.replace("ROOT", repr(str(root)))
        .replace("ARCHIVE", repr(str(package)))
        .replace("VERSION", removal.VERSION)
    )
    script(fake, f"#!{sys.executable}\n" + body)
    sha = hashlib.sha256(fake.read_bytes()).hexdigest()
    monkeypatch.setattr(removal, "SHA", sha)
    monkeypatch.setattr(removal, "SIZE", fake.stat().st_size)
    monkeypatch.setattr(removal, "APPROVED", {sha})
    rig.tasks.shelf.service_return = fake
    network(rig.tasks, 8097)
    rig.tasks.backup_port = 0
    rig.tasks.backup_public_port = lambda: 0
    boot = [1]

    def restart():
        boot[0] += 1
        (root / "proc/sys/kernel/random/boot_id").write_text(str(uuid.UUID(int=boot[0])) + "\n")

    messages = []
    flow = removal.Workflow(
        rig.tasks.removal_store, rig.tasks.removal_factory, messages.append, restart, attempts=3
    )
    flow.run(HOST, False)
    assert boot[0] == 3 and rig.tasks.removal_store.load() is None
    backups = list(rig.tasks.removal_store.backups.glob("*.tar.gz"))
    assert len(backups) == 1 and backups[0].read_bytes() == raw_backup
    assert not (root / "customer/rotarypumpers-beta").exists()
    assert (root / "customer/rotarypumpers-beta-recovery").exists()
    assert not (root / "rp-service-return-armv7").exists()
    assert all("reboot" not in c and "/dev/tty" not in c for c in rig.stock.commands)
    print(
        "SIMULATOR PASS: service-return transport, encrypted backup, persisted receipt, two boots and stock verification completed"
    )


def test_local_forgetting_failure_keeps_verified_removal_resumable():
    w = World()
    w.boot = 3
    w.saved("verifying")

    def fail(_):
        raise OSError("Synthetic local save failure")

    with pytest.raises(OSError):
        removal.Workflow(w.store, w.open, w.messages.append, w.delay, complete=fail).run("localhost")
    assert w.store.state and w.store.state["phase"] == "verifying"
    w.run()
    assert w.store.state is None
