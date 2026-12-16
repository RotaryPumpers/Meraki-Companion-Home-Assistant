"""Puts a recipe on the machine, one setting at a time, the way the phone app does.

Each command is sent once. Every step must be confirmed by the machine before the next one
starts, and what was asked is written down first, so a lost answer is never guessed at."""

import json
import re
import time
import unicodedata
from uuid import uuid4

from .protocol import pinned, read_answer

PORT = 9444
EPOCH = re.compile(r"[0-9a-f]{32}")
STATUSES = {"verified", "unchanged", "incomplete", "rejected", "busy", "pending", "unknown"}
HOME_STATUSES = {
    "applied",
    "deferred",
    "unchanged",
    "standard",
    "error",
    "busy",
    "rejected",
    "pending",
    "unknown",
}
HOME_COLORS = {"standard", "steel_blue", "grey", "forest_green", "dark_purple"}
NAMES = {
    "set_temperature": "Temperature",
    "set_yield": "Yield",
    "set_dose": "Dose",
    "set_preinfusion": "Pre-infusion",
}
NEEDED = ("temperature", "yield", "dose", "recipe_return_home", "navigation_ready_guard")
PREINFUSION = ("pressure_bar", "duration_s", "pause_s")


class Unconfirmed(Exception):
    """The machine did not confirm a step. The message is written for people."""


def whole(value, low, high, message):
    if type(value) not in (int, float) or value != round(value) or not low <= value <= high:
        raise ValueError(message)
    return int(value)


def plan(recipe):
    """The exact targets, or a reason why the machine can't take this recipe."""
    dose = recipe["dose_g"] * 10
    if abs(dose - round(dose)) > 1e-7 or not 10 <= round(dose) <= 309:
        raise ValueError("The machine takes a dose from 1.0 to 30.9 g, in steps of 0.1 g")
    steps = [
        (
            "set_temperature",
            whole(recipe["brew_c"], 85, 96, "The machine takes a whole temperature from 85 to 96 °C"),
        ),
        ("set_yield", whole(recipe["yield_g"], 10, 99, "The machine takes a whole yield from 10 to 99 g")),
        ("set_dose", round(dose)),
    ]
    mode = recipe.get("preinfusion_mode", "keep")
    if mode != "keep":
        steps.append(("set_preinfusion", mode == "on"))
    return steps


def home_look(recipe):
    """The name and color the recipe shows on the machine's Home screen."""
    color = recipe.get("home_color") or "standard"
    if color not in HOME_COLORS:
        raise ValueError("Choose another Home color for this recipe")
    if color == "standard":
        return {"color": color, "name": ""}
    name = recipe.get("home_name")
    if not name:
        plain = unicodedata.normalize("NFD", recipe["name"])
        plain = "".join(c for c in plain if not unicodedata.category(c).startswith("M"))
        plain = re.sub(r"[^ -~]", "?", plain)
        name = plain if len(plain) <= 24 else plain[:21] + "..."
    if len(name) > 24 or re.search(r"[^ -~]", name):
        raise ValueError("Use letters, numbers and simple punctuation for the Home name")
    return {"color": color, "name": name}


def show(kind, target):
    if kind == "set_temperature":
        return f"{target} °C"
    if kind == "set_yield":
        return f"{target} g"
    if kind == "set_dose":
        return f"{target / 10:.1f} g"
    return "on" if target else "off"


REASONS = (
    ("Home -> grinder", "The grinder screen did not open. The dose was not set"),
    ("grinder -> dose selector", "The dose screen did not open. The dose was not set"),
    ("Brew -> Home", "The machine did not return to Home before setting the dose"),
    ("grinder -> Home", "The return to Home was not confirmed. Check the dose on the machine"),
    ("animation/button layout", "The machine's screen was not ready for the next step"),
    ("machine warning blocks", "A warning on the machine's screen blocked the next step"),
    ("navigation did not reach", "The right screen did not open. Check the machine"),
    ("Another", "The machine is busy with another settings change"),
)


def reason(answer):
    """Machine messages are matched, never shown as they are."""
    raw = answer.get("message") or ""
    for part, text in REASONS:
        if part in raw:
            return text
    return "The machine did not confirm this step"


def valid_preinfusion(state):
    if not isinstance(state, dict) or type(state.get("enabled")) is not bool:
        raise ValueError("The machine sent an unexpected answer")
    bar, seconds, pause = (state.get(key) for key in PREINFUSION)
    if (
        any(type(x) is not int for x in (bar, seconds, pause))
        or bar not in (3, 4)
        or not 1 <= seconds <= 60
        or not 0 <= pause <= 60
    ):
        raise ValueError("Unsupported pre-infusion settings")
    return state


def same_preinfusion(a, b):
    return all(a[key] == b[key] for key in PREINFUSION)


