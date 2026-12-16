"""Care log, usage totals and the last warm-up. A local ledger in Companion's format."""

import copy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .library import number, read, text, write
from .monitor import Heat, now

WATERS = (
    "tap filtered ro_minerals ro_plain distilled_minerals distilled_plain"
    " softened_tap bottled_spring ro distilled"
).split()
KINDS = ("backflush descale water tank_refill no_water_flow tank_removed group_flush steam hot_water").split()


def instant(value):
    """Companion writes times as ...Z or with an offset such as +00:00. Both are fine."""
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Invalid time")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("Invalid time")
    return moment


def keep_valid(rows, check):
    """One unreadable entry must not stop the rest. Returns (good entries, number left out)."""
    good = []
    for row in rows:
        try:
            check(row)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        good.append(row)
    return good, len(rows) - len(good)


def check_care(value):
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("Unsupported care log")
    events = value["events"]
    if not isinstance(events, list) or len(events) > 100_000:
        raise ValueError("Invalid care log")
    for event in events:
        check_event(event)
    if len({event["id"] for event in events}) != len(events):
        raise ValueError("Invalid care log entry")
    check_profile(value["profile"])
    reminder = value["reminders"]["backflush"]
    number(reminder["days"], 1, 365, "reminder days")
    number(reminder["shots"], 1, 10_000, "reminder shots")
    if not isinstance(value["health"], list):
        raise ValueError("Invalid care log")
    return value


def check_event(event):
    instant(event["utc"])
    key, kind, source = event["id"], event["kind"], event.get("source", "manual")
    if not isinstance(key, str) or len(key) > 100 or kind not in KINDS:
        raise ValueError("Invalid care log entry")
    if not isinstance(source, str) or len(source) > 24:
        raise ValueError("Invalid care log entry")
    if kind == "backflush":
        cycles = event["cycles"]
        if type(cycles) is not int or cycles < 1 or (cycles > 2 and source != "auto"):
            raise ValueError("Invalid backflush entry")
    if kind == "water":
        if not 0 < number(event["amount_l"], 0, 100, "water amount"):
            raise ValueError("Check the water amount")
        text(event.get("product"), 80, "water additive")


def check_profile(data):
    if data.get("water") not in WATERS:
        raise ValueError("Choose a water type")
    profile = dict(water=data["water"], product=text(data.get("product"), 80, "water additive"))
    for key, high in (("hardness_ppm", 5000), ("hardness_dh", 280)):
        value = data.get(key)
        profile[key] = None if value is None else number(value, 0, high, "water hardness")
    return profile


def check_usage(value):
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("Unsupported totals")
    for key, low, high in (("brews", 1, 1), ("grinds", 5, 500)):
        for utc, amount in value[key].items():
            instant(utc)
            number(amount, low, high, "totals")
    previous = None
    for period in value.get("machine_periods", []):
        start, end = instant(period["start_utc"]), instant(period["end_utc"])
        if end < start or (previous and start != previous):
            raise ValueError("Invalid machine period")
        previous = end
    return value


def salvage_care(value):
    """Check an imported care log, leaving out single entries that cannot be read."""
    events, skipped = keep_valid(value["events"], check_event)
    unique = {event["id"]: event for event in events}
    care = dict(value, events=list(unique.values()))
    return check_care(care), skipped


def salvage_usage(value):
    value, skipped = copy.deepcopy(value), 0
    for key, low, high in (("brews", 1, 1), ("grinds", 5, 500)):

        def check(item, low=low, high=high):
            instant(item[0])
            number(item[1], low, high, "totals")

        good, lost = keep_valid(list(value[key].items()), check)
        value[key], skipped = dict(good), skipped + lost
    return check_usage(value), skipped


def check_heat(value):
    if not isinstance(value, dict) or not value.get("points"):
        raise ValueError("Invalid warm-up")
    for point in value["points"]:
        if len(point) != 5:
            raise ValueError("Invalid warm-up")
        for item in point:
            number(item, -1e9, 1e9, "warm-up")
    if value.get("utc"):
        instant(value["utc"])
    return value


def newer(a, b):
    return bool(a) and (not b or instant(a) > instant(b))


