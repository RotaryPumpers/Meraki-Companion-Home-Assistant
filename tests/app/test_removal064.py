"""Removal regressions and phone receiver parity; all data and machines are invented."""

import base64
import gzip
import hashlib
import hmac
import io
import json
import secrets
import tarfile
import threading
import uuid
from email.message import Message
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from meraki_bridge import removal
from meraki_bridge.diagnostics import redact
from meraki_bridge.recovery import LIMIT, Receiver, listener, verify_archive
from meraki_bridge.shell import Stop
from meraki_bridge.software import Shelf
from meraki_bridge.store import Recorder
from meraki_bridge.tasks import Tasks
from test_build145 import World, recovery_archive


def machine(output, details="Backup receiver was not reached; received 0 bytes (total unknown)."):
    m = removal.Machine.__new__(removal.Machine)
    m.stage = lambda: None
    m.clean = False
    m.base = "http://localhost/fiction"
    m.backup_url = "http://localhost:12345/backup"
    receipt = {"file": "synthetic.tar.gz", "sha256": "synthetic"}
    m.receiver = SimpleNamespace(
        token=secrets.token_hex(32),
        pin=secrets.token_hex(32),
        public=base64.b64encode(secrets.token_bytes(80)).decode(),
        failure_details=lambda: details,
        verified=lambda _: receipt,
    )
    m.shell = SimpleNamespace(run=lambda _: output, last_output=output)
    return m


@pytest.mark.parametrize("action", ["clear-abandoned", "plan", "prepare", "finish", "verify"])
def test_all_service_return_actions_allow_text_after_json(action):
    row = dict(action=action, status="verified")
    out = "tool preface\n" + json.dumps(row) + "\nFinished cleanup\n"
    assert machine(out).action(action) == row


def test_backup_reads_last_object_and_only_requires_phone_status_and_action():
    out = "tool progress\n" + json.dumps(dict(status="verified", action="backup")) + "\nExtra trailing text\n"
    assert machine(out).backup()["file"] == "synthetic.tar.gz"
    print("SIMULATOR PASS: backup JSON followed by trailing tool text accepted")


@pytest.mark.parametrize(
    "row", [dict(status="failed", action="backup"), dict(status="verified", action="prepare")]
)
def test_backup_never_accepts_wrong_status_or_action(row):
    with pytest.raises(Stop, match="receiver was not reached"):
        machine(json.dumps(row) + "\ntrailer").backup()


def test_tool_stop_reason_is_shown_and_logged_without_credentials(caplog):
    m = machine("")
    out = (
        "RP_SERVICE_RETURN_STOP backup source changed; token="
        + m.receiver.token
        + " pin="
        + m.receiver.pin
        + " key="
        + m.receiver.public
        + "\n"
    )
    m.shell.run = lambda _: out
    with pytest.raises(Stop, match="Machine backup stopped: backup source changed") as raised:
        m.backup()
    for text in (str(raised.value), caplog.text):
        for value in (m.receiver.token, m.receiver.pin, m.receiver.public):
            assert value not in text
    assert "backup source changed" in caplog.text


@pytest.mark.parametrize(
    "reason",
    [
        "transfer ended early",
        "transfer timed out",
        "authentication or decryption failed",
        "could not be verified",
    ],
)
def test_backup_surfaces_each_receiver_message(reason):
    message = "Backup " + reason + "; received 17 of 80 bytes."
    with pytest.raises(Stop, match=message.replace(".", "\\.")):
        machine("not JSON", message).backup()


