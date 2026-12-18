"""The App's one listener and everything it saves. Recording only ever reads the machine."""

import copy
import json
import logging
import math
import os
import secrets
import tempfile
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from . import __version__, backup
from .care import Care
from .flow import saved_cup_flow
from .journal import Journal, open_partial, snapshot, summarize, valid_summary
from .library import Library, read, write
from .monitor import Monitor, now
from .protocol import check_pairing, private_ipv4, secure_link
from .render import render_png

LOGGER = logging.getLogger(__name__)
UNPAIRED = "Not paired yet"
READY = "Ready to record"
BUSY = "Machine busy (is the phone app connected?) or pairing rejected"
UNAVAILABLE = "Connection busy or unavailable"
ACTIVE = {"grinding", "taring", "brewing", "settling", "steaming", "hot_water", "cleaning", "busy"}
# Companion's own labels, so that a backup reads the same on the phone.
TASTES = ("Sour", "Balanced", "Bitter", "Liked", "Sharp", "Harsh/dry", "Harsh")
START_LIMIT = 600
# Readings kept in memory so that a shot's file also holds the grind before it.
LEAD_IN = 360
SAFE_ERRORS = {
    "Meraki certificate does not match pairing",
    "Unsupported recorder or display version",
    "Recording sample arrived out of order",
    "Invalid recording timestamp",
    "Invalid recording sample",
    "Conflicting brew state or temperature",
    "Recording service closed the connection",
    "Recording service returned an unexpected response",
}
PHASES = {
    "waiting": "Waiting for a shot",
    "ready": "Waiting for a shot",
    "ground": "Ground and ready to brew",
    "grinding": "Grinding",
    "taring": "Waiting for the scale to zero",
    "brewing": "Brewing",
    "settling": "Settling",
    "steaming": "Steaming",
    "hot_water": "Hot water",
    "cleaning": "Cleaning program running",
    "busy": "Brew already underway. The next one will be recorded",
}


def live_flow(samples):
    return saved_cup_flow(samples, trailing=True)[-1] if samples else None


class Session:
    """One connection to the machine. Receives what the monitor sees."""

    def __init__(self, recorder):
        self.recorder = recorder
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.connection = None
        self.partial = self.file = None
        self.lead = deque(maxlen=LEAD_IN)
        self.metadata = b""
        self.started_brew = self.saved = False
        self.recipe = self.bag = None

    def attach(self, connection):
        with self.lock:
            self.connection = connection
            if self.cancelled.is_set():
                raise ConnectionAbortedError

    def disconnect(self):
        self.cancelled.set()
        with self.lock:
            if self.connection is not None:
                try:
                    self.connection.shutdown(2)
                except OSError:
                    pass

    def keep(self, line):
        self.lead.append(line)
        if self.file:
            self.file.write(line)
            self.file.flush()
            os.fsync(self.file.fileno())

    # Monitor callbacks, all on the listener thread.
    def started(self, brew):
        self.started_brew = True
        self.recorder.begin(self, brew)
        self.partial = self.recorder.directory / f"{secrets.token_hex(8)}.partial"
        self.file = open_partial(self.partial)
        self.file.write(self.metadata + b"".join(self.lead))

    def finished(self, brew):
        self.recorder.finish(self, brew)
        self.saved = True

    def dropped(self, brew, reason):
        self.close_file()
        self.partial.unlink(missing_ok=True)
        self.started_brew = False
        self.recorder.dropped(reason)

    def ground(self, grind):
        self.recorder.ground(grind)

    def care(self, event):
        self.recorder.log_care(event)

    def close_file(self):
        if self.file:
            self.file.close()
            self.file = None


