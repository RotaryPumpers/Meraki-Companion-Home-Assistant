"""Everything that asks the machine to do something. Each task starts with a button press.

One task runs at a time, and the recording steps aside for it. What a task is doing, and how it
ended, stays readable until the next one, so leaving the page loses nothing."""

import ipaddress
import json
import logging
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen

from . import control, install_warning, removal, setup
from .control import Control, Unconfirmed
from .diagnostics import log_failure, redact
from .library import read, write, write_bytes
from .protocol import check_link, pinned, private_ipv4, read_answer
from .shell import PORT as SHELL_PORT
from .shell import Shell, Stop
from .software import order

LOGGER = logging.getLogger(__name__)
SETUP_PORT = 8097
BACKUP_PORT = 8096
REFUSED = {
    "recording is active": "Something else is recording from the machine. Disconnect your phone first",
    "maintenance is pending": "The machine is still finishing an earlier update or removal",
}


def supervisor(path):
    """Home Assistant tells the App its own address on your network. Nothing else is asked."""
    request = Request(
        f"http://supervisor/{path}",
        headers={"Authorization": "Bearer " + os.environ.get("SUPERVISOR_TOKEN", "")},
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)["data"]


def home_network():
    """The network Home Assistant is on, and the port the setup files can be reached at."""
    try:
        faces = [f for f in supervisor("network/info")["interfaces"] if f.get("connected", True)]
        faces.sort(key=lambda f: not f.get("primary"))
        for face in faces:
            for address in (face.get("ipv4") or {}).get("address") or []:
                found = ipaddress.IPv4Interface(address)
                try:
                    private_ipv4(found.ip)
                except ValueError:
                    continue
                ports = supervisor("addons/self/info").get("network") or {}
                return found, ports.get(f"{SETUP_PORT}/tcp")
    except (OSError, ValueError, KeyError, TypeError) as error:
        LOGGER.warning("Home network not found: %s", type(error).__name__)
    raise Stop("Home Assistant could not tell which network it is on")


def home_backup_port():
    """The separate, explicitly mapped recovery listener port."""
    return (supervisor("addons/self/info").get("network") or {}).get(f"{BACKUP_PORT}/tcp")


def reason(error):
    """Fixed, plain text only. Never anything the machine or the system wrote."""
    if isinstance(error, (Stop, Unconfirmed)):
        return str(error)
    if isinstance(error, ValueError):
        if "certificate" in str(error):
            return "Companion on the machine has a new pairing. Press Pair with this machine in Settings"
        if type(error) is ValueError and str(error)[:1].isupper():
            return str(error)
        return "The machine sent an unexpected answer"
    return "The machine could not be reached. Check that it is on and your phone is disconnected"


