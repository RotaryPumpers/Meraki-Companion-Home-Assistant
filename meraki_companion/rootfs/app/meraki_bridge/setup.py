"""First setup of Companion on a stock machine. Follows the phone app step by step.

Every command is a fixed text. Each answer must match before the next step, a stop before the
services start puts stock startup back, and nothing is retried after the install has begun."""

import base64
import hashlib
import json
import re
import secrets
import socket
import threading
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .protocol import check_pairing
from .shell import Stop

DISPLAY = "434068e7deb042ec6d6b98d004ce83f8dc2a1a178c4df927335c662369346281"
STOCK = "a73659ce00c36521248fcd73514b3b79e8ba0ec388a04a00f552159ef19e9226"
SELF_TEST = "RP_BETA_INSTALL_SELF_TEST_OK version=0.2.4 device_access=no cold_switch=yes"
CAPTURE = ("rp-capture-armv7", 70532, "78cff842c85a653fd174918bc43544a385792205f59373eb61760d7b6dd1b2fa")
EXPORT = "/customer/rotarypumpers-beta-recovery/pairing/phone-pairing.json"
STARTUP = "/customer/demo.sh"
NOTHING = "Nothing was installed"
KEEP = "Use Pair with this machine to check it. Do not set it up again"


class Installed(Stop):
    """Companion is on the machine and paired. Only the final check is missing."""


def read_pairing(shell):
    """Reads the pairing the machine keeps for phones. Never its private key."""
    missing = Stop("Companion was not found on this machine. Set up your Meraki first")
    raw = shell.run(f"cat {EXPORT}")
    if not raw or len(raw) > 2048:
        raise missing
    try:
        data = json.loads(raw)
        if "private_key_pem" in data or "certificate_pem" in data:
            raise ValueError
        auth = check_pairing(data)
    except (ValueError, KeyError, TypeError):
        raise missing from None
    return {key: auth[key] for key in ("protocol", "port", "certificate_sha256", "token")}


def file_hash(shell, path):
    line = shell.run(f"sha256sum {path}")
    if not re.fullmatch(r"[0-9a-f]{64}  " + re.escape(path), line):
        raise Stop(f"The machine's files could not be read. {NOTHING}")
    return line[:64]


def check(shell):
    """Only a stock machine with the tested display is accepted. Reads, changes nothing."""
    identity = shell.run("id -u\nuname -m\npidof demo_v9").split()
    if len(identity) != 3 or identity[:2] != ["0", "armv7l"] or not re.fullmatch(r"\d{1,8}", identity[2]):
        raise Stop(f"This does not look like a supported Meraki. {NOTHING}")
    display = file_hash(shell, f"/proc/{identity[2]}/exe")
    if display != DISPLAY:
        raise Stop(f"Setup supports display version 1.1.1-70 only, and this one is different. {NOTHING}")
    if file_hash(shell, STARTUP) != STOCK:
        raise Stop(
            "This machine is already set up, or its startup was changed. Try Pair with this machine instead"
        )
    return identity[2]


def fetch(shell, path, url, size, sha, label):
    """Only downloads made before the install begins may be retried."""
    for attempt in range(4):
        answer = shell.run(
            f"wget -q -T 120 -O {path} {url}; rc=$?; "
            f"if [ -f {path} ]; then n=$(wc -c < {path}); else n=0; fi; "
            'printf \'RP_FETCH_RC=%s SIZE=%s\\n\' "$rc" "$n"'
        )
        match = re.search(r"RP_FETCH_RC=(\d+) SIZE=\s*(\d+)\s*$", answer)
        if not match:
            raise Stop(f"The {label} could not be checked. {NOTHING}")
        code, received = map(int, match.groups())
        if 0 < received < size and attempt < 3:
            continue
        if received == 0:
            raise Stop(f"The machine could not reach Home Assistant to fetch the {label}. {NOTHING}")
        if received != size or code:
            raise Stop(f"The {label} did not arrive complete. {NOTHING}")
        if file_hash(shell, path) != sha:
            raise Stop(f"The {label} did not match its checksum. {NOTHING}")
        return


