"""Saved shots. One private file each: raw readings first, a summary last."""

import hashlib
import json
import math
import os
import re
from datetime import datetime, timedelta

from .care import instant
from .flow import first_drip
from .library import bag_snapshot, clean_recipe, write_bytes

MAX_FILE = 8_000_000
SNAPSHOT_ONLY = ("record_background", "record_photo")
# Left behind on import: large screen pictures, and the machine identity in very old recordings.
NOT_IMPORTED = ("screen_capture", "device_identity")


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def valid_summary(summary):
    if not isinstance(summary, dict) or summary.get("type") != "summary":
        return False
    rows = summary.get("samples")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2000:
        return False
    previous = -1
    for row in rows:
        if not isinstance(row, list) or len(row) != 4 or not all(map(finite, row)) or row[0] <= previous:
            return False
        previous = row[0]
    for field in ("target", "stop_weight", "stop_elapsed", "settled_yield"):
        if summary.get(field) is not None and not finite(summary[field]):
            return False
    try:
        datetime.fromisoformat(summary["saved_at"])
    except (ValueError, KeyError, TypeError):
        return False
    return True


def snapshot(recipe):
    return recipe and {k: v for k, v in recipe.items() if k not in SNAPSHOT_ONLY}


def summarize(brew, recipe, bag, zone, saved_at):
    """The summary written after a recorded shot settles."""
    s = brew.first
    p = s.preferences
    summary = dict(
        type="summary",
        source="home_assistant",
        saved_at=saved_at,
        start_utc=s.utc,
        target=s.r[11] / 10 + 5,
        dose_target=s.r[4] / 10,
        yield_target=s.r[23] / 10,
        grind_setting=s.r[37] if s.r[37] < 32768 else s.r[37] - 65536,
        boiler_start=s.r[41] / 10,
        pre_infusion=dict(
            enabled=p[0],
            pressure_choice=int.from_bytes(p[1:5], "little"),
            duration_setting_s=int.from_bytes(p[5:9], "little"),
        ),
        samples=brew.samples,
        stop_weight=brew.stop_weight,
        stop_elapsed=round(brew.duration, 3),
        settled_yield=brew.samples[-1][1],
        start_bounds=brew.start_bounds,
        stop_bounds=brew.stop_bounds,
        gaps=brew.gaps,
        grind=brew.grind,
        errors=sorted(brew.errors),
        no_water_flow=brew.no_flow,
        tank_removed=brew.tank_removed,
        recipe=snapshot(recipe),
        bag=bag_snapshot(bag, s.utc, zone) if bag else None,
    )

    drip = first_drip(brew.samples, summary["stop_elapsed"])
    if drip is not None:
        summary["first_drip_s"] = drip
    return summary


def scrub(registers):
    """Registers 80 to 103 hold the machine's identity. They never leave this App."""
    return [0 if 80 <= i <= 103 else v for i, v in enumerate(registers)]