class Tasks:
    def __init__(self, recorder, shelf, network=home_network):
        self.recorder, self.shelf, self.network = recorder, shelf, network
        self.shell_port, self.control_port, self.serve_port = SHELL_PORT, control.PORT, SETUP_PORT
        self.backup_port, self.backup_public_port = BACKUP_PORT, home_backup_port
        self.pause, self.capture = 2, setup.CAPTURE
        self.lock = threading.Lock()
        self.job = self.worker = None
        self.file = recorder.directory / "recipe-change.json"
        self.change = read(self.file, None)
        if self.change and not (self.change["asked"] and self.change["completed"] < self.change["total"]):
            self.forget()
        elif self.change and not self.change.get("text"):
            self.note(text=self.stopped("The App restarted in the middle of it"))
        self.backup = recorder.directory / "stock-startup-backup.sh"
        self.tool_outputs = []
        self.software = {}
        self.compatibility = None
        self.removal_store = removal.Store(recorder.directory)
        self.removal_factory = lambda host, clean: removal.Machine(self, host, clean)
        self.applied_file = recorder.directory / "applied-recipe.json"
        self.applied = read(self.applied_file, None)
        self.applied_at = 0

    def state(self):
        change = self.change
        return dict(
            host=self.recorder.host,
            job=self.job and dict(self.job),
            change=change and {k: change.get(k) for k in ("recipe", "name", "done", "text", "can_check")},
            compatibility=self.compatibility,
            applied_recipe=self.applied_state(),
            install_warning=dict(
                title=install_warning.TITLE, text=install_warning.TEXT, accept=install_warning.ACCEPT
            ),
            removal_pending=self.removal_store.file.exists(),
            removal_clean=self.removal_mode(),
            software=dict(
                self.software,
                package=self.shelf.version,
                can_install=bool(getattr(self.shelf, "setup_package", None)) or self.shelf.can_install,
                backup=self.backup.exists(),
                backup_location="/data/shots/stock-startup-backup.sh",
                recovery_location="/data/shots/machine-recovery",
            ),
        )

    def removal_mode(self):
        try:
            state = read(self.removal_store.file, {})
            return isinstance(state, dict) and state.get("clean") is True
        except (OSError, ValueError):
            return False  # Keep the dashboard usable; Remove reports the receipt error.

    # Running one task --------------------------------------------------------

    def begin(self, kind, action, text="Starting", recording=False):
        with self.lock:
            if self.job and self.job["running"]:
                raise ValueError("The machine is busy with another task")
            self.tool_outputs = []
            self.job = dict(kind=kind, text=text, running=True, ok=None, part=None, found=None)
            self.worker = threading.Thread(target=self.run, args=(action, recording), daemon=True)
            self.worker.start()

    def say(self, text, part=None):
        self.job = dict(self.job, text=text, part=part)

    def run(self, action, recording):
        ok, text = False, "That did not work. Nothing more was sent to the machine"
        try:
            if recording:
                text = action()
            else:
                with self.recorder.away():
                    text = action()
            ok = True
        except (Stop, Unconfirmed, OSError, ValueError) as error:
            text = redact(reason(error), self.recorder.auth.values())
            self.report_failure(error)
        except Exception as error:  # A task must always end, or no other could start.
            self.report_failure(error)
        finally:
            self.job = dict(self.job, running=False, ok=ok, text=text, part=None)

    def capture_output(self, output):
        self.tool_outputs.append(redact(output, self.recorder.auth.values()))
        self.tool_outputs = self.tool_outputs[-16:]

    def report_failure(self, error):
        if self.job["kind"] in ("install", "check", "update", "remove"):
            log_failure(
                self.job["kind"],
                "\n".join(self.tool_outputs),
                str(error),
                secrets=self.recorder.auth.values(),
            )
        else:
            LOGGER.warning("Task %s: %s", self.job["kind"], type(error).__name__)

    def clear(self):
        with self.lock:
            if self.job and not self.job["running"]:
                self.job = None

    def paired(self):
        if not self.recorder.paired():
            raise ValueError("Pair your machine first")

    def settled(self):
        if self.change:
            raise ValueError("Check the last recipe change first")

    # Pairing -----------------------------------------------------------------

    def address(self, data):
        try:
            return private_ipv4((data.get("host") or "").strip())
        except ValueError:
            raise ValueError("Enter the machine's address, for example 192.168.1.50") from None

    def same_network(self, host):
        mine, _ = self.network()
        if ipaddress.ip_address(host) not in mine.network or (
            ipaddress.ip_address(host) == mine.ip and not mine.ip.is_loopback
        ):
            raise Stop("Connect to the same home network as the Meraki")

    def open_shell(self, host):
        return Shell(host, self.shell_port, observer=self.capture_output)

    def find(self, _=None):
        self.begin("find", self.scan, "Looking on your network", recording=True)

    def scan(self):
        mine, _ = self.network()
        # Home networks are small. Never look further than the 254 nearest addresses.
        near = ipaddress.ip_network(f"{mine.ip}/{max(mine.network.prefixlen, 24)}", strict=False)

        def answers(host):
            try:
                with socket.create_connection((str(host), self.shell_port), timeout=0.45):
                    return str(host)
            except OSError:
                return None

        hosts = [host for host in near.hosts() if host != mine.ip]
        with ThreadPoolExecutor(24) as pool:
            found = [host for host in pool.map(answers, hosts) if host]
        self.job = dict(self.job, found=found)
        if not found:
            raise Stop("No machine was found. Check that it is on, or type its address")
        return "Choose your machine"

    def pair(self, data):
        if self.recorder.pairing_file is None:
            raise ValueError("Pairing is set in the App configuration")
        host = self.address(data) if data.get("host") else self.recorder.host
        if not host:
            raise ValueError("Find your machine first")
        self.begin("pair", lambda: self.do_pair(host), "Asking the machine for its pairing")

    def do_pair(self, host):
        self.same_network(host)
        with self.open_shell(host) as shell:
            auth = setup.read_pairing(shell)
        self.say("Checking the new pairing")
        self.verify(host, auth, 3)
        self.save(host, auth)
        return "Paired with your machine. Your phone stays paired too"

    def verify(self, host, auth, attempts):
        for attempt in range(attempts):
            try:
                return check_link(host, self.recorder.port, auth)
            except (OSError, ValueError):
                if attempt + 1 < attempts:
                    time.sleep(self.pause)
        raise Stop("The machine did not accept its own pairing. Switch it off and on, then try again")

    def save(self, host, auth):
        self.recorder.pair(dict(auth, host=host))

    # Machine software --------------------------------------------------------

    def ask(self, request, timeout=8, package=None, sent=None):
        """One maintenance request over the paired connection."""
        r = self.recorder
        with pinned(r.host, r.port, r.auth, timeout=timeout) as link:
            link.sendall(f"RP-MAINT/1 {r.auth['token']}\n{request}\n".encode("ascii"))
            if package:
                total, done = package.stat().st_size, 0
                with open(package, "rb") as source:
                    while data := source.read(65536):
                        link.sendall(data)
                        done += len(data)
                        sent(done / total)
            with link.makefile("rb") as stream:
                answer = read_answer(stream, capture=self.capture_output)
                return answer

    def status(self):
        answer = self.ask("status")
        if answer.get("status") != "ok" or not isinstance(answer.get("version"), str):
            raise Stop("This machine's software can't be updated from here yet. Use the Mac kit once")
        last = answer.get("last_result")
        answer["last_result"] = last if isinstance(last, dict) else {}
        free = answer.get("free_bytes")
        self.software = dict(
            version=answer["version"],
            free_mb=free // 1048576 if type(free) is int else None,
            last=answer["last_result"].get("status"),
        )
        return answer

    def look(self, _=None):
        self.paired()
        self.begin("look", self.do_look, "Asking the machine")

    def do_look(self):
        version = self.status()["version"]
        newer = None
        try:
            self.say("Looking for a newer version")
            newest = self.shelf.newest()
            newer = newest and newest[0]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        best = max((v for v in (newer, self.shelf.version) if v), key=order, default=None)
        self.software["update"] = best if best and order(best) > order(version) else None
        if self.software["update"]:
            return f"Your machine has {version}. Version {best} is ready to install"
        if newer is None:
            return f"Your machine has {version}. No published update was found"
        return f"Your machine has {version}. That is the newest"

    def take(self, file):
        """A setup file picked on this device."""
        if self.job and self.job["running"]:
            raise ValueError("The machine is busy with another task")
        version = self.shelf.put(file)
        have = self.software.get("version")
        if have:
            self.software["update"] = version if order(version) > order(have) else None
        return {"version": version, "can_install": self.shelf.can_install}

    def update(self, data):
        self.paired()
        self.settled()
        self.begin("update", self.do_update, "Getting ready")

    def do_update(self):
        before = self.status()
        version = before["version"]
        if not self.shelf.version:
            found = self.shelf.newest()
            if not found or order(found[0]) <= order(version):
                raise Stop(f"Your machine already has the newest version, {version}")
            self.say("Downloading the update")
            self.shelf.get(found)
        target = self.shelf.version
        package = self.shelf.package
        self.say("Sending the update to the machine", 0)
        try:
            answer = self.ask(
                f"update {package.stat().st_size}",
                240,
                package,
                lambda part: self.say("Sending the update to the machine", part),
            )
        except (OSError, ValueError):
            raise Stop("The connection ended early. Check for updates before you try again") from None
        self.accepted(answer)
        self.say("The machine is installing and checking itself")
        fresh = False
        for _ in range(90):
            time.sleep(self.pause)
            try:
                now = self.status()
            except (OSError, ValueError, Stop):
                fresh = True
                continue
            last = now["last_result"]
            if last == before["last_result"]:
                continue
            if (
                last.get("operation") == "update"
                and last.get("status") == "healthy"
                and now["version"] == target
            ):
                self.software["update"] = None
                return f"Updated to {target}. The machine checked itself and is healthy"
            # An earlier update's result must not be mistaken for this one's.
            fresh = fresh or last != before["last_result"]
            if not fresh:
                continue
            if last.get("operation") == "update" and last.get("status") == "rolled_back":
                raise Stop(f"The update did not pass its checks. The machine went back to {version}")
            if (
                last.get("operation") in ("update", "maintenance")
                and last.get("status") == "failed_recovery_required"
            ):
                raise Stop("The update needs help. Use the recovery kit on your Mac")
        raise Stop("The result is not confirmed yet. Check for updates before you try again")

    @staticmethod
    def accepted(answer):
        if answer.get("status") != "accepted":
            why = REFUSED.get(answer.get("reason"), "The machine was not ready. Let it rest and try again")
            raise Stop(why)

    def remove(self, data):
        try:
            pending = self.removal_store.load()
        except (OSError, ValueError, KeyError, TypeError, Stop) as error:
            message = (
                str(error)
                if isinstance(error, Stop)
                else "Saved removal progress could not be verified. Keep your backups; no files were changed"
            )
            log_failure("Remove progress", receiver=message)
            raise ValueError(message) from None
        if not pending:
            self.paired()
        self.remove_host = pending["host"] if pending else self.recorder.host
        self.settled()
        if data.get("confirm") != "remove":
            raise ValueError("Confirm the removal first")
        self.remove_clean = data.get("clean", False)
        if type(self.remove_clean) is not bool:
            raise ValueError("Choose what to keep on the machine")
        self.begin("remove", self.do_remove, "Saving a private recovery backup before removal")

    def do_remove(self):
        def complete(clean):
            self.clear_applied()
            self.recorder.set_stay(False)
            if clean:
                self.gone()

        flow = removal.Workflow(self.removal_store, self.removal_factory, self.say, complete=complete)
        flow.run(self.remove_host, self.remove_clean)
        return "Removed. Your Meraki is back to stock ✓. Your Home Assistant shots, recipes and private backup were kept"

    def gone(self):
        self.recorder.unpair()
        self.software = {}

    # First setup -------------------------------------------------------------

    def check(self, data):
        host = self.address(data)
        self.begin("check", lambda: self.do_check(host), "Checking this machine")

    def do_check(self, host):
        self.same_network(host)
        self.compatibility = None
        mine, port = self.network()
        if not port:
            raise Stop(
                "Home Assistant has the setup port switched off. Turn on 8097 in the App's Configuration"
            )
        package = getattr(self.shelf, "setup_package", self.shelf.package)
        installer = getattr(self.shelf, "setup_installer", self.shelf.installer)
        with setup.files(package, installer, mine.ip, self.serve_port, public=port, peer=host) as url:
            with self.open_shell(host) as shell:
                pid = setup.check(shell)
                electrical = setup.check_idle(
                    shell,
                    "/tmp/rp-phone-" + __import__("secrets").token_hex(12),
                    url + "/payload",
                    pid,
                    self.capture,
                )
                setup.require_supported(electrical)
        self.compatibility = dict(host=host, **electrical)
        self.job = dict(self.job, found=[host])
        return "This machine can be set up. Display 1.1.1-70, controller V5.1.4, US 120 V / 60 Hz and stock startup verified"

    def install(self, data):
        if self.recorder.pairing_file is None:
            raise ValueError("Pairing is set in the App configuration")
        host = self.address(data)
        if data.get("accept_risk") is not True:
            raise ValueError("Read Before you install and tick the risk acknowledgement first")
        if not (getattr(self.shelf, "setup_package", None) or self.shelf.can_install):
            raise ValueError("Choose the machine setup file first")
        self.settled()
        self.begin("install", lambda: self.do_install(host), "Checking this machine")

    def do_install(self, host):
        mine, port = self.network()
        if not port:
            raise Stop(
                "Home Assistant has the setup port switched off. Turn on 8097 in the App's Configuration"
            )
        prior = self.compatibility if self.compatibility and self.compatibility["host"] == host else None
        if prior is None:
            self.do_check(host)
            prior = self.compatibility
        services = Services(self, host)
        installer = self.shelf.installers["beta-0.3.0"]
        with setup.files(
            getattr(self.shelf, "setup_package", self.shelf.package),
            getattr(self.shelf, "setup_installer", self.shelf.installer),
            mine.ip,
            self.serve_port,
            public=port,
            peer=host,
        ) as url:
            with self.open_shell(host) as shell:
                setup.install(shell, url, installer, services, self.capture, prior)
        return "Your Meraki is set up and paired with Home Assistant. Verified startup backup: /data/shots/stock-startup-backup.sh (kept through App updates and restarts)"

    # Recipes -----------------------------------------------------------------

    def link(self):
        r = self.recorder
        return Control(r.host, r.auth, self.control_port)

    def apply(self, data):
        self.paired()
        self.settled()
        with self.recorder.lock:
            recipe = self.recorder.library.recipe(data.get("id"))
        if not recipe:
            raise ValueError("Recipe unavailable")
        control.plan(recipe)
        control.home_look(recipe)
        self.begin("apply", lambda: self.do_apply(dict(recipe)), "Checking the machine")

    def note(self, **changes):
        """Saved before each command is sent, so that a restart knows what was asked."""
        self.change = dict(self.change or {}, **changes)
        write(self.file, self.change)

    def stopped(self, why):
        name = control.NAMES.get(self.change.get("step"), "the next step")
        text = f"Stopped at {name}. {why}. Check the machine before you brew."
        done = [control.NAMES[kind] for kind in list(control.NAMES)[: self.change["completed"]]]
        return text + (f" Already set: {', '.join(done)}." if done else "")

    def forget(self):
        self.change = None
        self.file.unlink(missing_ok=True)

    def clear_applied(self):
        self.applied = None
        self.applied_file.unlink(missing_ok=True)

    def applied_state(self):
        if not self.applied:
            return None
        current = self.recorder.library.recipe(self.applied["id"])
        if current is None or any(
            current.get(k) != self.applied["recipe"].get(k)
            for k in ("brew_c", "dose_g", "yield_g", "preinfusion_mode")
        ):
            self.clear_applied()
            return None
        if self.recorder.updated and self.recorder.updated > self.applied_at:
            live = self.recorder.live
            wanted = self.applied["recipe"]
            for field, key in (("target", "brew_c"), ("dose_target", "dose_g"), ("yield_target", "yield_g")):
                if live.get(field) is not None and abs(live[field] - wanted[key]) > 0.05:
                    self.clear_applied()
                    return None
            mode = wanted.get("preinfusion_mode")
            if (
                mode in ("on", "off")
                and live.get("preinfusion") is not None
                and live["preinfusion"] != (mode == "on")
            ):
                self.clear_applied()
                return None
        return self.applied["id"]

    def do_apply(self, recipe):
        self.clear_applied()

        def journal(**changes):
            new = dict(self.change or {}, recipe=recipe["id"], name=recipe["name"], **changes)
            new.update(done=new["completed"], can_check=bool(new["request"]))
            # True from the moment before the first command goes out.
            new["asked"] = bool(new["request"] or new["completed"])
            self.note(**new)

        link = self.link()
        try:
            able, look = link.apply(recipe, journal, self.say)
        except (Unconfirmed, OSError, ValueError) as error:
            if not (self.change or {}).get("asked"):
                self.forget()
                raise Stop(f"{reason(error)}. Nothing was changed") from None
            why = "The connection ended before the machine answered" if isinstance(error, OSError) else None
            self.note(text=self.stopped(why or reason(error)))
            raise Stop(self.change["text"]) from None
        self.forget()
        with self.recorder.lock:
            if self.recorder.library.recipe(recipe["id"]):
                self.recorder.library.save(selected=recipe["id"])
        self.applied = dict(id=recipe["id"], recipe=recipe)
        self.applied_at = time.monotonic()
        write(self.applied_file, self.applied)
        text = f"{recipe['name']} is on the machine. Set the grinder to {recipe['grind']} by hand"
        if able.get("home_appearance") is True:
            try:
                self.say("Setting the name on the machine's Home screen")
                if not link.look(look):
                    raise ValueError
            except (OSError, ValueError, Unconfirmed):
                text += ". Only the name on the Home screen was not updated"
        return text

    def result(self, _=None):
        if not (self.change and self.change.get("can_check")):
            raise ValueError("There is nothing to check")
        self.paired()
        self.begin("result", self.do_result, "Asking what happened. Nothing is changed")

    def do_result(self):
        name = control.NAMES[self.change["step"]]
        try:
            status = self.link().result(self.change)["status"]
        except Unconfirmed as error:
            raise Stop(f"{error}. Look at {name} on the machine") from None
        if status in ("verified", "unchanged"):
            wanted = control.show(self.change["step"], self.change["target"])
            text = f"The machine confirms {name} at {wanted}."
            left = self.change["total"] - self.change["completed"] - 1
            text += " Later steps were not sent." if left else ""
            self.note(text=text)
            return text
        if status in ("pending", "busy"):
            raise Stop("The machine is still working on it. Check again in a minute")
        raise Stop(f"The machine can't say. Look at {name} on the machine itself")

    def checked(self, _=None):
        with self.lock:
            if self.job and self.job["running"]:
                raise ValueError("The machine is busy with another task")
            self.forget()
            self.job = None


class Services:
    """What the setup steps need from the App."""

    def __init__(self, tasks, host):
        self.tasks, self.host = tasks, host
        self.progress = tasks.say

    def backup(self, boot):
        write_bytes(self.tasks.backup, boot)
        if self.tasks.backup.read_bytes() != boot:
            raise Stop(f"The backup could not be saved. {setup.NOTHING}")

    def verify(self, auth):
        self.tasks.verify(self.host, auth, 15)

    def save(self, auth):
        self.tasks.save(self.host, auth)
