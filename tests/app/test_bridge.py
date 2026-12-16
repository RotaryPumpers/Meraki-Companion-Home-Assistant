import hashlib
import json
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from machine import Machine, metadata
from meraki_bridge.protocol import DISPLAY_BUILDS, pairing
from meraki_bridge.render import render_png
from meraki_bridge.store import Recorder
from meraki_bridge.web import web_server

FIXTURE = Path(__file__).parent / "fixtures/synthetic-shot.jsonl"
ROWS = [json.loads(line) for line in FIXTURE.read_text().splitlines()]


@pytest.fixture
def tls(tmp_path):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-nodes",
            "-newkey",
            "rsa:2048",
            "-days",
            "1",
            "-subj",
            "/CN=synthetic",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    return context, hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()


def finished(recorder, seconds=5):
    until = time.monotonic() + seconds
    while recorder.payload()["recording"] and time.monotonic() < until:
        time.sleep(0.01)
    assert not recorder.payload()["recording"]
    return recorder.payload()


def once(port, auth, folder):
    """One connection, no retries. Returns the status it ended with."""
    recorder = Recorder("127.0.0.1", port, auth, folder / "shots")
    recorder.retries = 0
    assert recorder.start()
    return finished(recorder)["status"]


def peer(tls, handler):
    context, pin = tls
    listener = socket.create_server(("127.0.0.1", 0))
    errors = []

    def serve():
        try:
            with listener:
                raw, _ = listener.accept()
                with raw, context.wrap_socket(raw, server_side=True) as connection:
                    connection.settimeout(3)
                    handler(connection)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return listener.getsockname()[1], pin, errors, thread


def streaming(connection):
    stream = connection.makefile("rb")
    assert stream.readline() == b"RP/1 " + b"a" * 64 + b"\n"
    connection.sendall(json.dumps(metadata()).encode() + b"\n")
    for row in ROWS:
        try:
            connection.sendall(json.dumps(row).encode() + b"\n")
            answer = stream.readline()
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            break
        if not answer:
            break
        assert answer == f"ACK {row['seq']}\n".encode()


def test_settle_durable_save_and_restart(tls, tmp_path):
    port, pin, errors, thread = peer(tls, streaming)
    recorder = Recorder("127.0.0.1", port, {"token": "a" * 64, "certificate_sha256": pin}, tmp_path / "shots")
    assert recorder.start()
    data = finished(recorder)
    thread.join(3)
    assert not errors
    assert data["status"] == "Shot saved"
    summary = data["last_shot"]
    assert summary["stop_elapsed"] == 30
    assert summary["stop_weight"] == 36.1
    assert summary["settled_yield"] == 36.4
    assert summary["samples"][-1][0] >= 33.5
    key = data["last_saved"]
    lines = [json.loads(line) for line in (tmp_path / "shots" / key).read_text().splitlines()]
    assert lines[0] == metadata()
    assert lines[1:-1] == ROWS[: len(lines) - 2]
    assert (tmp_path / "shots" / key).stat().st_mode & 0o777 == 0o600
    assert not list((tmp_path / "shots").glob("*.partial"))
    assert recorder.image(key).startswith(b"\x89PNG")
    restored = Recorder("127.0.0.1", port, {}, tmp_path / "shots")
    assert restored.payload()["count"] == 1
    assert restored.payload()["settled_yield"] == 36.4


def test_pin_before_token(tls, tmp_path):
    received = []

    def handler(connection):
        received.append(connection.recv(100))

    port, _, errors, thread = peer(tls, handler)
    status = once(port, {"token": "a" * 64, "certificate_sha256": "0" * 64}, tmp_path)
    thread.join(3)
    assert received == [b""]
    assert not errors
    assert "certificate" in status


def test_sequence_rejected_without_ack(tls, tmp_path):
    replies = []

    def handler(connection):
        stream = connection.makefile("rb")
        stream.readline()
        connection.sendall(json.dumps(metadata()).encode() + b"\n")
        bad = dict(ROWS[0], seq=99)
        connection.sendall(json.dumps(bad).encode() + b"\n")
        replies.append(stream.readline())

    port, pin, errors, thread = peer(tls, handler)
    assert "out of order" in once(port, {"token": "a" * 64, "certificate_sha256": pin}, tmp_path)
    thread.join(3)
    assert replies == [b""] and not errors


def test_synthetic_fixture_is_anonymous():
    allowed = {11, 16, 22, 33, 39, 41, 42}
    for row in ROWS:
        assert all(value == 0 for i, value in enumerate(row["registers"]) if i not in allowed)
        assert row["preferences"] == [0] * 13


def test_pairing_owner_only(tmp_path):
    path = tmp_path / "pairing.json"
    path.write_text(
        json.dumps(
            dict(protocol="rp-secure-stream-v1", port=9443, token="a" * 64, certificate_sha256="b" * 64)
        )
    )
    path.chmod(0o644)
    with pytest.raises(ValueError):
        pairing(path)
    path.chmod(0o600)
    assert pairing(path)["port"] == 9443