class Recorder:
    def __init__(self, host, port, auth, directory, pairing_file=None):
        self.host, self.port, self.auth = host, port, auth
        # Set only when pairing may be changed from the dashboard.
        self.pairing_file = pairing_file
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not directory.is_dir() or directory.stat().st_mode & 0o077:
            raise ValueError("Shot folder must be owner-only")
        identity = directory / "instance-id"
        if not identity.exists():
            identity.write_text(secrets.token_hex(16))
            identity.chmod(0o600)
        self.instance_id = identity.read_text().strip()
        self.lock = threading.RLock()
        self.settings_file = directory / "settings.json"
        self.settings = read(self.settings_file, {"stay": False})
        self.reviews_file = directory / "reviews.json"
        self.reviews = read(self.reviews_file, {})
        self.journal, self.library, self.care = Journal(directory), Library(directory), Care(directory)
        self.session = self.worker = None
        # While another task has the machine, the listener keeps off.
        self.paused, self.release = False, 2
        self.retries, self.backoff = 3, (2, 4, 8, 15, 30)
        self.settle = {}
        self.stopping = threading.Event()
        self.phase = None
        self.live, self.updated, self.samples, self.brew, self.grind = {}, None, [], None, None
        self.status = READY if self.paired() else UNPAIRED
        self.last_saved = None
        self.refresh_last()
        if self.last_saved and self.paired():
            self.status = "Shot saved"

    def paired(self):
        return bool(self.host and self.auth)

    @property
    def stay(self):
        return bool(self.settings.get("stay"))

    def pair(self, data):
        """Save a pairing. Machine settings are never touched."""
        if self.pairing_file is None:
            raise ValueError("Pairing is set in the App configuration")
        auth = check_pairing(data)
        host = private_ipv4(data["host"])
        auth = {key: auth[key] for key in ("protocol", "port", "certificate_sha256", "token")}
        with self.lock:
            if self.session:
                raise ValueError("Disconnect first")
            write(self.pairing_file, dict(auth, host=host))
            self.host, self.auth = host, auth
            if self.status in (UNPAIRED, BUSY):
                self.status = READY

    def unpair(self):
        """After Companion was removed from the machine, its pairing opens nothing."""
        with self.lock:
            self.settings = dict(self.settings, stay=False)
            write(self.settings_file, self.settings)
            if self.pairing_file:
                self.pairing_file.unlink(missing_ok=True)
            self.auth, self.status = {}, UNPAIRED

    @contextmanager
    def away(self):
        """Lets another task have the machine, then picks the recording up again."""
        with self.lock:
            if self.paused:
                raise ValueError("The machine is busy with another task")
            if self.brew is not None or self.phase in ACTIVE:
                raise ValueError("Wait until the machine has finished")
            self.paused, session, worker = True, self.session, self.worker
            if session:
                session.disconnect()
        try:
            if session:
                worker.join(timeout=15)
                if worker.is_alive():
                    raise ValueError("Recording did not stop. Try again in a moment")
                # The machine needs a moment to notice that the listener left.
                time.sleep(self.release)
            yield
        finally:
            with self.lock:
                self.paused = False
                if session or self.stay:
                    self.start()

    # Listening ---------------------------------------------------------------

    def start(self):
        with self.lock:
            if self.session or self.paused or not self.paired() or self.stopping.is_set():
                return False
            session = self.session = Session(self)
            self.samples, self.brew, self.grind = [], None, None
            self.live, self.updated, self.phase = {}, None, None
            self.status = "Connecting"
            self.worker = threading.Thread(target=self.run, args=(session,), daemon=True)
            self.worker.start()
            return True

    def set_stay(self, on):
        if type(on) is not bool:
            raise ValueError("Choose on or off")
        with self.lock:
            self.settings = dict(self.settings, stay=on)
            write(self.settings_file, self.settings)
        if on:
            self.start()
        else:
            self.disconnect()

    def resume(self):
        """Pick up where a restart left off."""
        if self.stay:
            self.start()

    def disconnect(self):
        with self.lock:
            if not self.session:
                return False
            if self.stay and not self.stopping.is_set():
                self.settings = dict(self.settings, stay=False)
                write(self.settings_file, self.settings)
            self.session.disconnect()
            self.status = "Disconnecting"
            return True

    def run(self, session):
        attempt = 0
        try:
            while True:
                retry = self.listen(session)
                if session.cancelled.is_set() or (session.saved and not self.stay):
                    return
                attempt = 0 if retry == "fresh" else attempt + 1
                if not self.stay and (not retry or session.started_brew or attempt > self.retries):
                    return
                wait = self.backoff[min(max(attempt - 1, 0), len(self.backoff) - 1)]
                if not self.stay:
                    self.set_status(f"{UNAVAILABLE}; retrying")
                if session.cancelled.wait(wait):
                    return
                session.started_brew = False
        finally:
            with self.lock:
                if session.cancelled.is_set():
                    self.status = "Disconnected"
                self.phase, self.live, self.updated, self.brew = None, {}, None, None
                self.session = None
                # Stay connected may have been switched on again while this one closed.
                self.resume()

    def listen(self, session):
        """One connection. Returns whether a retry makes sense; "fresh" if readings had arrived."""
        monitor = Monitor(session, **self.settle)
        deadline = time.monotonic() + START_LIMIT
        seen = False
        session.lead.clear()
        try:
            with secure_link(self.host, self.port, self.auth, session.attach) as (first, samples):
                session.metadata = first
                for line, sample in samples:
                    if session.cancelled.is_set():
                        return False
                    if not seen and sample.active and not self.stay:
                        self.set_status("Brew already underway. Start recording before brewing.")
                        return False
                    session.keep(line)
                    monitor.accept(sample)
                    self.observe(monitor, sample)
                    seen = True
                    if session.saved and not self.stay:
                        return False
                    if not self.stay and monitor.brew is None and time.monotonic() > deadline:
                        self.set_status("Recording timed out")
                        return False
        except (OSError, ValueError, KeyError, TypeError) as error:
            if session.cancelled.is_set():
                return False
            retry = isinstance(error, OSError) and not session.started_brew
            if isinstance(error, ConnectionError) and not isinstance(error, ConnectionRefusedError):
                message = "Recording service closed the connection" if seen else BUSY
            elif isinstance(error, OSError):
                message = UNAVAILABLE if retry else "Recording connection or local save failed"
            else:
                message = str(error) if str(error) in SAFE_ERRORS else "Invalid recording stream"
            with self.lock:
                # Forgetting the phase lets the first reading after a reconnect replace this message.
                self.status, self.phase = message, None
            LOGGER.warning("Recording ended: %s", message)
            return "fresh" if retry and seen else retry
        finally:
            # An interrupted brew keeps its readings. They move to incomplete/ on the next start.
            session.close_file()

    def set_status(self, status):
        with self.lock:
            self.status = status

    def begin(self, session, brew):
        with self.lock:
            session.recipe = self.library.recipe()
            session.bag = self.library.bag((session.recipe or {}).get("bag_id"))
            self.brew, self.samples = brew, brew.samples

    def finish(self, session, brew):
        with self.lock:
            zone = os.environ.get("TZ", "UTC")
            summary = summarize(brew, session.recipe, session.bag, zone, now())
            session.file.write(json.dumps(summary, allow_nan=False).encode() + b"\n")
            session.file.flush()
            os.fsync(session.file.fileno())
            session.close_file()
            key = self.journal.name(summary["start_utc"])
            session.partial.rename(self.journal.path(key))
            self.journal.shots[key] = summary
            self.last_saved, self.brew = key, None
            self.status = "Shot saved"
            self.guard(self.care.count, shot=summary, grind=brew.grind)

    def dropped(self, reason):
        with self.lock:
            self.brew, self.samples, self.status = None, [], reason

    def ground(self, grind):
        with self.lock:
            self.guard(self.care.count, grind=grind)

    def log_care(self, event):
        with self.lock:
            self.guard(self.care.add, event)

    @staticmethod
    def guard(action, *args, **kwargs):
        """The care log must never interrupt a recording."""
        try:
            action(*args, **kwargs)
        except (OSError, ValueError, KeyError, TypeError) as error:
            LOGGER.warning("Care log not updated: %s", type(error).__name__)

    def observe(self, monitor, s):
        with self.lock:
            self.guard(self.care.warm, s)
            phase = monitor.phase
            if phase == "grinding" and self.phase != "grinding":
                self.samples = []
            self.updated = time.monotonic()
            grind = monitor.grinds
            self.live = dict(
                weight=s.weight,
                boiler=s.r[41] / 10,
                group=s.r[42] / 10,
                steam=s.r[47] / 10,
                water=s.r[52] / 100,
                heating=[min(100, s.r[62]), min(100, s.r[63])],
                brewing=s.active,
                preinfusion=bool(s.preferences[0]),
                target=s.r[11] / 10 + 5,
                dose_target=s.r[4] / 10,
                yield_target=s.r[23] / 10,
                grind_setting=s.r[37] if s.r[37] < 32768 else s.r[37] - 65536,
                water_low=s.water_low,
                tank_missing=s.tank_missing,
                no_flow=s.no_flow,
                error=s.r[34],
            )
            if grind.active:
                self.live.update(dose=s.dose, grind_elapsed=grind.elapsed(s))
            elif grind.before(s.t):
                held = grind.last.get("settled_dose_g")
                if held is None and s.t - grind.last["stop_bounds"][1] <= 3.5:
                    held = s.dose
                self.live.update(dose=held, grind_elapsed=grind.elapsed(s))
            # A result such as "Shot saved" stays up until the machine does something new.
            if phase != self.phase and not (
                phase in ("ready", "ground") and self.phase in ("settling", "brewing", "cleaning")
            ):
                self.status = PHASES[phase]
            self.phase = phase

    # Reading and editing -----------------------------------------------------

    def payload(self):
        with self.lock:
            last = self.journal.shots.get(self.last_saved)
            live = self.session is not None
            brew = self.brew
            return dict(
                status=self.status,
                phase=self.phase,
                samples=list(self.samples),
                settled_yield=None if live or not last else last["settled_yield"],
                live=dict(
                    self.live, stopped_seconds=round(brew.duration, 3) if brew and brew.stop_bounds else None
                ),
                target=self.live.get("target") or (last or {}).get("target"),
                age=None if self.updated is None else time.monotonic() - self.updated,
                flow=live_flow(self.samples) if brew and not brew.stop_bounds else None,
                recording=live,
                stay=self.stay,
                paired=self.paired(),
                last_saved=self.last_saved,
                last_shot=last,
                count=len(self.journal.shots),
                recipe=self.library.recipe(),
                warming=self.warming(),
                version=__version__,
                instance_id=self.instance_id,
            )

    def warming(self):
        """Seconds since power-on, only while a warm-up is being watched."""
        heat = self.care.heat
        if not self.live or not heat.points or heat.utc or heat.ready or heat.asleep:
            return None
        return heat.points[-1][0]

    def review(self, key):
        return self.reviews.get(key, {})

    def history(self):
        with self.lock:
            return [
                dict(
                    id=key,
                    saved_at=shot.get("start_utc") or shot["saved_at"],
                    source=shot.get("source"),
                    bag=shot.get("bag"),
                    recipe=self.review(key).get("recipe") or shot.get("recipe"),
                    favourite=self.review(key).get("favourite", False),
                    taste=self.review(key).get("taste", shot.get("taste")),
                    elapsed=shot.get("stop_elapsed") or shot["samples"][-1][0],
                    weight=first_number(shot.get("settled_yield"), shot["samples"][-1][1]),
                    curve=[row[:2] for row in shot["samples"][:: max(1, len(shot["samples"]) // 40)]],
                )
                for key, shot in self.journal.order()
            ]

    def catalog(self):
        with self.lock:
            return copy.deepcopy(
                dict(recipes=self.library.recipes, selected=self.library.selected, bags=self.library.bags)
            )

    def care_summary(self):
        with self.lock:
            return copy.deepcopy(self.care.summary())

    def care_action(self, data):
        with self.lock:
            self.care.action(data)

    def recipe_select(self, data):
        with self.lock:
            if data.get("id") is not None and not self.library.recipe(data["id"]):
                raise ValueError("Recipe unavailable")
            self.library.save(selected=data.get("id"))

    def recipe_save(self, data):
        with self.lock:
            self.library.put(data)

    def recipe_delete(self, data):
        with self.lock:
            self.library.delete(data["id"])

    def save_review(self, data):
        with self.lock:
            key, notes, rating = data.get("id"), data.get("notes", ""), data.get("rating", 0)
            if key not in self.journal.shots:
                raise ValueError("Shot unavailable")
            recipe = self.library.recipe(data["recipe_id"]) if data.get("recipe_id") else None
            if data.get("recipe_id") and recipe is None:
                raise ValueError("Recipe unavailable")
            if not isinstance(notes, str) or len(notes) > 8000:
                raise ValueError("Check the notes")
            if type(rating) is not int or not 0 <= rating <= 5:
                raise ValueError("Check the rating")
            entry = dict(notes=notes, rating=rating, favourite=data.get("favourite") is True)
            taste = data.get("taste", self.review(key).get("taste"))
            if taste is not None:
                if taste and taste not in TASTES:
                    raise ValueError("Check the taste")
                entry["taste"] = taste
            # Without a new choice, the shot keeps the recipe it was made with.
            recipe = snapshot(recipe) or self.review(key).get("recipe")
            if recipe:
                entry["recipe"] = recipe
            self.save_reviews({**self.reviews, key: entry})

    def save_reviews(self, reviews):
        write(self.reviews_file, reviews)
        self.reviews = reviews

    def shot_delete(self, data):
        with self.lock:
            self.journal.delete(data["id"])
            self.save_reviews({k: v for k, v in self.reviews.items() if k != data["id"]})
            self.refresh_last()

    def refresh_last(self):
        """The last shot recorded here. An import must not look like a new shot."""
        own = (item for item in self.journal.order() if item[1].get("source") != "phone")
        self.last_saved, shot = next(own, (None, None))
        if not self.session:
            self.samples = shot["samples"] if shot else []

    def saved_shot(self, key):
        with self.lock:
            shot = self.journal.shots.get(key)
            if shot is None:
                return None
            return {**shot, **{k: v for k, v in self.review(key).items() if v is not None}}

    def image(self, key):
        """Drawn the first time somebody asks for it."""
        path = self.journal.image_path(key)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            data = render_png(self.saved_shot(key))
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as pending:
            pending.write(data)
        Path(pending.name).replace(path)
        return data

    # Import and export -------------------------------------------------------

    def import_backup(self, root):
        parts = backup.parse(root)
        with self.lock:
            if self.brew or self.phase == "grinding":
                raise ValueError("Wait until the shot is finished")
            recipes = self.library.merge(parts["recipes"], parts["bags"], parts["photos"])
            self.care.merge(parts["care"], parts["usage"], parts["heat"])
            added, noted, reviews, totals = 0, 0, dict(self.reviews), []
            for clean, summary, review in parts["shots"]:
                try:
                    key, new = self.journal.add_imported(clean, summary)
                except ValueError:
                    parts["skipped"] += 1
                    continue
                added += new
                # An earlier import may have stopped before this. What was written here stays.
                if key not in reviews and (review["notes"] or review["favourite"]):
                    reviews[key] = dict(review, rating=0)
                    noted += 1
                saved = self.journal.shots[key]
                totals.append((saved, saved.get("grind")))
            seen = len(totals)
            self.care.count_all(totals)
            if reviews != self.reviews:
                self.save_reviews(reviews)
            self.refresh_last()
            return dict(
                shots=added,
                known=seen - added,
                notes=noted,
                skipped=parts["skipped"],
                recipes=recipes,
                bags=len(parts["bags"]),
                care=bool(parts["care"]),
                problems=parts["problems"],
            )

    def export_backup(self):
        with self.lock:
            return backup.build(self.journal.export(self.reviews), self.library, self.care)

    def export_recipes(self):
        with self.lock:
            return backup.build_recipes(self.library)

    def close(self):
        self.stopping.set()
        self.disconnect()
        if self.worker:
            self.worker.join(timeout=8)


def first_number(*values):
    return next((v for v in values if v is not None and math.isfinite(v)), None)


__all__ = ["Recorder", "live_flow", "valid_summary"]
