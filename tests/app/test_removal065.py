"""Dedicated receiver regressions. All peers, credentials and readings are invented."""

import http.client
import socket
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from meraki_bridge import recovery, setup, tasks
from meraki_bridge.recovery import Receiver
from meraki_bridge.shell import Stop
from test_removal064 import machine, request_for


def request(url, method, path=None, body=None, headers=None):
    u = urlsplit(url)
    connection = http.client.HTTPConnection(u.hostname, u.port, timeout=3)
    try:
        connection.request(method, path or u.path, body, headers or {})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def test_backup_listener_is_root_path_on_a_separate_port(tmp_path):
    receiver = Receiver(tmp_path)
    tool = tmp_path / "tool"
    tool.write_bytes(b"invented tool")
    with setup.files(None, None, "127.0.0.1", 0, peer="127.0.0.1", removal=tool) as base:
        with recovery.listener(receiver, "127.0.0.1", 0, "127.0.0.1") as backup:
            assert urlsplit(backup).path == "/backup"
            assert urlsplit(backup).port != urlsplit(base).port
            assert request(base + "/service-return", "GET") == (200, b"invented tool")
            assert request(base + "/backup", "POST")[0] == 404
            assert request(backup, "GET")[0] == 400
            assert request(backup, "POST", urlsplit(base).path + "/backup")[0] == 400
            assert request(backup, "GET", "/service-return")[0] == 400


def test_selected_peer_only_and_no_receiver_access_for_another_peer(tmp_path):
    receiver = Receiver(tmp_path)
    before = receiver.failure_details()
    with recovery.listener(receiver, "127.0.0.1", 0, "127.0.0.2") as backup:
        with pytest.raises((http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError)):
            request(backup, "POST", body=b"irrelevant")
    assert receiver.failure_details() == before
    assert not receiver.success and not list(tmp_path.iterdir())


def test_listener_requires_a_selected_peer(tmp_path):
    with pytest.raises(Stop, match="selected machine"):
        with recovery.listener(Receiver(tmp_path), "127.0.0.1", 0, None):
            pytest.fail("must refuse a listener without a selected peer")


def test_correct_root_backup_transfers_and_verifies(tmp_path):
    receiver = Receiver(tmp_path)
    req, encrypted, _, _ = request_for(receiver)
    with recovery.listener(receiver, "127.0.0.1", 0, "127.0.0.1") as backup:
        assert request(backup, "POST", body=encrypted, headers=dict(req.headers.items()))[0] == 200
    assert receiver.success
    assert receiver.path.is_file()


def test_backup_command_uses_its_own_exact_url():
    m = machine('{"status":"verified","action":"backup"}')
    output = m.shell.run("")
    calls = []
    m.backup_url = "http://10.0.2.2:12345/backup"
    m.base = "http://10.0.2.2:34567/session"
    m.shell.run = lambda command: calls.append(command) or output
    m.backup()
    assert " --backup-url " + m.backup_url + " --backup-pin " in calls[0]
    assert m.base not in calls[0]


def test_backup_port_uses_its_own_supervisor_mapping(monkeypatch):
    monkeypatch.setattr(tasks, "supervisor", lambda _: {"network": {"8096/tcp": 18096, "8097/tcp": 18097}})
    assert tasks.home_backup_port() == 18096
    monkeypatch.setattr(tasks, "supervisor", lambda _: {"network": {"8097/tcp": 18097}})
    assert tasks.home_backup_port() is None


def test_dedicated_listener_closes_after_context(tmp_path):
    with recovery.listener(Receiver(tmp_path), "127.0.0.1", 0, "127.0.0.1") as backup:
        port = urlsplit(backup).port
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=0.2)


def test_listener_lifetime_covers_removal_and_failed_stage(monkeypatch, tmp_path):
    from meraki_bridge.removal import Machine

    closed = []
    shell = SimpleNamespace(run=lambda *a, **k: "0", close=lambda: closed.append("shell"))
    made = SimpleNamespace(same_network=lambda _: None, open_shell=lambda _: shell)
    with Machine(made, "127.0.0.1", False) as m:
        m.listeners.callback(lambda: closed.append("listener"))
    assert closed == ["shell", "listener"]


def test_listeners_close_even_if_shell_cleanup_fails():
    from meraki_bridge.removal import Machine

    closed = []

    def broken():
        raise OSError("synthetic cleanup failure")

    shell = SimpleNamespace(run=lambda *a, **k: "0", close=broken)
    made = SimpleNamespace(same_network=lambda _: None, open_shell=lambda _: shell)
    with pytest.raises(OSError, match="synthetic cleanup"):
        with Machine(made, "127.0.0.1", False) as m:
            m.listeners.callback(lambda: closed.append("listener"))
    assert closed == ["listener"]
