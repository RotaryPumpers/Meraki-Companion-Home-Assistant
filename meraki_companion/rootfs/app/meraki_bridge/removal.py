"""Build 145 service-return staging and resumable two-boot removal."""

import hashlib
import re
import time
import uuid
from contextlib import ExitStack

from . import setup
from .diagnostics import log_failure, safe_stop, tool_json
from .library import read, write
from .recovery import Receiver, listener, verify_archive
from .shell import Stop

TOOL = "/tmp/rp-service-return-armv7"
VERSION = "0.4.6-service-return-beta52-r7"
SIZE = 7471264
SHA = "76392298f62ccc7024f95bd62d62e75938b5afeedc3ac0ab33d498c4c99ff168"
APPROVED = {
    SHA,
    "89441c6c770b36b66eff5a757e5e92b76fb1590c4d78e749f0e9ce56edf115a6",
    "0279b8401fc5c6680860702be55953715eb553a111f8589afecdf535c2fef22d",
    "1a5b7451737675af1ae8195ff4f19b26d219a0d3869e122b4e2b86c85346e03b",
    "4204d1ade8e8c2970402bff7908928284ae0b0ffe2ab56deebbe6db0e91530eb",
    "05beae61d40173045e02f6d3fba6e3c433deaad62c5f8c183d056188fd7ec233",
}
STAMP = re.compile(r"([0-9a-f]{2}(?::[0-9a-f]{2}){5})\s+([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})")
BOOT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def checked(answer, action):
    if not (
        answer.get("type") == "service_return_result"
        and answer.get("version") == VERSION
        and answer.get("action") == action
        and answer.get("status") == "verified"
        and answer.get("factory_reset_performed") is False
        and answer.get("restart_required") is (action in ("prepare", "finish"))
    ):
        raise Stop("Machine did not verify removal step: " + action)


class IdentityError(Stop):
    """An answered machine has the wrong or invalid identity; never retry it."""


class Store:
    def __init__(self, directory):
        self.file, self.backups = directory / "removal-progress.json", directory / "machine-recovery"

    def load(self):
        try:
            state = read(self.file, None)
        except (ValueError, OSError):
            raise Stop(
                "Saved removal progress could not be read. Keep your backups; no files were changed"
            ) from None
        if state is not None:
            if not isinstance(state, dict) or not isinstance(state.get("backup"), dict):
                raise Stop("Saved removal progress is invalid. Keep your backups; no files were changed")
            receipt = state["backup"]
            if not isinstance(receipt.get("file"), str) or not isinstance(receipt.get("sha256"), str):
                raise Stop("Saved backup receipt is invalid")
            if not re.fullmatch(r"removal-[0-9a-f-]{36}\.tar\.gz", receipt["file"]):
                raise Stop("Saved backup receipt is invalid")
            path = self.backups / receipt["file"]
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != receipt["sha256"]:
                raise Stop("Private backup is missing or changed")
            verify_archive(path)
        return state

    def save(self, state):
        write(self.file, state)

    def clear(self):
        self.file.unlink(missing_ok=True)


