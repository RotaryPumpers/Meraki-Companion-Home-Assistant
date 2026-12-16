"""What the machine is doing, worked out from its readings. Never sends anything.

The rules follow Meraki Companion for Android so that both agree on what counts
as a shot, a grind, a group flush, a backflush, steam or hot water.
"""

import statistics
from dataclasses import dataclass
from datetime import datetime, timezone

GAP_LIMIT = 3.5
TARE_LIMIT = 1.5
BREW_LIMIT = 180


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def signed(value):
    return value - 65536 if value >= 32768 else value


@dataclass(frozen=True)
class Sample:
    ns: int
    utc: str
    r: list
    preferences: list
    active: bool

    @property
    def t(self):
        return self.ns / 1e9

    @property
    def weight(self):
        return signed(self.r[39]) / 10

    @property
    def grinding(self):
        return bool(self.r[33] & 0x40)

    @property
    def dose(self):
        return signed(self.r[38]) / 10

    @property
    def steaming(self):
        return self.r[24] == 1 or bool(self.r[33] & 0x4000)

    @property
    def tank_missing(self):
        return bool(self.r[36] & 0x8000)

    @property
    def water_low(self):
        return bool(self.r[36] & 1)

    @property
    def no_flow(self):
        return bool(self.r[35] & 0x8000)


class Cleaning:
    """Tells pump pauses inside a cleaning program from idle time between programs."""

    def __init__(self):
        self.last = None
        self.reset()

    def reset(self):
        self.program = self.pulse = self.pause = False
        self.pulses = 0
        self.idle_since = None

    def accept(self, s):
        """True once, when a program has just finished."""
        r, t = s.r, s.t
        if self.last is not None and (t <= self.last or t - self.last > 3):
            self.reset()
        self.last = t
        ended = self.program and self.idle_since is not None and t - self.idle_since >= 3
        if ended:
            self.reset()
        if not s.active and not r[20]:
            if self.idle_since is None:
                self.idle_since = t
            return ended
        self.idle_since = None
        pumping = r[33] == 0x1307 and r[52] >= 900
        if pumping and not self.pulse and (self.pulses == 0 or self.pause):
            self.pulses += 1
            self.pause = False
        if r[33] in (0x1101, 0x3101):
            self.pause = True
        self.pulse = pumping
        self.program = self.program or bool(r[20]) or self.pulses >= 4
        return ended