def test_incomplete_and_invalid_local_data(tmp_path):
    folder = tmp_path / "shots"
    folder.mkdir(mode=0o700)
    (folder / "shot-interrupted.partial").write_text('{"type":"metadata"}\n')
    recorder = Recorder("127.0.0.1", 1, {}, folder)
    assert recorder.payload()["count"] == 0
    assert (folder / "incomplete/shot-interrupted.partial").exists()
    # A damaged care log stops the App instead of being replaced by an empty one.
    (folder / "maintenance-v1.json").write_text('{"version":1,"events":"broken"}')
    with pytest.raises((ValueError, KeyError)):
        Recorder("127.0.0.1", 1, {}, folder)
    assert "broken" in (folder / "maintenance-v1.json").read_text()


def test_old_bean_bag_is_kept(tmp_path):
    folder = tmp_path / "shots"
    folder.mkdir(mode=0o700)
    (folder / "bean.json").write_text('{"name":"Old bag","roasted":"2026-01-02"}')
    for _ in range(2):
        bags = Recorder("127.0.0.1", 1, {}, folder).catalog()["bags"]
        assert [(b["name"], b["roast_date"]) for b in bags] == [("Old bag", "2026-01-02")]


def call(server, path, body=None, headers=None):
    url = f"http://127.0.0.1:{server.server_port}/{path}"
    request = Request(url, data=body, headers=headers or {})
    try:
        with urlopen(request, timeout=3) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


@pytest.fixture
def recorder(tmp_path):
    return Recorder("127.0.0.1", 1, {}, tmp_path / "shots")


@pytest.fixture
def servers():
    instances = []

    def launch(recorder, **options):
        server = web_server("127.0.0.1", 0, recorder, **options)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        instances.append(server)
        return server

    yield launch
    for server in instances:
        server.stopping.set()
        server.shutdown()
        server.server_close()


def test_ingress_peer_and_api_auth(servers, recorder):
    ingress = servers(recorder, mode="ingress", api_token="test-token")
    assert call(ingress, "")[0] == 403
    assert call(ingress, "", headers={"X-Forwarded-For": "172.30.32.2"})[0] == 403
    trusted = servers(recorder, mode="ingress", api_token="test-token", ingress_peer="127.0.0.1")
    assert call(trusted, "")[0] == 200
    assert call(trusted, "connection")[0] == 200
    api = servers(recorder, mode="api", api_token="test-token")
    assert call(api, "state")[0] == 403
    assert call(api, "state", headers={"Authorization": "Bearer test-token"})[0] == 200
    for path in ("care", "recipes", "shots", "export/backup"):
        assert call(api, path, headers={"Authorization": "Bearer test-token"})[0] == 404
    for action in ("care", "stay", "import", "photo"):
        assert call(api, action, b"{}", {"Authorization": "Bearer test-token"})[0] == 404


def test_standalone_csrf_and_recipes(servers, recorder):
    server = servers(recorder, key="fixture")
    origin = f"http://127.0.0.1:{server.server_port}"
    recipe = dict(
        id="01000000-0000-4000-8000-000000000001",
        name="Synthetic",
        dose_g=18,
        yield_g=36,
        brew_c=92,
        grind=12,
        private_note="discard",
    )
    body = json.dumps({"recipe": recipe}).encode()
    assert call(server, "fixture/recipe-save", body)[0] == 403
    headers = {"Origin": origin, "X-Meraki-Action": "recipe-save"}
    assert call(server, "fixture/recipe-save", body, headers)[0] == 202
    assert "private_note" not in recorder.catalog()["recipes"][0]
    headers["Origin"] = "http://untrusted.invalid"
    assert call(server, "fixture/recipe-save", body, headers)[0] == 403


def test_sse_and_portable_png(servers, recorder):
    api = servers(recorder, mode="api", api_token="test-token")
    request = Request(
        f"http://127.0.0.1:{api.server_port}/events", headers={"Authorization": "Bearer test-token"}
    )
    with urlopen(request, timeout=3) as response:
        assert response.headers["Content-Type"] == "text/event-stream"
        assert json.loads(response.readline().decode().removeprefix("data: "))["count"] == 0
    image = render_png(
        dict(samples=[[0, 0, 99, 70], [1, 2, 99, 71], [2, 4, 99, 72]], stop_elapsed=2, settled_yield=4)
    )
    assert image.startswith(b"\x89PNG")


def test_interrupted_brew_is_not_saved(tls, tmp_path):
    def handler(connection):
        stream = connection.makefile("rb")
        stream.readline()
        connection.sendall(json.dumps(metadata()).encode() + b"\n")
        for row in ROWS[:15]:
            connection.sendall(json.dumps(row).encode() + b"\n")
            assert stream.readline() == f"ACK {row['seq']}\n".encode()

    port, pin, errors, thread = peer(tls, handler)
    recorder = Recorder("127.0.0.1", port, {"token": "a" * 64, "certificate_sha256": pin}, tmp_path / "shots")
    recorder.start()
    until = time.monotonic() + 4
    while recorder.payload()["recording"] and time.monotonic() < until:
        time.sleep(0.01)
    thread.join(2)
    assert not errors
    assert recorder.payload()["count"] == 0
    assert list((tmp_path / "shots").glob("*.partial"))