def check_idle(shell, tool, payload, pid, capture=CAPTURE):
    name, size, sha = capture
    path = tool + "-idle"
    try:
        fetch(shell, path, f"{payload}/{name}", size, sha, "idle check")
        if shell.run(f"chmod 700 {path} && echo RP_CHMOD_OK") != "RP_CHMOD_OK":
            raise Stop(f"The idle check could not be prepared. {NOTHING}")
        output = shell.run(
            f"{path} {pid} 500 10 2>&1 & p=$!; "
            '(sleep 25; kill "$p" 2>/dev/null) & w=$!; wait "$p"; rc=$?; '
            'kill "$w" 2>/dev/null; wait "$w" 2>/dev/null; printf \'\\nRP_IDLE_RC=%s\\n\' "$rc"'
        )
    finally:
        tidy(shell, path)
    unsure = Stop(f"The machine's idle state could not be confirmed. {NOTHING}")
    count, known, busy = 0, False, False
    lines = [line.strip() for line in output.split("\n")]
    for line in lines:
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
            if row.get("type") == "metadata":
                known = row["display_sha256"] == DISPLAY and str(row["pid"]) == pid
            elif row.get("type") == "sample":
                r = row["registers"]
                if len(r) != 112 or row["seq"] != count:
                    raise ValueError
                busy = busy or bool(r[6] or r[16] or r[22] or r[24] or r[52] or r[33] & 0x5240)
                count += 1
        except (ValueError, KeyError, TypeError):
            raise unsure from None
    if busy or "idle trial stopped" in output:
        raise Stop(f"The machine is busy. Let it rest and try again. {NOTHING}")
    if not known or count != 10 or "RP_IDLE_RC=0" not in lines:
        raise unsure


def tidy(shell, path):
    try:
        shell.run(f"rm -f {path}")
    except (OSError, Stop):
        pass


def check_plan(text):
    try:
        plan = json.loads(text)
    except ValueError:
        plan = {}
    expected = {
        "release": "beta-0.3.0",
        "supported_profile": "us-110",
        "operator_confirmed_mcu_required": "5.1.4",
        "storage_headroom_ok": True,
        "memory_headroom_ok": True,
        "state": "not installed or recovery unavailable",
        "detail": "lstat /customer/rotarypumpers-beta-recovery: no such file or directory",
    }
    empty = ("preflight_error", "startup_error", "transaction_pending", "staging_pending")
    if any(plan.get(k) != v for k, v in expected.items()) or any(plan.get(k) for k in empty):
        raise Stop(f"The machine did not pass the installer's own checks. {NOTHING}")


def act(shell, tool, action, extra=""):
    """One installer action, which must report that it was verified."""
    try:
        answer = json.loads(shell.run(f"{tool} --{action}{extra}"))
    except ValueError:
        answer = {}
    untouched = ("machine_settings_modified", "running_services_changed", "reboot_performed")
    if (
        answer.get("action") != action
        or answer.get("result") != "verified"
        or any(answer.get(key) is not False for key in untouched)
    ):
        raise Stop("The machine did not confirm a step")


