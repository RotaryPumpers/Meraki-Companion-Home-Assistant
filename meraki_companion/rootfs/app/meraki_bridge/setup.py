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
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .diagnostics import log_failure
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


class SetupFailure(Stop):
    """Fixed user message plus a bounded, non-secret check result."""

    def __init__(self, check, value, message):
        self.check, self.value = check, value
        super().__init__(f"{message}\nCheck: {check}\nRead: {value}")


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
    identity = shell.run(
        "id -u\nuname -m\n"
        + 'for attempt in 1 2 3 4; do roots=\'\'; for d in /proc/[0-9]*; do p=${d##*/}; x=$(readlink "$d/exe" 2>/dev/null); case "$x" in /customer/demo_v9|/new_customer/demo_v9) ;; *) continue;; esac; t=$(awk \'/^Tgid:/{print $2}\' "$d/status" 2>/dev/null); q=$(awk \'/^PPid:/{print $2}\' "$d/status" 2>/dev/null); [ "$t" = "$p" ] && [ -n "$q" ] || continue; px=$(readlink /proc/$q/exe 2>/dev/null); case "$px" in /customer/demo_v9|/new_customer/demo_v9) continue;; esac; roots="$roots $p"; done; set -- $roots; if [ "$#" -eq 1 ]; then echo "$1"; break; fi; if [ "$attempt" -eq 4 ]; then echo none; else sleep 1; fi; done'
    ).split()
    if len(identity) != 3 or identity[:2] != ["0", "armv7l"] or not re.fullmatch(r"\d{1,8}", identity[2]):
        raise SetupFailure(
            "Machine identity",
            "Expected root, armv7l and one display process",
            "This machine does not match the supported stock display.",
        )
    display = file_hash(shell, f"/proc/{identity[2]}/exe")
    if display != DISPLAY:
        raise SetupFailure(
            "Display checksum",
            display,
            "Display build is not supported by this package. Requires display version 1.1.1-70.",
        )
    if file_hash(shell, STARTUP) != STOCK:
        raise SetupFailure(
            "Stock startup",
            "Checksum differs from stock",
            "Startup is already modified or unrecognized. Use the existing machine connection or recovery kit.",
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
    return electrical_samples(output, pid)


def electrical_samples(output, pid):
    """Same ten-sample identity, activity and electrical checks as Build 145."""
    rows, known, complete = [], False, False
    try:
        for line in output.splitlines():
            line = line.strip()
            if line == "RP_IDLE_RC=0":
                complete = True
            if not line.startswith("{"):
                continue
            row = json.loads(line)
            if row.get("type") == "metadata":
                known = row.get("display_sha256") == DISPLAY and str(row.get("pid")) == pid
            elif row.get("type") == "sample":
                r = row["registers"]
                if (
                    len(r) != 112
                    or row["seq"] != len(rows)
                    or any(type(v) is not int or not 0 <= v <= 65535 for v in r)
                ):
                    raise ValueError
                if r[6] or r[16] or r[22] or r[24] or r[52] or r[33] & 0x5240:
                    raise Stop(
                        "The display reported activity. Keep the machine idle before trying again. Nothing was installed"
                    )
                rows.append(r)
    except (ValueError, KeyError, TypeError):
        raise Stop("The machine's idle state could not be confirmed. Nothing was installed") from None
    if not complete or not known or len(rows) != 10:
        raise Stop("The machine's idle state could not be confirmed. Nothing was installed")
    versions = [
        bytes(sum(([r[i] & 255, r[i] >> 8] for i in range(80, 83)), [])).decode("ascii", "replace")
        for r in rows
    ]
    volts = sorted(r[49] for r in rows)
    return dict(
        mcu=versions[0]
        if len(set(versions)) == 1 and re.fullmatch(r"V[0-9]\.[0-9]\.[0-9]", versions[0])
        else None,
        factory=rows[0][67] if len({r[67] for r in rows}) == 1 else None,
        hz=rows[0][61] if len({r[61] for r in rows}) == 1 else None,
        volts=volts[len(volts) // 2] if 1 <= volts[0] and volts[-1] <= 300 else None,
        min_volts=volts[0],
        max_volts=volts[-1],
    )


def supported(e):
    return bool(
        e
        and e["mcu"] == "V5.1.4"
        and e["factory"] == 120
        and e["hz"] == 60
        and e["min_volts"] >= 85
        and e["max_volts"] <= 135
    )


def require_supported(e):
    if not supported(e):
        raise Stop(
            "This package requires controller V5.1.4, a 120 V machine and 60 Hz mains with readings within the controller’s 85–135 V boot-check window. Nothing was installed"
        )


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
    if not (
        plan.get("release") == "beta-0.3.0"
        and plan.get("supported_profile") == "us-110"
        and plan.get("operator_confirmed_mcu_required") == "5.1.4"
        and plan.get("storage_headroom_ok") is True
        and plan.get("memory_headroom_ok") is True
    ):
        raise Stop("The machine did not pass the installer's own checks. Nothing was installed")
    if any(
        plan.get(k) for k in ("preflight_error", "startup_error", "transaction_pending", "staging_pending")
    ):
        raise Stop("Startup or a pending transaction needs review. Nothing was installed")
    ready = plan.get("install_preflight") or {}
    fresh = (
        ready.get("kind") == "fresh"
        and plan.get("state") == "not installed or recovery unavailable"
        and plan.get("detail") == "lstat /customer/rotarypumpers-beta-recovery: no such file or directory"
    )
    retained = ready.get("kind") == "retained" and plan.get("state") in ("installed", "uninstalled")
    if ready.get("ready") is not True or not (fresh or retained):
        raise Stop("The retained recovery state could not be confirmed. Nothing was installed")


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


def install(shell, base, installer, services, capture=CAPTURE, prior=None):
    """services: backup(bytes), verify(auth), save(auth) and progress(text)."""
    services.progress("Checking the machine")
    pid = check(shell)
    if shell.run("pidof rp-settings-service-059-armv7 rp-secure-link-armv7 || true"):
        raise Stop("Companion is already running on this machine. Try Pair with this machine instead")
    detach = shell.run(
        "if command -v setsid >/dev/null 2>&1; then echo setsid; "
        "elif command -v nohup >/dev/null 2>&1; then echo nohup; else echo unavailable; fi"
    )
    if detach not in ("setsid", "nohup"):
        raise Stop(f"This machine can't start Companion safely. {NOTHING}")
    services.progress("Saving and checking your private backup")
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
        services.progress("Copying and checking setup tools")
        services.progress("Checking that the machine is idle")
        electrical = check_idle(shell, tool, f"{base}/payload", pid, capture)
        require_supported(electrical)
        if prior is not None and any(electrical[k] != prior[k] for k in ("mcu", "factory", "hz")):
            raise Stop(
                "Readings changed since compatibility check. Check compatibility again. Nothing was installed"
            )
        services.progress("Checking the installer")
        fetch(shell, tool, f"{base}/installer", installer["size"], installer["sha"], "installer")
        if shell.run(f"chmod 700 {tool} && {tool} --self-test") != SELF_TEST:
            raise Stop(f"The installer did not pass its own test. {NOTHING}")
        check_plan(shell.run(f"{tool} --plan"))
        services.progress("Installing and checking machine software")
        # A failed stage can leave notes behind. The guarded abort accepts only unchanged stock startup.
        staged = True
        act(shell, tool, "stage", f" --source {base}/payload --machine-profile us-110 --mcu-version 5.1.4")
        auth = read_pairing(shell)
        services.progress("Starting Companion services")
        act(shell, tool, "activate")
        activated = True
        services.progress("Starting Companion services")
        starting = True
        shell.run(
            f"{detach} /bin/sh /customer/rotarypumpers-beta/current/service.sh </dev/null >/dev/null 2>&1 &"
        )
        services.progress("Verifying and saving Home Assistant pairing")
        services.verify(auth)
        services.save(auth)
        services.progress("Confirming startup and pairing")
        try:
            act(shell, tool, "confirm-live")
        except (Stop, OSError):
            try:
                status = json.loads(shell.run(f"{tool} --status"))
                if not (
                    status.get("state") == "installed"
                    and status.get("selected_release") == "beta-0.3.0"
                    and status.get("startup_selected") == "companion"
                    and all(
                        status.get(k) is True
                        for k in ("startup_confirmed", "payload_verified", "pairing_verified")
                    )
                    and all(status.get(k) is False for k in ("transaction_pending", "staging_pending"))
                ):
                    raise ValueError
                services.verify(auth)
            except (Stop, OSError, ValueError):
                raise Installed(
                    "Home Assistant pairing was saved. Startup confirmation was not verified. Keep the backup and do not reinstall"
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
            raise Stop("Installation stopped. Stock startup restored. No automatic retry.") from None
        if isinstance(error, Stop):
            raise
        raise Stop(f"The connection to the machine was lost. {NOTHING}") from None
    finally:
        tidy(shell, tool)


@contextmanager
def files(
    package, installer, address, port, bind="0.0.0.0", public=None, peer=None, removal=None, receiver=None
):
    """Lends the checked setup files to the machine, under an address nobody can guess."""
    key = secrets.token_hex(16)
    served = {f"/{key}/installer": installer.read_bytes()} if installer else {}
    if removal is not None:
        served[f"/{key}/service-return"] = removal.read_bytes()
    if package is not None:
        with zipfile.ZipFile(package) as source:
            for name in source.namelist():
                if name != "release.sig":
                    served[f"/{key}/payload/{name}"] = source.read(name)

    class Handler(BaseHTTPRequestHandler):
        timeout = 1200 if receiver else 60

        def log_message(self, *_):
            pass

        def log_error(self, format, *args):
            if receiver is not None and "Request timed out" in format:
                receiver.failed(TimeoutError())

        def handle(self):
            if peer and self.client_address[0] != peer:
                return
            super().handle()

        def parse_request(self):
            if receiver is None or not self.raw_requestline.startswith(b"POST "):
                self.connection.settimeout(20)
                return super().parse_request()
            self.command, self.request_version, self.close_connection = "POST", "HTTP/1.1", True
            self.requestline = self.raw_requestline.decode("ascii", "replace").rstrip("\r\n")
            try:
                if len(self.requestline) > 1024 or self.requestline != f"POST /{key}/backup HTTP/1.1":
                    raise ValueError("Invalid request")
                self.path = f"/{key}/backup"
                self.headers = Message()
                count = 0
                while True:
                    raw = self.rfile.readline(8194)
                    if len(raw) == 8194 and not raw.endswith(b"\n"):
                        raise ValueError("Oversized header")
                    if not raw or not raw.endswith(b"\n"):
                        raise EOFError("Incomplete header")
                    line = raw.replace(b"\r", b"").rstrip(b"\n")
                    if len(line) > 8192:
                        raise ValueError("Oversized header")
                    if not line:
                        break
                    count += 1
                    name, sep, value = line.partition(b":")
                    if count > 40 or not sep or not name or name.decode("ascii").lower() in self.headers:
                        raise ValueError("Invalid headers")
                    self.headers[name.decode("ascii").lower()] = value.decode("ascii").strip()
                return True
            except (OSError, ValueError, EOFError) as error:
                receiver.failed(error)
                self.send_error(400, "Backup could not be verified")
                return False

        def do_POST(self):
            if receiver is None or self.path != f"/{key}/backup" or (peer and self.client_address[0] != peer):
                self.send_error(404)
                return
            receiver.receive(self)

        def do_GET(self):
            data = served.get(self.path) if not peer or self.client_address[0] == peer else None
            self.send_response(404 if data is None else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data or b"")))
            self.end_headers()
            self.wfile.write(data or b"")
            # Waiting for the machine to hang up first keeps the last bytes from being lost.
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(60)
            while self.connection.recv(1024):
                pass
            self.close_connection = True

    class TransferServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            log_failure(
                "Local transfer", receiver=receiver.failure_details() if receiver else "Connection ended"
            )

    try:
        server = TransferServer((bind, port), Handler)
    except OSError:
        raise Stop(f"The setup files could not be lent to the machine. {NOTHING}") from None
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
    try:
        yield f"http://{address}:{public or server.server_address[1]}/{key}"
    finally:
        server.shutdown()
        server.server_close()