class Workflow:
    def __init__(self, store, factory, say, delay=None, attempts=60, complete=None):
        self.store, self.factory, self.say = store, factory, say
        self.delay, self.attempts = delay or (lambda: time.sleep(5)), attempts
        self.complete = complete or (lambda clean: None)

    def identity(self, machine, state=None):
        match = STAMP.fullmatch(machine.stamp().strip())
        if not match:
            raise IdentityError("Hardware or boot identity unavailable")
        hardware, boot = match.groups()
        if state and state["hardware"] != hardware:
            raise IdentityError("A different machine answered. Removal stopped")
        return hardware, boot

    def wait(self, host, state, baseline, second):
        deadline = time.monotonic() + 300
        for n in range(self.attempts):
            if time.monotonic() >= deadline:
                break
            try:
                with self.factory(host, state["clean"]) as machine:
                    _, boot = self.identity(machine, state)
                if boot != baseline:
                    if second:
                        self.say(
                            "Restart already done. Verifying stock."
                            if n == 0
                            else "Restart detected. Verifying stock."
                        )
                    return boot
            except IdentityError:
                raise
            except (OSError, Stop):
                pass
            if not n or n % 6 == 0:
                self.say(
                    ("Turn the Meraki off and on once more. " if second else "Turn the Meraki off and on. ")
                    + "Waiting for its new boot. No automatic restart."
                )
            self.delay()
        raise Stop(
            "Restart could not be confirmed. Reopen Remove Companion to resume; no files were changed by this check"
        )

    def run(self, host, clean=False):
        state = self.store.load()
        if state and (state.get("clean", False) != clean or state["host"] != host):
            raise Stop("Saved removal belongs to a different address or mode. Resume the original choice")
        if state is None:
            self.say("Checking machine and clearing any abandoned removal receipt")
            with self.factory(host, clean) as machine:
                hardware, boot = self.identity(machine)
                checked(machine.action("clear-abandoned"), "clear-abandoned")
                plan = machine.action("plan")
                if (
                    plan.get("type") != "service_return_plan"
                    or plan.get("version") != VERSION
                    or plan.get("phase") != "not_prepared"
                ):
                    raise Stop("Existing removal requires its saved Home Assistant record")
                self.say("Saving and verifying the private recovery backup")
                receipt = machine.backup()
                state = dict(
                    host=host, hardware=hardware, boot=boot, phase="preparing", backup=receipt, clean=clean
                )
                self.store.save(state)
                self.say("Selecting original Meraki startup")
                checked(machine.action("prepare"), "prepare")
                state["phase"] = "restart1"
                self.store.save(state)
        state.setdefault("clean", False)
        while True:
            phase = state["phase"]
            if phase == "preparing":
                with self.factory(host, clean) as machine:
                    self.identity(machine, state)
                    p = machine.action("plan").get("phase")
                    if p in ("not_prepared", "intent"):
                        checked(machine.action("prepare"), "prepare")
                    elif p != "prepared":
                        raise Stop("Unrecognized removal phase")
                state["phase"] = "restart1"
                self.store.save(state)
            elif phase in ("restart1", "restart2"):
                first = phase == "restart1"
                if not first and "finishBoot" not in state:
                    with self.factory(host, clean) as machine:
                        _, state["finishBoot"] = self.identity(machine, state)
                    self.store.save(state)
                baseline = state["boot"] if first else state["finishBoot"]
                if not BOOT.fullmatch(baseline):
                    raise Stop("Saved cleanup boot identity is invalid")
                boot = self.wait(host, state, baseline, not first)
                state.update(boot=boot, phase="finishing" if first else "verifying")
                self.store.save(state)
            elif phase == "finishing":
                self.say("Removing verified inactive Companion files")
                with self.factory(host, clean) as machine:
                    _, boot = self.identity(machine, state)
                    if machine.action("plan").get("phase") != "not_prepared":
                        checked(machine.action("finish"), "finish")
                    state.update(finishBoot=boot, phase="restart2")
                    self.store.save(state)
            elif phase == "verifying":
                self.say("Verifying stock startup and no active Companion files or processes")
                with self.factory(host, clean) as machine:
                    self.identity(machine, state)
                    checked(machine.action("verify"), "verify")
                self.complete(clean)
                self.store.clear()
                return
            else:
                raise Stop("Unrecognized saved removal phase")


class Tool:
    def __init__(self, shell, url):
        self.shell, self.url, self.owned = shell, url, set()

    def inspect(self, path):
        out = self.shell.run(
            f"if [ -L {path} ]; then echo RP_TOOL_UNSAFE; elif [ -f {path} ]; then if h=$(sha256sum < {path}); then printf 'RP_TOOL_SHA=%s\\n' \"${{h%% *}}\"; else echo RP_TOOL_HASH_FAILED; fi; elif [ -e {path} ]; then echo RP_TOOL_UNSAFE; else echo RP_TOOL_ABSENT; fi"
        )
        if out == "RP_TOOL_ABSENT":
            return None
        if not re.fullmatch(r"RP_TOOL_SHA=[0-9a-f]{64}", out):
            raise Stop("Cannot verify temporary utility identity")
        return out[12:]

    @staticmethod
    def guard(path, sha):
        if sha is None:
            return f"[ ! -L {path} ] && [ ! -e {path} ]"
        return f'[ ! -L {path} ] && [ -f {path} ] && {{ h=$(sha256sum < {path}) && [ "${{h%% *}}" = "{sha}" ]; }}'

    @staticmethod
    def not_running():
        return (
            '{ command -v readlink >/dev/null 2>&1 && { busy=0; for e in /proc/[0-9]*/exe; do [ "$(readlink "$e" 2>/dev/null)" = "'
            + TOOL
            + '" ] && busy=1; done; [ "$busy" = 0 ]; }; }'
        )

    def self_test(self, path):
        out = self.shell.run(path + " --self-test 2>&1")
        if not re.fullmatch(
            "RP_SERVICE_RETURN_SELF_TEST_OK version="
            + re.escape(VERSION)
            + " device_access=no catalog_paths=[0-9]+",
            out,
        ):
            raise Stop("Removal utility self-test failed")

    def stage(self):
        old = self.inspect(TOOL)
        if old is not None:
            if old not in APPROVED:
                raise Stop("An unrecognized temporary utility was retained")
            if self.shell.run("if " + self.not_running() + "; then echo OK; else echo BUSY; fi") != "OK":
                raise Stop("A removal utility is already running; wait for it to finish")
            self.owned.add(old)
            if old == SHA:
                self.self_test(TOOL)
                return
        directory = TOOL + "-stage-" + str(uuid.uuid4())
        temp = directory + "/tool"
        if self.shell.run(f"mkdir -m 700 {directory} && echo OK") != "OK":
            raise Stop("Cannot create temporary staging folder")
        try:
            setup.fetch(self.shell, temp, self.url, SIZE, SHA, "Removal utility")
            if self.inspect(temp) != SHA:
                raise Stop("Removal utility checksum failed")
            if self.shell.run(f"chmod 700 {temp} && echo OK") != "OK":
                raise Stop("Cannot prepare removal utility")
            self.self_test(temp)
            self.owned.add(SHA)
            if (
                self.shell.run(
                    "if "
                    + self.guard(temp, SHA)
                    + " && "
                    + self.guard(TOOL, old)
                    + " && "
                    + self.not_running()
                    + f"; then mv -f {temp} {TOOL} && echo OK; else echo CHANGED; fi"
                )
                != "OK"
                or self.inspect(TOOL) != SHA
            ):
                raise Stop("Temporary utility changed during replacement; retained")
        finally:
            self.shell.run(
                f"if [ ! -L {directory} ] && [ -d {directory} ]; then rm -f {temp}; rmdir {directory}; fi"
            )

    def close(self):
        for sha in self.owned:
            try:
                self.shell.run(
                    "if " + self.guard(TOOL, sha) + " && " + self.not_running() + f"; then rm -f {TOOL}; fi"
                )
            except (OSError, Stop):
                pass