def install(shell, base, installer, services, capture=CAPTURE):
    """services: backup(bytes), verify(auth), save(auth) and progress(text)."""
    pid = check(shell)
    if shell.run("pidof rp-settings-service-059-armv7 rp-secure-link-armv7 || true"):
        raise Stop("Companion is already running on this machine. Try Pair with this machine instead")
    detach = shell.run(
        "if command -v setsid >/dev/null 2>&1; then echo setsid; "
        "elif command -v nohup >/dev/null 2>&1; then echo nohup; else echo unavailable; fi"
    )
    if detach not in ("setsid", "nohup"):
        raise Stop(f"This machine can't start Companion safely. {NOTHING}")
    services.progress("Saving a backup of the stock startup")
    try:
        boot = base64.b64decode("".join(shell.run(f"base64 {STARTUP}").split()), validate=True)
    except ValueError:
        boot = b""
    if not 0 < len(boot) <= 32768 or hashlib.sha256(boot).hexdigest() != STOCK:
        raise Stop(f"The backup could not be verified. {NOTHING}")
    services.backup(boot)
    tool = f"/tmp/rp-phone-{secrets.token_hex(12)}"
    staged = activated = starting = False
    try:
        services.progress("Checking that the machine is idle")
        check_idle(shell, tool, f"{base}/payload", pid, capture)
        services.progress("Checking the installer")
        fetch(shell, tool, f"{base}/installer", installer["size"], installer["sha"], "installer")
        if shell.run(f"chmod 700 {tool} && {tool} --self-test") != SELF_TEST:
            raise Stop(f"The installer did not pass its own test. {NOTHING}")
        check_plan(shell.run(f"{tool} --plan"))
        services.progress("Installing. Leave the machine switched on")
        # A failed stage can leave notes behind. The guarded abort accepts only unchanged stock startup.
        staged = True
        act(shell, tool, "stage", f" --source {base}/payload --machine-profile us-110 --mcu-version 5.1.4")
        auth = read_pairing(shell)
        act(shell, tool, "activate")
        activated = True
        services.progress("Starting Companion on the machine")
        starting = True
        shell.run(
            f"{detach} /bin/sh /customer/rotarypumpers-beta/current/service.sh </dev/null >/dev/null 2>&1 &"
        )
        services.progress("Checking the connection")
        services.verify(auth)
        services.save(auth)
        try:
            act(shell, tool, "confirm-live")
        except (Stop, OSError):
            raise Installed(
                "Companion is installed and paired, but the last check was not confirmed. "
                "Switch the machine off and on, then try Pair with this machine"
            ) from None
    except (Stop, OSError, ValueError) as error:
        if starting:
            if isinstance(error, Installed):
                raise
            raise Stop(f"Companion was installed, but it did not answer yet. {KEEP}") from None
        if staged:
            try:
                act(shell, tool, "abort-first-install" if activated else "abort-prepared")
            except (Stop, OSError, ValueError):
                raise Stop(
                    "Setup stopped, and putting stock startup back could not be confirmed. "
                    "Keep the backup and use the recovery kit on your Mac"
                ) from None
            raise Stop("Setup stopped. The machine is back to stock and nothing was kept") from None
        if isinstance(error, Stop):
            raise
        raise Stop(f"The connection to the machine was lost. {NOTHING}") from None
    finally:
        tidy(shell, tool)


@contextmanager
def files(package, installer, address, port, bind="0.0.0.0", public=None):
    """Lends the checked setup files to the machine, under an address nobody can guess."""
    key = secrets.token_hex(16)
    served = {f"/{key}/installer": installer.read_bytes()}
    with zipfile.ZipFile(package) as source:
        for name in source.namelist():
            if name != "release.sig":
                served[f"/{key}/payload/{name}"] = source.read(name)

    class Handler(BaseHTTPRequestHandler):
        timeout = 60

        def log_message(self, *_):
            pass

        def do_GET(self):
            data = served.get(self.path)
            self.send_response(404 if data is None else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data or b"")))
            self.end_headers()
            self.wfile.write(data or b"")
            # Waiting for the machine to hang up first keeps the last bytes from being lost.
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            while self.connection.recv(1024):
                pass
            self.close_connection = True

    try:
        server = ThreadingHTTPServer((bind, port), Handler)
    except OSError:
        raise Stop(f"The setup files could not be lent to the machine. {NOTHING}") from None
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
    try:
        yield f"http://{address}:{public or server.server_address[1]}/{key}"
    finally:
        server.shutdown()
        server.server_close()