def test_recording_cancellation(tls, tmp_path):
    ready = threading.Event()

    def handler(connection):
        stream = connection.makefile("rb")
        stream.readline()
        connection.sendall(json.dumps(metadata()).encode() + b"\n")
        connection.sendall(json.dumps(ROWS[0]).encode() + b"\n")
        stream.readline()
        ready.set()
        assert stream.readline() == b""

    port, pin, errors, thread = peer(tls, handler)
    recorder = Recorder("127.0.0.1", port, {"token": "a" * 64, "certificate_sha256": pin}, tmp_path / "shots")
    assert recorder.start()
    assert ready.wait(3)
    assert not recorder.start()
    recorder.close()
    thread.join(3)
    assert not errors
    assert not recorder.payload()["recording"]
    assert recorder.payload()["status"] == "Disconnected"
    assert recorder.payload()["count"] == 0


def test_corrupt_summary_is_ignored(tmp_path):
    folder = tmp_path / "shots"
    folder.mkdir(mode=0o700)
    (folder / "shot-corrupt.jsonl").write_text(
        json.dumps(dict(type="summary", samples=[[0, float("nan"), 99, 70]], saved_at="bad", target=92))
        + "\n"
    )
    recorder = Recorder("127.0.0.1", 1, {}, folder)
    assert recorder.payload()["count"] == 0


def test_display_1_1_1_70_accepted(tls, tmp_path):
    sha = "434068e7deb042ec6d6b98d004ce83f8dc2a1a178c4df927335c662369346281"
    machine = Machine(tls, ROWS, meta=metadata(sha, "1.1.1-70"))
    assert once(machine.port, machine.auth(), tmp_path) == "Shot saved"
    machine.close()


def test_display_build_mismatch_rejected(tls, tmp_path):
    machine = Machine(tls, ROWS, meta=metadata(next(iter(DISPLAY_BUILDS)), "1.1.1-70"))
    assert "Unsupported" in once(machine.port, machine.auth(), tmp_path)
    machine.close()


def test_busy_machine_names_the_phone(tls, tmp_path):
    def handler(connection):
        connection.makefile("rb").readline()

    port, pin, errors, thread = peer(tls, handler)
    assert "phone app" in once(port, {"token": "a" * 64, "certificate_sha256": pin}, tmp_path)
    thread.join(3)


def test_refused_connection_does_not_blame_phone(tmp_path):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    auth = {"token": "a" * 64, "certificate_sha256": "b" * 64}
    assert once(port, auth, tmp_path) == "Connection busy or unavailable"


CODE = dict(
    protocol="rp-secure-stream-v1",
    port=9443,
    token="a" * 64,
    certificate_sha256="b" * 64,
    host="192.168.1.50",
)


def test_pair_from_dashboard(servers, tmp_path):
    path = tmp_path / "pairing.json"
    recorder = Recorder(None, 9443, {}, tmp_path / "shots", path)
    assert recorder.payload()["paired"] is False
    assert recorder.payload()["status"] == "Not paired yet"
    assert not recorder.start()
    server = servers(recorder, mode="ingress", api_token="test-token", ingress_peer="127.0.0.1")
    assert json.loads(call(server, "connection")[1])["can_pair"] is True
    assert call(server, "jsQR.js")[0] == 200
    for bad in (
        dict(CODE, host="8.8.8.8"),
        dict(CODE, token="short"),
        dict(CODE, token=5),
        dict(CODE, port=1),
        {key: value for key, value in CODE.items() if key != "host"},
    ):
        assert call(server, "pair", json.dumps(bad).encode())[0] == 400
        assert not path.exists()
    assert call(server, "pair", json.dumps(dict(CODE, extra="discard")).encode())[0] == 202
    assert recorder.host == "192.168.1.50"
    assert recorder.payload()["paired"] is True
    assert recorder.payload()["status"] == "Ready to record"
    assert path.stat().st_mode & 0o777 == 0o600
    assert pairing(path) == CODE
    assert "a" * 64 not in json.dumps(recorder.payload())


def test_pairing_is_dashboard_only(servers, tmp_path):
    recorder = Recorder(None, 9443, {}, tmp_path / "shots", tmp_path / "pairing.json")
    api = servers(recorder, mode="api", api_token="test-token")
    auth = {"Authorization": "Bearer test-token"}
    assert call(api, "pair", json.dumps(CODE).encode(), auth)[0] == 404
    local = servers(recorder, key="fixture")
    headers = {"Origin": f"http://127.0.0.1:{local.server_port}", "X-Meraki-Action": "pair"}
    assert call(local, "fixture/pair", json.dumps(CODE).encode(), headers)[0] == 404
    fixed = Recorder("127.0.0.1", 9443, {"token": "x"}, tmp_path / "other")
    ingress = servers(fixed, mode="ingress", api_token="test-token", ingress_peer="127.0.0.1")
    assert call(ingress, "pair", json.dumps(CODE).encode())[0] == 400