def request_for(receiver, raw=None):
    raw = recovery_archive() if raw is None else raw
    key = secrets.token_bytes(32)
    public = serialization.load_der_public_key(base64.b64decode(receiver.public))
    wrapped = base64.b64encode(
        public.encrypt(
            key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
        )
    ).decode()
    encrypted = b"".join(
        AESGCM(key).encrypt(b"\0" * 4 + i.to_bytes(8, "big"), raw[at : at + 32768], None)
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
    timeouts = []
    request = SimpleNamespace(
        headers=headers,
        rfile=io.BytesIO(encrypted),
        wfile=io.BytesIO(),
        connection=SimpleNamespace(settimeout=timeouts.append),
        send_response=results.append,
        send_header=lambda *a: None,
        end_headers=lambda: None,
        send_error=lambda code, *a: results.append(code),
    )
    return request, encrypted, results, timeouts


@pytest.mark.parametrize("failure", ["early", "timeout", "crypto", "archive"])
def test_receiver_reports_actual_count_and_classification(tmp_path, failure, caplog):
    receiver = Receiver(tmp_path)
    request, encrypted, results, _ = request_for(receiver, raw=b"not gzip" if failure == "archive" else None)
    if failure == "early":
        request.rfile = io.BytesIO(encrypted[:17])
        count = 17
        reason = "transfer ended early"
    elif failure == "timeout":

        class Timed:
            def __init__(self):
                self.reads = 0

            def read(self, n):
                self.reads += 1
                if self.reads == 1:
                    return encrypted[:5]
                raise TimeoutError

        request.rfile = Timed()
        count = 5
        reason = "transfer timed out"
    elif failure == "crypto":
        request.rfile = io.BytesIO(encrypted[:-1] + bytes([encrypted[-1] ^ 1]))
        count = len(encrypted)
        reason = "authentication or decryption failed"
    else:
        count = len(encrypted)
        reason = "could not be verified"
    receiver.receive(request)
    assert results == [400]
    assert receiver.failure_details() == f"Backup {reason}; received {count} of {len(encrypted)} bytes."
    assert not receiver.path.exists() and not list(tmp_path.glob("*.partial"))
    for value in (receiver.token, receiver.pin, receiver.public):
        assert value not in caplog.text


@pytest.mark.parametrize(
    "field,value",
    [
        ("Transfer-Encoding", ""),
        ("Content-Length", "00"),
        ("X-RP-Bytes", "0"),
        ("X-RP-Bytes", str(LIMIT + 1)),
        ("X-RP-Key", "x" * 1025),
        ("X-RP-Auth", "wrong"),
    ],
)
def test_receiver_matches_header_rejection(tmp_path, field, value):
    receiver = Receiver(tmp_path)
    request, _, results, _ = request_for(receiver)
    if field in request.headers:
        request.headers.replace_header(field, value)
    else:
        request.headers[field] = value
    receiver.receive(request)
    assert results == [400] and not receiver.path.exists()


def test_receiver_rejects_duplicate_headers_case_insensitively(tmp_path):
    receiver = Receiver(tmp_path)
    req, _, results, _ = request_for(receiver)
    req.headers["x-rp-bytes"] = req.headers["X-RP-Bytes"]
    receiver.receive(req)
    assert results == [400]


def test_receiver_accepts_short_reads_multiple_chunks_and_phone_timeout(tmp_path):
    receiver = Receiver(tmp_path)
    data = secrets.token_bytes(70000)
    raw = archive_bytes([("customer/big", "file", data, None)])
    req, encrypted, results, timeouts = request_for(receiver, raw)

    class Short(io.BytesIO):
        def read(self, n=-1):
            return super().read(min(n, 113))

    req.rfile = Short(encrypted)
    receiver.receive(req)
    assert results == [200] and receiver.path.read_bytes() == raw
    assert receiver.received == len(encrypted) and timeouts == [1200, 5]


def archive_bytes(entries, manifest_change=None, manifest_name="recovery-manifest.json"):
    rows = []
    for name, kind, data, target in entries:
        row = dict(Path=name.rstrip("/"), Kind=kind)
        if kind == "file":
            row.update(Size=len(data), SHA=hashlib.sha256(data).hexdigest())
        if kind == "link":
            row["Target"] = target
        rows.append(row)
    manifest = dict(schema=1, files=rows)
    if manifest_change:
        manifest_change(manifest)
    wire = bytearray()
    for name, kind, data, target in [(manifest_name, "file", json.dumps(manifest).encode(), None), *entries]:
        info = tarfile.TarInfo(name)
        info.size = len(data) if kind == "file" else 0
        info.type = {"file": tarfile.REGTYPE, "dir": tarfile.DIRTYPE, "link": tarfile.SYMTYPE}[kind]
        if kind == "link":
            info.linkname = target
        wire.extend(info.tobuf(format=tarfile.USTAR_FORMAT))
        wire.extend(data if kind == "file" else b"")
        wire.extend(b"\0" * ((512 - info.size % 512) % 512))
    wire.extend(b"\0" * 1024)
    return gzip.compress(wire)


def test_tar_names_directories_and_links_follow_phone(tmp_path):
    raw = archive_bytes(
        [
            ("customer/", "dir", b"", None),
            ("customer/file", "file", b"invented", None),
            ("customer/link/", "link", b"", "file"),
        ],
        manifest_name="recovery-manifest.json/",
    )
    p = tmp_path / "good.gz"
    p.write_bytes(raw)
    verify_archive(p)


@pytest.mark.parametrize(
    "change", ["sha", "size", "target", "duplicate", "missing", "path", "manifest", "header", "gzip"]
)
def test_tar_manifest_rejects_same_phone_failures(tmp_path, change):
    entries = [("customer/file", "file", b"invented", None), ("customer/link", "link", b"", "file")]

    def alter(m):
        if change == "sha":
            m["files"][0]["SHA"] = "wrong"
        elif change == "size":
            m["files"][0]["Size"] += 1
        elif change == "target":
            m["files"][1]["Target"] = "wrong"
        elif change == "duplicate":
            m["files"].append(dict(m["files"][0]))
        elif change == "missing":
            m["files"].append(dict(Path="missing", Kind="dir"))
        elif change == "path":
            m["files"][0]["Path"] += "/"  # Phone trims tar names, never manifest names.
        elif change == "manifest":
            m["schema"] = 2

    raw = archive_bytes(entries, alter)
    if change == "header":
        wire = bytearray(gzip.decompress(raw))
        wire[20] ^= 1
        raw = gzip.compress(wire)
    if change == "gzip":
        raw = raw[:-1] + bytes([raw[-1] ^ 1])
    p = tmp_path / "bad.gz"
    p.write_bytes(raw)
    with pytest.raises(Stop):
        verify_archive(p)


@pytest.mark.parametrize("kind", ["install", "update", "remove"])
def test_every_task_failure_logs_redacted_tool_output(tmp_path, caplog, kind):
    recorder = Recorder("localhost", 0, {}, tmp_path / "shots")
    tasks = Tasks(recorder, Shelf(tmp_path / "software"))
    token, pin = secrets.token_hex(32), secrets.token_hex(32)
    key = base64.b64encode(secrets.token_bytes(200)).decode()
    ip = ".".join(str(x) for x in (203, 0, 113, 17))
    mac = ":".join(f"{n:02x}" for n in range(6))

    def action():
        tasks.capture_output(
            "RP_TOOL_STOP useful failure token="
            + token
            + " pin="
            + pin
            + " key="
            + key
            + " host="
            + ip
            + " mac="
            + mac
        )
        raise Stop("Useful task failure")

    tasks.begin(kind, action, recording=True)
    tasks.worker.join(3)
    assert not tasks.job["running"] and not tasks.job["ok"]
    assert "useful failure" in caplog.text
    for value in (token, pin, key, ip, mac):
        assert value not in caplog.text
    recorder.close()


def test_redaction_omits_telemetry_keys_and_machine_identity():
    secret = secrets.token_hex(32)
    raw = (
        "--backup-token "
        + secret
        + " --backup-pin "
        + secret
        + " --backup-key "
        + secret
        + "\n"
        + json.dumps(dict(type="sample", registers=list(range(112)), secret=secret))
        + "\n"
        + str(uuid.uuid4())
    )
    clean = redact(raw)
    assert secret not in clean and "registers" not in clean and "[telemetry omitted]" in clean


def test_orphan_backup_and_partial_do_not_create_a_removal_receipt(tmp_path):
    store = removal.Store(tmp_path)
    store.backups.mkdir()
    (store.backups / "removal-orphan.tar.gz").write_bytes(recovery_archive())
    (store.backups / "removal-orphan.tar.partial").write_bytes(b"incomplete previous transfer")
    assert store.load() is None
    receiver = Receiver(store.backups)
    req, _, results, _ = request_for(receiver)
    receiver.receive(req)
    assert results == [200] and (store.backups / "removal-orphan.tar.gz").exists()
    assert len(list(store.backups.glob("*.tar.gz"))) == 2
    assert store.load() is None


def test_existing_verified_progress_resumes_without_new_backup():
    world = World()
    world.boot = 3
    world.saved("verifying")
    world.run()
    assert world.calls == ["verify"]


def test_invalid_progress_stops_without_discarding_backups(tmp_path):
    store = removal.Store(tmp_path)
    store.file.write_text("{invalid")
    with pytest.raises(Stop, match="Keep your backups"):
        store.load()
    assert store.file.exists()


def test_verified_waits_for_async_phone_receipt(tmp_path):
    receiver = Receiver(tmp_path)
    raw = recovery_archive()
    req, _, results, _ = request_for(receiver, raw)
    thread = threading.Thread(target=receiver.receive, args=(req,))
    thread.start()
    # The marker's hash is known only to the synthetic sender, as on the phone.
    marker = (
        "RP_PRIVATE_BACKUP_VERIFIED sha256=" + hashlib.sha256(raw).hexdigest() + " machine_files_modified=no"
    )
    assert receiver.verified(marker)["file"] == receiver.path.name
    thread.join()
    assert results == [200]


@pytest.mark.parametrize("fault", ["duplicate", "too-many", "long-line", "folded", "version"])
def test_local_backup_http_reader_matches_phone_bounds(tmp_path, fault):
    import socket
    from urllib.parse import urlsplit

    receiver = Receiver(tmp_path)
    with listener(receiver, "127.0.0.1", 0, "127.0.0.1", bind="127.0.0.1") as base:
        url = urlsplit(base)
        version = "HTTP/1.0" if fault == "version" else "HTTP/1.1"
        header = f"POST {url.path} {version}\r\n"
        if fault == "duplicate":
            header += "X-RP-Bytes: 1\r\nx-rp-bytes: 1\r\n"
        elif fault == "too-many":
            header += "".join(f"X-{i}: a\r\n" for i in range(41))
        elif fault == "long-line":
            header += "X-Pad: " + "a" * 8192 + "\r\n"
        elif fault == "folded":
            header += "X-RP-Bytes: 1\r\n continuation\r\n"
        header += "\r\n"
        with socket.create_connection(("127.0.0.1", url.port), timeout=3) as link:
            link.sendall(header.encode())
            response = link.recv(1024)
        assert b"400" in response
    assert receiver.failure_details() == "Backup could not be verified; received 0 of unknown bytes."


def test_unauthenticated_request_does_not_prevent_later_valid_backup(tmp_path):
    receiver = Receiver(tmp_path)
    req, _, result, _ = request_for(receiver)
    req.headers.replace_header("X-RP-Auth", "invalid")
    receiver.receive(req)
    assert result == [400] and not receiver.done.is_set()
    good, _, result, _ = request_for(receiver)
    receiver.receive(good)
    assert result == [200] and receiver.success


def test_authenticated_failed_transfer_requires_a_new_receiver(tmp_path):
    receiver = Receiver(tmp_path)
    req, data, result, _ = request_for(receiver)
    req.rfile = io.BytesIO(data[:5])
    receiver.receive(req)
    assert result == [400] and receiver.done.is_set()
    good, _, result, _ = request_for(receiver)
    receiver.receive(good)
    assert result == [400] and not receiver.path.exists()


def test_leftover_bad_progress_keeps_dashboard_usable_and_reports_stop(tmp_path, caplog):
    recorder = Recorder("localhost", 0, {}, tmp_path / "shots")
    tasks = Tasks(recorder, Shelf(tmp_path / "software"))
    tasks.removal_store.file.write_text("{invalid")
    state = tasks.state()
    assert state["removal_pending"] and state["removal_clean"] is False
    with pytest.raises(ValueError, match="Keep your backups"):
        tasks.remove({"confirm": "remove"})
    assert tasks.removal_store.file.exists() and tasks.job is None
    assert "Remove progress failed" in caplog.text
    recorder.close()