def read_companion(shot):
    """Check one shot from a phone backup. Returns (original without secrets, summary)."""
    if not isinstance(shot, dict):
        raise ValueError("Invalid shot")
    start_utc = shot["start_utc"]
    instant(start_utc)
    rows = shot["samples"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2000:
        raise ValueError("Invalid shot readings")
    clean = {k: v for k, v in shot.items() if k not in NOT_IMPORTED}
    clean["samples"] = []
    bounds = shot.get("start_bounds") or [rows[0]["uptime"]] * 2
    start, samples = bounds[1], []
    for row in rows:
        row = dict(row)
        registers = row.get("registers")
        if registers is not None:
            if len(registers) not in (72, 112) or any(
                type(v) is not int or not 0 <= v <= 65535 for v in registers
            ):
                raise ValueError("Invalid shot readings")
            row["registers"] = registers = scrub(registers)
        clean["samples"].append(row)
        if row["uptime"] >= start:
            heat = [registers[41] / 10, registers[42] / 10] if registers else [0, 0]
            samples.append([round(row["uptime"] - start, 3), row["weight_g"], *heat])
    recipe = shot.get("recipe")
    if recipe is not None:
        try:
            recipe = snapshot(clean_recipe(recipe))
        except (ValueError, KeyError, TypeError):
            recipe = None
    duration, settled = shot.get("duration_estimate_s"), shot.get("settled_yield_g")
    stop = shot.get("stop_bounds")
    before = [s[1] for s in samples if stop and s[0] <= stop[1] - start]
    grind = shot.get("grind_workflow") or None
    summary = dict(
        type="summary",
        source="phone",
        saved_at=start_utc,
        start_utc=start_utc,
        target=shot.get("brew_target_c"),
        dose_target=shot.get("dose_target_g"),
        yield_target=shot.get("yield_target_g"),
        grind_setting=shot.get("grind_setting"),
        samples=samples,
        stop_weight=before[-1] if before else None,
        stop_elapsed=duration,
        settled_yield=settled,
        grind=grind,
        no_water_flow=bool(shot.get("no_water_flow")),
        tank_removed=bool(shot.get("interrupted")),
        recipe=recipe,
        bag=shot.get("bag") if isinstance(shot.get("bag"), dict) else None,
        taste=shot.get("taste") if isinstance(shot.get("taste"), str) else None,
    )
    if not valid_summary(summary):
        raise ValueError("Invalid shot")
    notes = shot.get("notes") or ""
    review = dict(notes=notes[:8000] if isinstance(notes, str) else "", favourite=bool(shot.get("favourite")))
    return clean, summary, review


def to_companion(lines, summary):
    """Rebuild a phone-readable shot from the raw readings kept with it."""
    first = json.loads(lines[0])
    if first.get("type") == "companion":
        return first["shot"]
    if not summary.get("start_bounds"):
        return None
    start = summary["start_bounds"][1]
    began = instant(summary["start_utc"])
    from_t = start + summary["samples"][0][0] - 0.001
    samples = []
    for line in lines[1:]:
        row = json.loads(line)
        if row.get("type") != "sample" or row["uptime_ns"] / 1e9 < from_t:
            continue
        r, p = row["registers"], row["preferences"]
        t = row["uptime_ns"] / 1e9
        utc = (began + timedelta(seconds=t - start)).isoformat(timespec="milliseconds")
        samples.append(
            dict(
                received_utc=utc.replace("+00:00", "Z"),
                uptime=t,
                registers=scrub(r),
                preferences=dict(
                    enabled=p[0],
                    pressure_choice=int.from_bytes(p[1:5], "little"),
                    duration_setting_s=int.from_bytes(p[5:9], "little"),
                ),
                brew_active=int(r[22] == 1 or bool(r[33] & 0x1000)),
                weight_g=(r[39] if r[39] < 32768 else r[39] - 65536) / 10,
                flow_raw=r[52],
                p1_w=r[51] / 10,
                grind_setting=r[37],
                dose_target_g=r[4] / 10,
                yield_target_g=r[23] / 10,
                brew_target_c=r[11] / 10 + 5,
                water_low=bool(r[36] & 1),
                tank_missing=bool(r[36] & 0x8000),
                cleaning=r[20] != 0,
            )
        )
    if not samples:
        return None
    (a, b), (c, d) = summary["start_bounds"], summary["stop_bounds"]
    gaps = summary.get("gaps") or []
    shot = dict(
        start_utc=summary["start_utc"],
        source="Meraki Companion for Home Assistant",
        complete=not gaps,
        finished=True,
        capture_quality="gapped" if gaps else "complete",
        completion_reason="Final weight settled",
        sampling_gap_limit_s=3.5,
        sampling_gaps=[dict(before_uptime=x, after_uptime=y, duration_s=y - x) for x, y in gaps],
        dose_target_g=summary["dose_target"],
        yield_target_g=summary["yield_target"],
        brew_target_c=summary["target"],
        grind_setting=summary["grind_setting"],
        boiler_start_c=summary["boiler_start"],
        pre_infusion=summary["pre_infusion"],
        start_bounds=[a, b],
        stop_bounds=[c, d],
        duration_estimate_s=summary["stop_elapsed"],
        duration_bounds_s=[c - b, d - a],
        settled_yield_g=summary["settled_yield"],
        machine_e1_codes=summary["errors"],
        no_water_flow=summary["no_water_flow"],
        samples=samples,
    )
    if summary.get("tank_removed"):
        shot.update(interrupted=True, interruption_reason="tank_removed")
    for key, name in (("recipe", "recipe"), ("bag", "bag")):
        if summary.get(key):
            shot[name] = summary[key]
    if summary.get("grind"):
        shot["grind_workflow"] = dict(
            summary["grind"],
            source="motor_command_and_grinder_scale",
            association="preceding_grind_within_300_seconds",
        )
    return shot


class Journal:
    """The caller holds the App lock."""

    def __init__(self, directory):
        self.directory = directory
        self.shots = {}
        incomplete = directory / "incomplete"
        for path in directory.glob("*.partial"):
            incomplete.mkdir(mode=0o700, exist_ok=True)
            path.replace(incomplete / path.name)
        for path in directory.glob("shot-*.jsonl"):
            try:
                if path.stat().st_size > MAX_FILE:
                    continue
                line = b""
                with path.open("rb") as saved:
                    for line in saved:
                        pass
                summary = json.loads(line)
                if valid_summary(summary):
                    self.shots[path.name] = summary
            except (OSError, ValueError, KeyError, TypeError):
                continue

    @staticmethod
    def name(utc):
        stamp = re.sub(r"[^0-9T]", "", utc[:19]) + "Z"
        return f"shot-{stamp}-{hashlib.sha256(utc.encode()).hexdigest()[:8]}.jsonl"

    def order(self):
        def when(item):
            shot = item[1]
            return datetime.fromisoformat(shot.get("start_utc") or shot["saved_at"])

        return sorted(self.shots.items(), key=when, reverse=True)

    def path(self, key):
        return self.directory / key

    def image_path(self, key):
        return self.path(key).with_suffix(".png")

    def add_imported(self, clean, summary):
        """Returns the shot's key, and whether it is new here."""
        key = self.name(summary["start_utc"])
        began = instant(summary["start_utc"])
        for known, shot in self.shots.items():
            if shot.get("start_utc") and instant(shot["start_utc"]) == began:
                return known, False
        lines = (dict(type="companion", shot=clean), summary)
        data = b"".join(json.dumps(x, allow_nan=False).encode() + b"\n" for x in lines)
        if len(data) > MAX_FILE:
            raise ValueError("Shot too large")
        write_bytes(self.path(key), data)
        self.shots[key] = summary
        return key, True

    def delete(self, key):
        if key not in self.shots:
            raise ValueError("Shot unavailable")
        del self.shots[key]
        self.path(key).unlink(missing_ok=True)
        self.image_path(key).unlink(missing_ok=True)

    def export(self, reviews):
        shots = []
        for key, summary in reversed(self.order()):
            shot = to_companion(self.path(key).read_text().splitlines(), summary)
            if shot is None:
                continue
            review = reviews.get(key)
            if review:
                shot = dict(shot, notes=review.get("notes", ""), favourite=review.get("favourite", False))
                if review.get("taste") is not None:
                    shot["taste"] = review["taste"]
                if review.get("recipe"):
                    shot["recipe"] = snapshot(review["recipe"])
            shots.append(shot)
        return shots


def open_partial(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb")
