"""Ingress-only UI and an independently authenticated internal integration API."""

import hmac
import json
import logging
import re
import socket
import tempfile
import threading
import time
import traceback
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

LOGGER = logging.getLogger(__name__)
JSON_LIMIT = 64_000
PART_LIMIT = 4 * 1024 * 1024
IMPORT_LIMIT = 160 * 1024 * 1024
PAGES = {
    "": "text/html",
    "app.css": "text/css",
    "app.js": "text/javascript",
    "browser.js": "text/javascript",
    "record-values.js": "text/javascript",
    "jsQR.js": "text/javascript",
    "SpaceGrotesk.woff": "font/woff",
}
API_ACTIONS = {"start", "disconnect"}
EDITS = {
    "recipe-select": "recipe_select",
    "recipe-save": "recipe_save",
    "recipe-delete": "recipe_delete",
    "review": "save_review",
    "shot-delete": "shot_delete",
    "care": "care_action",
}

# Each of these can talk to the machine's setup or settings, and runs only from the dashboard.
TASKS = {
    "task/find": "find",
    "task/pair": "pair",
    "task/look": "look",
    "task/update": "update",
    "task/remove": "remove",
    "task/check": "check",
    "task/install": "install",
    "task/apply": "apply",
    "task/result": "result",
    "task/checked": "checked",
}


class Upload:
    """A backup arrives in parts because Home Assistant limits the size of one request."""

    def __init__(self):
        self.lock = threading.Lock()
        self.file, self.next = None, 0

    def add(self, index, data):
        with self.lock:
            if index == 0:
                self.close()
                self.file, self.next = tempfile.TemporaryFile(), 0
            if self.file is None or index != self.next:
                raise ValueError("The upload was interrupted. Choose the file again")
            if self.file.tell() + len(data) > IMPORT_LIMIT:
                self.close()
                raise ValueError("That file is too large")
            self.file.write(data)
            self.next += 1

    def take(self):
        with self.lock:
            if self.file is None:
                raise ValueError("Choose the backup file again")
            file, self.file = self.file, None
        file.seek(0)
        return file

    def close(self):
        if self.file:
            self.file.close()
        self.file = None