class Care:
    """The caller holds the App lock."""

    def __init__(self, directory):
        self.file = directory / "maintenance-v1.json"
        self.usage_file = directory / "usage-totals-v1.json"
        self.heat_file = directory / "heat-v1.json"
        self.state = check_care(read(self.file, None) or self.defaults())
        self.usage = check_usage(read(self.usage_file, dict(version=1, brews={}, grinds={})))
        self.heat = Heat(read(self.heat_file, None))

    @staticmethod
    def defaults():
        snooze = dict(enabled=True, snoozed_until=None)
        return dict(
            version=1,
            events=[],
            profile=dict(water="distilled_plain", product="", hardness_ppm=None, hardness_dh=None),
            reminders=dict(backflush=dict(days=30, shots=60, **snooze), descale=dict(snooze)),
            health=[],
        )

    def save(self, state):
        check_care(state)
        write(self.file, state)
        self.state = state

    def add(self, event, source="auto"):
        utc = event.get("utc") or now()
        event = dict(event, utc=utc, source=source, id=f"{utc}#{uuid4().hex[:8]}")
        self.save(dict(self.state, events=[*self.state["events"], event]))

    def action(self, data):
        kind = data.get("do")
        if kind == "backflush":
            self.add(dict(kind=kind, cycles=data["cycles"]), "manual")
        elif kind == "descale":
            self.add(dict(kind=kind), "manual")
        elif kind == "water":
            at = instant(data["utc"])
            today = datetime.now(timezone.utc)
            if not today - timedelta(days=3650) < at < today + timedelta(minutes=1):
                raise ValueError("Choose a date in the last ten years")
            water = check_profile(data)
            event = dict(kind=kind, amount_l=data["amount_l"], water=water["water"], product=water["product"])
            self.add(dict(event, utc=data["utc"]), "manual")
        elif kind == "profile":
            self.save(dict(self.state, profile=check_profile(data)))
        elif kind == "reminder":
            state = copy.deepcopy(self.state)
            state["reminders"]["backflush"].update(days=data["days"], shots=data["shots"])
            self.save(state)
        elif kind == "delete":
            kept = [
                e
                for e in self.state["events"]
                if e["id"] != data["id"] or e.get("source", "manual") != "manual"
            ]
            if len(kept) == len(self.state["events"]):
                raise ValueError("Only entries you added yourself can be deleted")
            self.save(dict(self.state, events=kept))
        else:
            raise ValueError("Unknown care action")

    def count(self, shot=None, grind=None):
        self.count_all([(shot, grind)])

    def count_all(self, pairs):
        """Totals live apart from the journal, so deleting a shot never changes them."""
        usage = copy.deepcopy(self.usage)
        for shot, grind in pairs:
            self.tally(usage, shot, grind)
        if usage != self.usage:
            self.save_usage(usage)

    def tally(self, usage, shot, grind):
        if shot and (shot.get("stop_elapsed") or 0) >= 15 and shot.get("start_utc"):
            usage["brews"][shot["start_utc"]] = 1
            self.label(usage, "brews", shot["start_utc"], shot.get("bag"))
        # Older phone recordings can hold a grind without a start time or a weight.
        grind = grind if isinstance(grind, dict) else {}
        began, dose = grind.get("start_utc"), grind.get("settled_dose_g")
        if began and type(dose) in (int, float) and 5 <= dose <= 500:
            try:
                instant(began)
            except ValueError:
                return
            usage["grinds"].setdefault(began, dose)
            self.label(usage, "grinds", began, (shot or {}).get("bag"))

    @staticmethod
    def label(usage, kind, key, bag):
        brand = bag.get("brand") if isinstance(bag, dict) else None
        if brand:
            usage.setdefault(f"{kind}_brands", {}).setdefault(key, brand)

    def save_usage(self, usage):
        check_usage(usage)
        write(self.usage_file, usage)
        self.usage = usage

    def warm(self, sample):
        if self.heat.accept(sample):
            write(self.heat_file, self.heat.saved())

    def merge(self, care=None, usage=None, heat=None):
        if care:
            state = copy.deepcopy(self.state)
            state.update({key: copy.deepcopy(care[key]) for key in ("profile", "reminders", "health")})
            known = {e["id"] for e in state["events"]}
            state["events"] += [e for e in care["events"] if e["id"] not in known]
            self.save(state)
        if usage:
            merged = copy.deepcopy(self.usage)
            for key in ("brews", "grinds"):
                merged[key] = {**usage[key], **merged[key]}
                for extra in (f"{key}_brands", f"{key}_brand_corrections"):
                    if extra in usage or extra in merged:
                        merged[extra] = {**usage.get(extra, {}), **merged.get(extra, {})}
                for utc, edit in merged.get(f"{key}_brand_corrections", {}).items():
                    merged.setdefault(f"{key}_brands", {})[utc] = edit["brand"]
            # Companion decides when a new machine starts. Keep whichever list is newer.
            if newer(usage.get("periods_updated_utc"), merged.get("periods_updated_utc")):
                for key in ("machine_periods", "undone_period_ends", "periods_updated_utc"):
                    merged.pop(key, None)
                    if key in usage:
                        merged[key] = usage[key]
            self.save_usage(merged)
        if heat and newer(heat.get("utc"), self.heat.utc):
            self.heat = Heat(heat)
            write(self.heat_file, self.heat.saved())

    def summary(self):
        periods = self.usage.get("machine_periods") or []
        since = instant(periods[-1]["end_utc"]) if periods else None
        current = {
            key: {u: v for u, v in self.usage[key].items() if since is None or instant(u) >= since}
            for key in ("brews", "grinds")
        }
        events = self.state["events"]

        def latest(kind):
            return max((e["utc"] for e in events if e["kind"] == kind), key=instant, default=None)

        backflush, descale = latest("backflush"), latest("descale")
        return dict(
            events=sorted(events, key=lambda e: instant(e["utc"]), reverse=True),
            profile=self.state["profile"],
            reminder=self.state["reminders"]["backflush"],
            shots_since_backflush=backflush
            and sum(instant(u) > instant(backflush) for u in current["brews"]),
            water_since_descale=descale
            and sum(
                e["amount_l"] for e in events if e["kind"] == "water" and instant(e["utc"]) > instant(descale)
            ),
            totals=dict(
                shots=len(current["brews"]),
                grinds=len(current["grinds"]),
                ground_g=sum(current["grinds"].values()),
                backflushes=sum(e["kind"] == "backflush" for e in events),
                descales=sum(e["kind"] == "descale" for e in events),
                water_l=sum(e["amount_l"] for e in events if e["kind"] == "water"),
                previous=[dict(shots=p["shots"], until=p["end_utc"]) for p in periods],
            ),
            heat=self.heat.saved(),
        )