class Control:
    def __init__(self, host, auth, port=PORT, pause=0.9):
        self.host, self.auth, self.port, self.pause = host, auth, port, pause
        self.epoch = None

    def ask(self, kind, timeout, request=None, **fields):
        """One connection, one request. Without a kind, only reads what the machine can do."""
        with pinned(self.host, self.port, self.auth, timeout=timeout) as link:
            link.sendall(f"RP-TEMP/1 {self.auth['token']}\n".encode("ascii"))
            with link.makefile("rb") as stream:
                able = read_answer(stream)
                if (
                    able.get("type") != "capabilities"
                    or able.get("protocol") != "rp-temperature-v1"
                    or not EPOCH.fullmatch(str(able.get("epoch")))
                ):
                    raise ValueError("The machine sent an unexpected answer")
                if kind is None:
                    return able
                # Only a lookup of an earlier request may cross a restart of the machine's service.
                if kind != "get_result" and able["epoch"] != self.epoch:
                    raise Unconfirmed("The machine restarted during the change")
                request = request or str(uuid4())
                epoch = fields.pop("epoch", self.epoch)
                link.sendall(encode({"type": kind, "id": request, "epoch": epoch, **fields}))
                answer = read_answer(stream)
        allowed = HOME_STATUSES if "home" in kind else STATUSES
        if (
            answer.get("type") != "result"
            or answer.get("id") != request
            or answer.get("status") not in allowed
        ):
            raise ValueError("The machine sent an unexpected answer")
        return answer

    def capabilities(self, need_preinfusion=False):
        able = self.ask(None, 10)
        needed = NEEDED + (("preinfusion_navigation_home",) if need_preinfusion else ())
        if not all(able.get(key) is True for key in needed):
            raise Unconfirmed("This needs newer Companion software on the machine")
        self.epoch = able["epoch"]
        return able

    def preinfusion(self):
        """Reading may be repeated while the machine's own saved settings settle."""
        for attempt in range(4):
            answer = self.ask("get_preinfusion", 45)
            if answer["status"] in ("verified", "unchanged"):
                state = valid_preinfusion(answer.get("preinfusion"))
                if state.get("saved_match") is True:
                    return state
            elif answer["status"] not in ("incomplete", "busy"):
                break
            if attempt < 3:
                time.sleep(self.pause)
        raise Unconfirmed("The pre-infusion setting could not be read")

    def apply(self, recipe, journal, progress):
        """journal(**changes) must save to disk before it returns."""
        steps, look = plan(recipe), home_look(recipe)
        wanted = dict(steps)
        progress("Checking the machine")
        able = self.capabilities("set_preinfusion" in wanted)
        if look["color"] != "standard" and able.get("home_appearance") is not True:
            raise Unconfirmed("The Home color needs newer Companion software on the machine")
        expected = self.preinfusion() if "set_preinfusion" in wanted else None
        journal(epoch=self.epoch, total=len(steps), completed=0, step=None, request=None, expected=expected)
        for done, (kind, target) in enumerate(steps):
            progress(
                f"Step {done + 1} of {len(steps)}. {NAMES[kind]} {show(kind, target)}", done / len(steps)
            )
            if kind == "set_preinfusion":
                now = self.preinfusion()
                if not same_preinfusion(now, expected) or now["enabled"] != expected["enabled"]:
                    raise Unconfirmed("Pre-infusion was changed on the machine meanwhile")
                if now["enabled"] != target:
                    self.step(kind, target, journal, expected=expected)
            else:
                self.step(kind, target, journal, wanted=wanted)
            journal(completed=done + 1, step=None, request=None)
        return able, look

    def step(self, kind, target, journal, wanted=None, expected=None):
        request = str(uuid4())
        journal(step=kind, target=target, request=request)
        field = {"set_temperature": "celsius", "set_yield": "grams", "set_dose": "dose_raw"}.get(kind)
        if kind == "set_preinfusion":
            copy = {key: expected[key] for key in ("enabled", *PREINFUSION)}
            change = {"enabled": target, "expected": copy}
            answer = self.ask(kind, 45, request, preinfusion=change)
        else:
            extra = {"return_home": True} if kind == "set_dose" else {}
            timeout = 75 if kind == "set_temperature" else 195
            answer = self.ask(kind, timeout, request, **{field: target}, **extra)
        confirm(answer, kind, target, wanted, expected)

    def look(self, look):
        """Cosmetic, and only after the whole recipe is confirmed."""
        answer = self.ask("set_home", 45, home=look)
        return answer["status"] in ("applied", "deferred", "unchanged", "standard")

    def result(self, pending):
        """Asks what became of an earlier request. Sends no change."""
        answer = self.ask("get_result", 45, pending["request"], epoch=pending["epoch"])
        if answer["status"] in ("verified", "unchanged"):
            confirm(answer, pending["step"], pending["target"], None, pending.get("expected"))
        return answer


def encode(request):
    data = json.dumps(request, ensure_ascii=True).encode() + b"\n"
    if len(data) > 512:
        raise ValueError("That request is too long for the machine")
    return data


def confirm(answer, kind, target, wanted=None, expected=None):
    """Raises unless the machine reports exactly what was asked, with the rest untouched."""
    status = answer["status"]
    if status not in ("verified", "unchanged"):
        raise Unconfirmed(reason(answer))
    wrong = Unconfirmed("The machine reported something other than what was asked")
    if kind == "set_preinfusion":
        state = valid_preinfusion(answer.get("preinfusion"))
        if (
            state["enabled"] != target
            or not same_preinfusion(state, expected)
            or state.get("saved_match") is not True
            or state.get("settings_preserved") is not True
            or (status == "verified" and state.get("native_reply") is not True)
        ):
            raise wrong
        return
    celsius, grams, dose = answer.get("celsius"), answer.get("yield_raw"), answer.get("dose_raw")
    if any(type(x) is not int or x <= 0 for x in (grams, dose)):
        raise wrong
    if kind == "set_temperature" and celsius != target:
        raise wrong
    if kind == "set_yield" and (answer.get("grams") != target or grams != target * 10):
        raise wrong
    if kind == "set_dose" and (dose != target or answer.get("home_verified") is not True):
        raise wrong
    if wanted:
        # Earlier steps must still hold after this one.
        if celsius != wanted["set_temperature"]:
            raise wrong
        if kind != "set_temperature" and grams != wanted["set_yield"] * 10:
            raise wrong