class Machine:
    def __init__(self, tasks, host, clean):
        tasks.same_network(host)
        self.tasks, self.host, self.clean = tasks, host, clean
        self.shell = tasks.open_shell(host)
        self.shell.command_timeout = 180
        self.tool = None
        self.lender = None
        self.backup_url = None
        self.listeners = ExitStack()
        self.base = None
        self.receiver = None
        try:
            if self.shell.run("id -u", timeout=10) != "0":
                raise Stop("Removal requires the Meraki root shell. No files were staged")
        except Exception:
            self.shell.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            if self.tool:
                self.tool.close()
        finally:
            try:
                self.shell.close()
            finally:
                self.listeners.__exit__(*_)

    def stamp(self):
        return self.shell.run(
            "cat /sys/class/net/wlan0/address\ncat /proc/sys/kernel/random/boot_id", timeout=10
        )

    def stage(self):
        if self.tool:
            return
        text = self.shell.run("cat /proc/meminfo")
        values = {
            m.group(1): int(m.group(2))
            for m in re.finditer(r"^(MemAvailable|MemFree|Buffers):\s+(\d+)", text, re.M)
        }
        if values.get("MemAvailable", values.get("MemFree", 0) + values.get("Buffers", 0)) < 20480:
            raise Stop("Not enough free memory for removal. Restart normally and resume")
        mine, port = self.tasks.network()
        if not port:
            raise Stop("Turn on setup port 8097 in the App Configuration")
        backup_port = self.tasks.backup_public_port()
        if backup_port is None:
            raise Stop("Turn on private backup port 8096 in the App Configuration")
        self.receiver = Receiver(self.tasks.removal_store.backups)
        self.backup_url = self.listeners.enter_context(
            listener(self.receiver, mine.ip, self.tasks.backup_port, self.host, public=backup_port)
        )
        self.lender = setup.files(
            None,
            None,
            mine.ip,
            self.tasks.serve_port,
            public=port,
            peer=self.host,
            removal=self.tasks.shelf.service_return,
        )
        self.base = self.listeners.enter_context(self.lender)
        self.tool = Tool(self.shell, self.base + "/service-return")
        self.tool.stage()

    def action(self, action):
        if action not in ("clear-abandoned", "plan", "prepare", "finish", "verify"):
            raise ValueError("Invalid removal action")
        self.stage()
        retention = " --keep-recovery" if not self.clean or action == "clear-abandoned" else ""
        out = ""
        try:
            out = self.shell.run(
                TOOL
                + retention
                + " --action "
                + action
                + (" --remove-tool" if action == "verify" else "")
                + " 2>&1"
            )
            if "RP_SERVICE_RETURN_STOP " in out:
                raise Stop(safe_stop(out))
            return tool_json(out)
        except (ValueError, OSError, Stop):
            log_failure(
                "Remove " + action,
                out or getattr(self.shell, "last_output", ""),
                self.receiver.failure_details() if self.receiver else "",
            )
            raise Stop(safe_stop(out)) from None

    def backup(self):
        self.stage()
        r, out = self.receiver, ""
        try:
            out = self.shell.run(
                TOOL
                + " --keep-recovery --action backup --backup-url "
                + self.backup_url
                + " --backup-pin "
                + r.pin
                + " --backup-token "
                + r.token
                + " --backup-key "
                + r.public
                + " 2>&1"
            )
            if "RP_SERVICE_RETURN_STOP " in out:
                raise Stop("Machine backup stopped: " + safe_stop(out))
            try:
                answer = tool_json(out)
                if answer.get("status") != "verified" or answer.get("action") != "backup":
                    raise ValueError("No verified backup action")
            except ValueError:
                raise Stop(r.failure_details() + " " + safe_stop(out)) from None
            return r.verified(out)
        except (ValueError, OSError, Stop) as error:
            log_failure(
                "Remove backup",
                out or getattr(self.shell, "last_output", ""),
                r.failure_details(),
                secrets=(r.token, r.pin, r.public),
            )
            if isinstance(error, Stop):
                raise
            raise Stop(r.failure_details()) from None