class Grinds:
    """Grinder motor edges plus the settled dose from the grinder scale."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = self.active = self.last = None
        self.reported = False
        self.tail = []

    def accept(self, s):
        """Returns a finished grind once its dose has settled."""
        p = self.previous
        if p and not 0 < s.t - p.t <= GAP_LIMIT:
            self.reset()
            p = None
        done = None
        if s.grinding and p and not p.grinding:
            self.active = dict(
                start_utc=s.utc,
                start_bounds=[p.t, s.t],
                dose_setting_g=s.r[4] / 10,
                grind_setting=signed(s.r[37]),
                cup_movement_detected=False,
            )
            self.last, self.reported, self.tail = None, False, []
        if not s.grinding and p and p.grinding and self.active:
            g, self.active = self.active, None
            g["stop_bounds"] = [p.t, s.t]
            (a, b), (c, d) = g["start_bounds"], g["stop_bounds"]
            g["duration_estimate_s"] = (c + d - a - b) / 2
            g["duration_bounds_s"] = [max(0, c - b), d - a]
            self.last, self.tail = g, []
        g = self.last
        if g and not s.grinding and not self.reported:
            since = s.t - g["stop_bounds"][1]
            if s.dose < 0 or (p and s.dose < p.dose - 2):
                g["cup_movement_detected"] = True
            if not g["cup_movement_detected"] and since <= GAP_LIMIT:
                self.tail = [x for x in [*self.tail, s] if s.t - x.t <= 2.5]
                doses = [x.dose for x in self.tail]
                if len(doses) >= 2 and s.t - self.tail[0].t >= 0.8 and max(doses) - min(doses) <= 0.2001:
                    g["settled_dose_g"] = round((min(doses) + max(doses)) / 2, 2)
            if since >= GAP_LIMIT or s.active:
                self.reported, done = True, g
        self.previous = s
        return done

    def elapsed(self, s):
        if self.active:
            return s.t - sum(self.active["start_bounds"]) / 2
        return self.last["duration_estimate_s"] if self.last else None

    def before(self, t):
        """The grind that belongs to a brew starting now."""
        g = self.last
        return g if g and 0 <= t - g["stop_bounds"][1] <= 300 else None


class Pours:
    """Steam and hot water sessions whose start and stop were both seen."""

    def __init__(self):
        self.kind = None
        self.last = self.started = self.fault = None
        self.missing = False
        self.start = self.rate = self.volume = 0

    def accept(self, s):
        state = s.r[33]
        kind = "shot" if s.active else "hot_water" if state == 779 else ""
        if not kind and state & 0x4020 == 0x4020:
            kind = "steam"
        dt = None if self.last is None else s.t - self.last
        continuous = dt is not None and 0 < dt <= 0.85
        if not continuous:
            self.started = self.fault = None
        if (
            self.started
            and s.tank_missing
            and not self.missing
            and not self.fault
            and self.kind in ("shot", "hot_water")
        ):
            self.fault = dict(
                kind="tank_removed",
                activity=self.kind,
                utc=s.utc,
                duration_s=s.t - self.start,
                amount_g=s.weight,
            )
        self.missing = s.tank_missing
        if self.started:
            self.volume += dt * self.rate
        events = []
        if kind != self.kind:
            if self.started:
                if self.kind != "shot":
                    event = dict(kind=self.kind, utc=self.started, duration_s=s.t - self.start)
                    if self.kind == "hot_water":
                        event["ml"] = self.volume
                        if self.fault:
                            event["interrupted"] = True
                    events.append(event)
                if self.fault:
                    events.append(self.fault)
            self.started = s.utc if continuous and kind else None
            self.start, self.volume, self.fault = s.t, 0, None
        self.kind, self.last, self.rate = kind, s.t, s.r[52] / 100
        return events


class Heat:
    """Warm-up trace from power-on until the machine reports both boilers ready."""

    def __init__(self, saved=None):
        saved = saved or {}
        self.points = [list(p) for p in saved.get("points", [])]
        self.utc = saved.get("utc")
        self.origin = saved.get("origin", 0)
        self.ready = bool(self.utc) or saved.get("ready", False)
        self.asleep = saved.get("asleep", False)
        self.boot = saved.get("boot_ms")
        self.last = self.origin + self.points[-1][0] if self.points else None

    def saved(self):
        data = dict(points=self.points, ready=self.ready, origin=self.origin, asleep=self.asleep)
        if self.utc:
            data["utc"] = self.utc
        if self.boot is not None:
            data["boot_ms"] = self.boot
        return data

    def accept(self, s):
        """True when the stored trace changed."""
        wall = datetime.fromisoformat(s.utc).timestamp()
        boot = round((wall - s.t) * 1000)
        reboot = (self.last is not None and s.t < self.last) or (
            self.boot is not None and boot > self.boot + 10_000
        )
        hot = s.r[62] >= 100 and s.r[63] >= 100
        sleeping = s.r[1] == 1
        waking = self.asleep and not sleeping
        gap = self.last is not None and s.t - self.last > 3
        self.last, self.boot = s.t, boot
        interrupted = reboot and hot and bool(self.points) and not self.utc
        if interrupted:
            self.ready = True
        if sleeping:
            if self.asleep:
                return False
            self.asleep = True
            return bool(self.points)
        self.asleep = False
        if (reboot or waking) and not hot:
            self.points, self.ready, self.utc = [], False, None
            self.origin = s.t if waking and not reboot else 0
            gap = False
        if self.ready:
            return interrupted
        if not self.points and hot:
            self.ready = True
            return False
        elapsed = s.t - self.origin
        if self.points and not gap and not hot and elapsed - self.points[-1][0] < 2:
            return False
        self.points.append([elapsed, s.r[41] / 10, s.r[42] / 10, s.r[47] / 10, int(gap)])
        if hot:
            self.ready, self.utc = True, s.utc
        return True


class Brew:
    """One shot from the first active reading until the final drips settle."""

    def __init__(self, previous, s, grind):
        self.first = s
        self.start_bounds = [previous.t, s.t]
        self.stop_bounds = None
        self.grind = grind
        self.samples = []
        self.taring = s.weight > 5
        self.errors = {s.r[34]} - {0}
        self.no_flow = s.no_flow
        self.tank_removed = False
        self.gaps = []
        self.settling = []
        self.stop_weight = self.stop_elapsed = None
        self.pump = [s.r[52]]
        self.volume = 0
        self.flush = True
        self.last = s

    def add(self, s):
        dt = s.t - self.last.t
        if dt > GAP_LIMIT:
            self.gaps.append([self.last.t, s.t])
            self.flush = False
        if self.stop_bounds is None:
            self.volume += dt * self.last.r[52] / 100
            if s.active:
                self.pump.append(s.r[52])
                self.flush = self.flush and bool(s.r[33] & 0x200) and not s.grinding
            if s.tank_missing and not self.last.tank_missing:
                self.tank_removed = True
            self.no_flow = self.no_flow or s.no_flow
        self.errors |= {s.r[34]} - {0}
        self.last = s

    def observe(self, s):
        elapsed = s.t - self.first.t
        if self.taring and s.active and elapsed <= TARE_LIMIT and not -2 <= s.weight <= 1:
            return
        self.taring = False
        self.samples.append([round(elapsed, 3), s.weight, s.r[41] / 10, s.r[42] / 10])

    @property
    def is_flush(self):
        seconds = self.stop_bounds[1] - self.first.t
        return self.flush and seconds >= 2 and statistics.median(self.pump) > 1000

    @property
    def duration(self):
        (a, b), (c, d) = self.start_bounds, self.stop_bounds
        return (c + d - a - b) / 2

    def settled(self, s, window, cap):
        self.settling = [x for x in [*self.settling, (s.t, s.weight)]]
        while len(self.settling) > 1 and self.settling[1][0] <= s.t - window:
            self.settling.pop(0)
        weights = [w for _, w in self.settling]
        steady = s.t - self.settling[0][0] >= window and round(max(weights) - min(weights), 4) < 0.2
        return steady or s.t - self.stop_bounds[1] >= cap


class Monitor:
    """Feeds each reading to the detectors and reports through a sink object."""

    def __init__(self, sink, *, settle_seconds=3, settle_cap=15):
        self.sink, self.window, self.cap = sink, settle_seconds, settle_cap
        self.cleaning, self.grinds, self.pours = Cleaning(), Grinds(), Pours()
        self.previous = self.brew = None
        self.idle = False
        self.last_grind = float("-inf")
        self.no_flow = None
        self.phase = "waiting"

    def drop(self, reason):
        brew, self.brew = self.brew, None
        self.sink.dropped(brew, reason)

    def finish(self):
        brew, self.brew = self.brew, None
        if brew.samples and brew.samples[-1][1] >= 2:
            self.sink.finished(brew)
        else:
            self.sink.dropped(brew, "Less than 2 g in the cup, so no shot was saved")

    def accept(self, s):
        p = self.previous
        if self.cleaning.accept(s):
            self.sink.care(dict(kind="backflush", cycles=1, utc=s.utc))
        for event in self.pours.accept(s):
            self.sink.care(event)
        if s.no_flow and self.no_flow is False:
            self.sink.care(dict(kind="no_water_flow", utc=s.utc))
        self.no_flow = s.no_flow
        cleaning = bool(s.r[20]) or (s.active and self.cleaning.program)
        if s.grinding:
            self.last_grind = s.t
        if cleaning:
            if self.brew:
                self.drop("Cleaning program, so no shot was saved")
            self.grinds.reset()
            self.idle = False
        else:
            ground = self.grinds.accept(s)
            if ground:
                self.sink.ground(ground)
            self.shot(p, s)
        if not s.active and not cleaning:
            self.idle = True
        self.previous = s
        self.phase = self.describe(s, cleaning)

    def shot(self, p, s):
        brew = self.brew
        if brew and brew.stop_bounds and s.active:
            # The next brew began before the last drips settled. Keep what was measured.
            self.finish()
            brew = None
        if brew is None:
            if s.active and p and not p.active and self.idle and 0 < s.t - p.t <= GAP_LIMIT:
                brew = self.brew = Brew(p, s, self.grinds.before(s.t))
                brew.flush = s.t - self.last_grind > 120
                self.sink.started(brew)
                brew.observe(s)
            return
        brew.add(s)
        if s.active and s.t - brew.first.t > BREW_LIMIT:
            self.drop("Brewing ran past three minutes, so no shot was saved")
            self.idle = False
            return
        if not s.active and brew.stop_bounds is None:
            brew.stop_bounds = [p.t, s.t]
            if brew.is_flush:
                event = dict(
                    kind="group_flush",
                    utc=brew.first.utc,
                    duration_s=s.t - brew.first.t,
                    ml=brew.volume,
                )
                self.sink.care(event)
                self.drop("Group flush, so no shot was saved")
                return
            brew.observe(s)
            brew.stop_weight, brew.stop_elapsed = s.weight, brew.samples[-1][0]
            if brew.duration >= 15:
                # That grind is used up. It must not be attached to the next brew too.
                self.grinds.last = None
        else:
            brew.observe(s)
        if brew.stop_bounds and brew.settled(s, self.window, self.cap):
            self.finish()

    def describe(self, s, cleaning):
        if cleaning:
            return "cleaning"
        if s.grinding:
            return "grinding"
        if self.brew:
            if self.brew.stop_bounds:
                return "settling"
            return "taring" if self.brew.taring else "brewing"
        if s.active:
            return "busy"
        if s.steaming:
            return "steaming"
        if s.r[33] == 779:
            return "hot_water"
        if self.grinds.before(s.t):
            return "ground"
        return "ready"
