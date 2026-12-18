"""A pretend stock machine: its setup connection, its installer and its two services.

Setup commands really run, in a shell that is kept inside a temporary folder."""

import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from meraki_bridge import setup, software

KEY = Ed25519PrivateKey.generate()  # Ephemeral test-only signing key; never stored.
PUBLIC = KEY.public_key().public_bytes_raw()
INSTALLER = r"""#!/bin/sh
root=ROOT; base=$root/customer/rotarypumpers-beta; keep=$root/customer/rotarypumpers-beta-recovery
echo "$1" >> $root/actions
fail() { [ -e "$root/fail$1" ] && { echo "RP_BETA_INSTALL_STOP: test"; exit 1; }; return 0; }
ok() { echo "{\"action\":\"$1\",\"result\":\"verified\",\"machine_settings_modified\":false,\"running_services_changed\":false,\"reboot_performed\":false}"; }
fail "$1"
case "$1" in
--self-test) echo "SELF_TEST" ;;
--plan) cat $root/plan ;;
--stage)
  [ "$4 $5 $6 $7" = "--machine-profile us-110 --mcu-version 5.1.4" ] || exit 1
  mkdir -p $base/current $keep/pairing
  for f in release.json rp-secure-link-armv7; do wget -q -O $base/$f "$3/$f" || exit 1; done
  cp $root/export $keep/pairing/phone-pairing.json; ok stage ;;
--activate) echo "touch $root/started" > $base/current/service.sh; ok activate ;;
--confirm-live) [ -e $root/started ] && ok confirm-live ;;
--abort-prepared) rm -rf $base $keep; ok abort-prepared ;;
--abort-first-install) rm -rf $base $keep; ok abort-first-install ;;
esac
""".replace("SELF_TEST", setup.SELF_TEST)
PLAN = dict(
    release="beta-0.3.0",
    supported_profile="us-110",
    operator_confirmed_mcu_required="5.1.4",
    storage_headroom_ok=True,
    memory_headroom_ok=True,
    preflight_error="",
    startup_error="",
    transaction_pending=False,
    staging_pending=False,
    state="not installed or recovery unavailable",
    detail="lstat /customer/rotarypumpers-beta-recovery: no such file or directory",
    install_preflight=dict(ready=True, kind="fresh"),
)
WGET = f"""#!{sys.executable}
import sys, urllib.request
args = sys.argv[1:]
data = urllib.request.build_opener(urllib.request.ProxyHandler({{}})).open(args[-1], timeout=5).read()
open(args[args.index("-O") + 1], "wb").write(data)
"""


def script(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def package(path, version="beta-0.3.0", key=KEY, spoil=None):
    """A small signed package with the real layout."""
    files = {name: (name * 3).encode() for name in software.MEMBERS}
    rows = [dict(name=n, size=len(d), sha256=hashlib.sha256(d).hexdigest()) for n, d in files.items()]
    release = dict(schema=2, release=version, profile="us-110", mcu="5.1.4", files=rows)
    raw = json.dumps(release).encode()
    if spoil:
        files[spoil] += b"!"
    with zipfile.ZipFile(path, "w") as out:
        for name, data in {**files, "release.json": raw, "release.sig": key.sign(raw)}.items():
            out.writestr(name, data)
    return path


class Stock:
    def __init__(self, root, auth, monkeypatch):
        self.root, self.commands = root, []
        (root / "customer").mkdir(parents=True)
        (root / "proc/77").mkdir(parents=True)
        (root / "bin").mkdir()
        (root / "customer/demo.sh").write_text("#!/bin/sh\nstock\n")
        (root / "proc/77/exe").write_text("display")
        (root / "proc/77/status").write_text("Tgid:\t77\nPPid:\t1\n")
        script(
            root / "bin/readlink",
            f'#!/bin/sh\ncase "$1" in */proc/77/exe) echo {root}/customer/demo_v9;; *) /usr/bin/readlink "$1";; esac\n',
        )
        (root / "plan").write_text(json.dumps(PLAN))
        export = dict(auth, protocol="rp-secure-stream-v1", port=9443)
        (root / "export").write_text(json.dumps(export))
        script(root / "bin/wget", WGET)
        # Match BusyBox's file argument on macOS as well as Linux.
        script(
            root / "bin/base64",
            f"#!{sys.executable}\nimport base64,sys\nsys.stdout.write(base64.b64encode(open(sys.argv[1], 'rb').read()).decode()+'\\n')\n",
        )
        script(root / "bin/uname", "#!/bin/sh\necho armv7l\n")
        script(root / "bin/id", "#!/bin/sh\necho 0\n")
        script(
            root / "bin/pidof",
            f'#!/bin/sh\n[ "$1" = demo_v9 ] && echo 77 && exit\n[ -e {root}/started ] && echo 88 99\n',
        )
        monkeypatch.setattr(setup, "STOCK", hashlib.sha256(b"#!/bin/sh\nstock\n").hexdigest())
        monkeypatch.setattr(setup, "DISPLAY", hashlib.sha256(b"display").hexdigest())
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def capture(self, busy=False):
        """The idle check, as a file in the package. Returns what setup expects of it."""
        registers = [0] * 112
        registers[22] = int(busy)
        registers[80:83] = [0x3556, 0x312E, 0x342E]
        registers[67], registers[49], registers[61] = 120, 122, 60
        rows = [dict(type="metadata", display_sha256=setup.DISPLAY, pid=77)]
        rows += [dict(type="sample", seq=i, registers=registers) for i in range(10)]
        return "#!/bin/sh\n" + "".join(f"echo '{json.dumps(row)}'\n" for row in rows)

    def installer(self):
        return INSTALLER.replace("ROOT", str(self.root)).encode()

    def actions(self):
        path = self.root / "actions"
        return path.read_text().split() if path.exists() else []

    def files(self):
        return sorted(p.name for p in (self.root / "customer").iterdir())

    def serve(self):
        while True:
            try:
                link, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self.session, args=(link,), daemon=True).start()

    def session(self, link):
        try:
            self._session(link)
        except (ConnectionError, OSError):
            pass  # A normally closed simulated shell can send a final TCP reset.

    def _session(self, link):
        with link, link.makefile("rb") as stream:
            link.sendall(b"\xff\xfd\x01\xff\xfb\x03\xff\xfa\x18\x01\xff\xf0\r\nBusyBox\r\n/ # ")
            try:
                answer = stream.read(6)
            except OSError:
                return
            if not answer:  # Only looking.
                return
            assert answer == b"\xff\xfc\x01\xff\xfe\x03"
            body = b""
            while line := stream.readline():
                # A terminal repeats what is typed, so markers also appear inside the commands.
                link.sendall(line.replace(b"\n", b"\r\n") + b"> ")
                body += line
                if line == b"}\r\n":
                    link.sendall(self.execute(body.replace(b"\r", b"").decode()) + b"/ # ")
                    body = b""

    def execute(self, text):
        self.commands.append(text)
        root = str(self.root)
        local = re.sub(r"(?<![\w/])/(customer|proc|sys)/", rf"{root}/\1/", text)
        local = local.replace("/tmp/rp-phone", root + "/rp-phone")
        local = local.replace("/tmp/rp-service-return-armv7", root + "/rp-service-return-armv7")
        path = dict(os.environ, PATH=f"{root}/bin:{os.environ['PATH']}")
        # A file, because something left running in the background would keep a pipe open.
        with tempfile.TemporaryFile() as out:
            subprocess.run(["sh", "-c", local], env=path, stdout=out, stderr=out, timeout=60)
            out.seek(0)
            shown = out.read()
        shown = shown.replace(f"{root}/rp-phone".encode(), b"/tmp/rp-phone")
        shown = shown.replace(f"{root}/rp-service-return-armv7".encode(), b"/tmp/rp-service-return-armv7")
        return shown.replace(root.encode(), b"").replace(b"\n", b"\r\n")

    def close(self):
        self.listener.close()


