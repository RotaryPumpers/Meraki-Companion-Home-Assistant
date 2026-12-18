"""Run the app or a standalone local development server."""

import argparse
import json
import logging
import os
import secrets
import signal
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import __version__
from .library import write
from .protocol import check_pairing, pairing, private_ipv4
from .software import Shelf
from .store import Recorder
from .tasks import Tasks
from .web import web_server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--options", type=Path)
    parser.add_argument("--meraki", type=private_ipv4)
    parser.add_argument("--pairing", type=Path, default=Path("/data/pairing.json"))
    parser.add_argument("--shots", type=Path, default=Path("/data/shots"))
    parser.add_argument("--bind", type=private_ipv4)
    parser.add_argument("--web-port", type=int, default=9114)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    os.umask(0o077)
    if args.options:
        options = json.loads(args.options.read_text())
        address = (options.get("machine_address") or "").strip()
        host = private_ipv4(address) if address else None
        timezone = options.get("timezone", "UTC")
        ZoneInfo(timezone)
        os.environ["TZ"] = timezone
        time.tzset()
        args.shots = Path("/data/shots")
        args.pairing = Path("/data/pairing.json")
        packet = options.get("pairing_json")
        auth = {}
        if packet:
            auth = check_pairing(json.loads(packet))
            write(args.pairing, auth)
        elif args.pairing.exists():
            auth = pairing(args.pairing)
        # A scanned code carries the machine address. Configuration wins when filled in.
        if host is None and auth.get("host"):
            host = private_ipv4(auth["host"])
        token_path = Path("/data/api-token")
        if not token_path.exists():
            token_path.write_text(secrets.token_urlsafe(32))
            token_path.chmod(0o600)
        api_token = token_path.read_text().strip()
        scan = None if packet or address else args.pairing
        recorder = Recorder(host, 9443, auth, args.shots, scan)
        tasks = Tasks(recorder, Shelf(Path("/data/software")).bundled())
        servers = [
            web_server("0.0.0.0", 8099, recorder, mode="ingress", api_token=api_token, tasks=tasks),
            web_server("0.0.0.0", 8098, recorder, mode="api", api_token=api_token),
        ]
    else:
        if not args.meraki or not args.bind:
            parser.error("--meraki and --bind are required in standalone mode")
        recorder = Recorder(args.meraki, 9443, pairing(args.pairing), args.shots)
        key = secrets.token_urlsafe(24)
        servers = [web_server(args.bind, args.web_port, recorder, key)]
        # The URL is a credential. Show locally only on explicit standalone launch.
        print(f"Standalone dashboard: http://{args.bind}:{args.web_port}/{key}/", flush=True)
    recorder.resume()
    stopped = threading.Event()
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    stopped.wait()
    recorder.close()
    for server in servers:
        server.stopping.set()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