def web_server(
    host,
    port,
    recorder,
    key=None,
    *,
    mode="standalone",
    api_token=None,
    ingress_peer="172.30.32.2",
    tasks=None,
):
    if mode not in {"standalone", "ingress", "api"}:
        raise ValueError("Invalid server mode")
    if mode == "standalone" and not key:
        raise ValueError("Standalone requires an access key")
    if mode == "api" and not api_token:
        raise ValueError("API requires a token")
    www = Path(__file__).parents[1] / "www"
    pages = {name: (www / (name or "index.html")).read_bytes() for name in PAGES}
    prefix = f"/{key}/" if mode == "standalone" else "/"

    upload = Upload()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            # Paths and request headers can contain credentials.
            LOGGER.debug("HTTP request finished")

        def allowed(self):
            if mode == "ingress":
                return self.client_address[0] == ingress_peer
            if mode == "api":
                supplied = self.headers.get("Authorization", "")
                return hmac.compare_digest(supplied, "Bearer " + api_token)
            return self.path.startswith(prefix)

        def state(self):
            # Addresses and tasks stay on the dashboard. The integration never sees them.
            return dict(recorder.payload(), tasks=tasks.state()) if tasks else recorder.payload()

        def do_GET(self):
            if not self.allowed():
                self.respond(403, b"Forbidden", "text/plain")
                return
            path = urlsplit(self.path).path.removeprefix(prefix)
            if path == "state":
                self.json(200, self.state())
            elif path == "events":
                self.events()
            elif mode == "api":
                self.missing()
            elif path in PAGES:
                text = PAGES[path].startswith("text/")
                self.respond(200, pages[path], PAGES[path] + ("; charset=utf-8" if text else ""))
            elif path == "recipes":
                self.json(200, recorder.catalog())
            elif path == "shots":
                self.json(200, recorder.history())
            elif path == "care":
                self.json(200, recorder.care_summary())
            elif path == "connection" and mode == "ingress":
                # Home Assistant names each App's container after its repository and slug.
                url = f"http://{socket.gethostname()}:8098"
                can_pair = recorder.pairing_file is not None
                self.json(200, {"api_url": url, "api_token": api_token, "can_pair": can_pair})
            elif path == "export/startup" and tasks and tasks.backup.exists():
                name = {"Content-Disposition": 'attachment; filename="meraki-stock-startup-backup.sh"'}
                self.respond(200, tasks.backup.read_bytes(), "application/octet-stream", name)
            elif path == "export/backup":
                self.download("meraki-companion-backup", recorder.export_backup())
            elif path == "export/recipes":
                self.download("RP-Companion-Recipes", recorder.export_recipes())
            elif match := re.fullmatch(r"photos/([a-f0-9]{64})", path):
                self.optional(recorder.library.photo(match[1]), "image/jpeg", "private, max-age=31536000")
            elif match := re.fullmatch(r"shots/(shot-[A-Za-z0-9.-]+)(/image\.png)?", path):
                shot = recorder.saved_shot(match[1])
                if shot is None:
                    self.missing()
                elif match[2]:
                    try:
                        self.respond(200, recorder.image(match[1]), "image/png")
                    except (ImportError, OSError, ValueError):
                        self.respond(503, b"Image export unavailable", "text/plain")
                else:
                    self.json(200, shot)
            else:
                self.missing()

        def do_POST(self):
            if not self.allowed():
                self.respond(403, b"Forbidden", "text/plain")
                return
            url = urlsplit(self.path)
            action = url.path.removeprefix(prefix)
            if mode == "standalone":
                address, server_port = self.server.server_address
                if (
                    self.headers.get("Origin") != f"http://{address}:{server_port}"
                    or self.headers.get("X-Meraki-Action") != action
                ):
                    self.respond(403, b"Forbidden", "text/plain")
                    return
            if action in TASKS or action in ("software", "task/clear"):
                # A page elsewhere can't add this header, so it can't press these buttons.
                if tasks is None or self.headers.get("X-Meraki-Action") != action:
                    self.missing()
                    return
            if (mode == "api" and action not in API_ACTIONS) or (action == "pair" and mode != "ingress"):
                self.missing()
                return
            try:
                self.connection.settimeout(30)
                accepted, result = self.act(action, parse_qs(url.query))
            except ValueError as error:
                # These messages are written for people and never hold what was sent.
                message = str(error)
                if type(error) is ValueError and message[:1].isupper() and ":" not in message:
                    self.json(400, {"error": message})
                else:
                    self.failed(action, error)
            except (KeyError, TypeError, OSError, OverflowError, AttributeError, IndexError) as error:
                self.failed(action, error)
            else:
                if accepted is None:
                    self.missing()
                else:
                    self.json(202 if accepted else 409, result or {})

        def failed(self, action, error):
            """Names the kind of error and the place in the code. Never what was sent."""
            frames = traceback.extract_tb(error.__traceback__)
            place = [f for f in frames if "meraki_bridge" in f.filename][-1]
            reason = f"{type(error).__name__} in {place.name}, line {place.lineno}"
            LOGGER.warning("Could not save (%s): %s", action, reason)
            text = "Could not save. Check what you entered"
            if action.startswith("import"):
                text = f"Something in this file or the copy went wrong ({reason})"
            self.json(400, {"error": text})

        def act(self, action, query):
            if action in API_ACTIONS:
                self.body(0)
                return (recorder.start() if action == "start" else recorder.disconnect()), None
            if action == "photo":
                with recorder.lock:
                    return True, {"id": recorder.library.put_photo(self.body(96 * 1024))}
            if action == "import-part":
                upload.add(int(query["part"][0]), self.body(PART_LIMIT))
                return True, None
            if action == "import":
                self.body(0)
                with upload.take() as file:
                    try:
                        data = json.load(file)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        raise ValueError("This is not a Companion backup") from None
                return True, recorder.import_backup(data)
            if action == "software":
                self.body(0)
                with upload.take() as file:
                    return True, tasks.take(file)
            if action == "task/clear":
                self.body(0)
                tasks.clear()
                return True, None
            if action not in {*EDITS, *TASKS, "pair", "stay"}:
                return None, None
            data = json.loads(self.body(JSON_LIMIT))
            if not isinstance(data, dict):
                raise TypeError
            if action == "pair":
                recorder.pair(data)
            elif action == "stay":
                recorder.set_stay(data.get("on"))
            elif action in TASKS:
                getattr(tasks, TASKS[action])(data)
            else:
                getattr(recorder, EDITS[action])(data)
            return True, None

        def body(self, limit):
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= limit or (limit and not length):
                self.close_connection = True
                raise ValueError("That is too large to save" if length > limit else "Nothing to save")
            data = self.rfile.read(length)
            if len(data) != length:
                raise OSError
            return data

        def events(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            self.connection.settimeout(5)
            previous = None
            try:
                # Finite streams allow a backup, restart or browser closure to drain workers.
                until = time.monotonic() + 60
                while time.monotonic() < until and not self.server.stopping.is_set():
                    data = json.dumps(self.state(), allow_nan=False)
                    if data != previous:
                        self.wfile.write(b"data: " + data.encode() + b"\n\n")
                        self.wfile.flush()
                        previous = data
                    self.server.stopping.wait(0.5)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass

        def missing(self):
            self.respond(404, b"Not found", "text/plain")

        def optional(self, data, mime, cache):
            if data is None:
                self.missing()
            else:
                self.respond(200, data, mime, {"Cache-Control": cache})

        def download(self, name, data):
            filename = f"{name}-{date.today().isoformat()}.json"
            content = json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
            disposition = {"Content-Disposition": f'attachment; filename="{filename}"'}
            self.respond(200, content, "application/json", disposition)

        def json(self, status, data):
            self.respond(status, json.dumps(data, allow_nan=False).encode(), "application/json")

        def respond(self, status, content, mime, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            for name, value in {"Cache-Control": "no-store", **(headers or {})}.items():
                self.send_header(name, value)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.stopping = threading.Event()
    return server