class Service:
    """The two encrypted services, as far as tasks use them: 9443 upkeep and 9444 settings."""

    def __init__(self, tls, token="a" * 64):
        self.context, self.pin = tls
        self.token, self.epoch = token, "b" * 32
        self.version, self.last, self.maintenance = "beta-0.3.0", None, []
        self.reply = {"status": "accepted"}
        self.after = lambda op: None
        self.values = dict(celsius=88, yield_raw=360, dose_raw=180)
        self.preinfusion = dict(enabled=False, pressure_bar=3, duration_s=8, pause_s=5, saved_match=True)
        self.asked, self.results, self.able = [], {}, {}
        self.hook = lambda request: None
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def auth(self):
        return {"token": self.token, "certificate_sha256": self.pin}

    def serve(self):
        while True:
            try:
                raw, _ = self.listener.accept()
            except OSError:
                return
            try:
                with raw, self.context.wrap_socket(raw, server_side=True) as link:
                    link.settimeout(5)
                    with link.makefile("rb") as stream:
                        self.answer(link, stream)
            except (OSError, ConnectionAbortedError):
                continue

    def answer(self, link, stream):
        def say(row):
            link.sendall(json.dumps(row).encode() + b"\n")

        op, _, token = stream.readline().decode().strip().partition(" ")
        if token != self.token:
            return
        if op == "RP-STATE/1":
            say({"ui": "stock", "status": "Locked"})
        elif op == "RP-MAINT/1":
            words = stream.readline().decode().split()
            if words[0] == "status":
                say(dict(status="ok", version=self.version, free_bytes=50 << 20, last_result=self.last))
                return
            self.maintenance.append((words[0], stream.read(int(words[1])) if len(words) > 1 else b""))
            say(self.reply)
            self.after(words[0])
        elif op == "RP-TEMP/1":
            say(self.capabilities())
            if line := stream.readline(513):
                request = json.loads(line)
                self.asked.append(request)
                self.hook(request)
                say(dict(self.process(request), type="result", id=request["id"]))

    def capabilities(self):
        names = "temperature yield dose recipe_return_home navigation_ready_guard home_appearance"
        names += " preinfusion_read preinfusion_toggle preinfusion_navigation_home"
        able = dict.fromkeys(names.split(), True)
        row = dict(able, type="capabilities", protocol="rp-temperature-v1", epoch=self.epoch)
        return dict(row, **self.able)

    def process(self, q):
        kind = q["type"]
        if kind == "get_result":
            return self.results.get(q["id"], {"status": "unknown"})
        if kind == "get_preinfusion":
            return dict(status="verified", preinfusion=self.preinfusion)
        if kind == "set_home":
            return dict(status="applied", home=q["home"])
        if kind == "set_preinfusion":
            self.preinfusion["enabled"] = q["preinfusion"]["enabled"]
            state = dict(self.preinfusion, native_reply=True, settings_preserved=True)
            result = dict(status="verified", preinfusion=state)
        else:
            key, field, scale = dict(
                set_temperature=("celsius", "celsius", 1),
                set_yield=("yield_raw", "grams", 10),
                set_dose=("dose_raw", "dose_raw", 1),
            )[kind]
            self.values[key] = q[field] * scale
            result = dict(self.values, status="verified")
            if kind == "set_yield":
                result["grams"] = q["grams"]
            if kind == "set_dose":
                result["home_verified"] = q["return_home"]
        self.results[q["id"]] = result
        return result

    def close(self):
        self.listener.close()
