"""A pretend machine: synthetic readings over loopback TLS. Holds no real data."""

import json
import socket
import ssl
import threading
import time

from meraki_bridge.protocol import DISPLAY_BUILDS


def metadata(display_sha=None, display_build=None):
    row = dict(
        type="metadata",
        format="rp-display-cache-v1",
        stream_protocol=2,
        display_sha256=display_sha or next(iter(DISPLAY_BUILDS)),
        register_count=112,
        period_ms=500,
        source="display_cache",
        sensor_synchronous=False,
    )
    if display_build is not None:
        row["display_build"] = display_build
    return row


class Script:
    """Builds readings one half second at a time."""

    def __init__(self, uptime=1000.0):
        self.t, self.rows = uptime, []
        self.base = {4: 180, 11: 870, 23: 360, 37: 12, 38: 0, 41: 921, 42: 914, 47: 1310, 62: 100, 63: 100}

    def add(self, seconds=0.5, change=None, **registers):
        n = round(seconds * 2)
        for i in range(n):
            r = [0] * 112
            values = dict(self.base)
            values.update({int(k[1:]): v for k, v in registers.items()})
            if change:
                values.update(change((i + 1) / n, i))
            for index, value in values.items():
                r[index] = value % 65536
            for index in range(80, 104):
                r[index] = 7  # Stands in for the machine identity, which must never be exported.
            ns, previous = round(self.t * 1e9), self.rows[-1]["uptime_ns"] if self.rows else None
            self.rows.append(
                dict(
                    type="sample",
                    seq=len(self.rows),
                    uptime_ns=ns,
                    gap_ns=0 if previous is None else ns - previous,
                    read_duration_ns=1000,
                    registers=r,
                    preferences=[1, 2, 0, 0, 0, 5, 0, 0, 0, 0, 0, 0, 0],
                )
            )
            self.t += 0.5
        return self

    def idle(self, seconds=2):
        return self.add(seconds)

    def grind(self, seconds=8, dose=18.1):
        self.add(seconds, lambda p, i: {33: 0x40, 38: round(dose * 10 * p)})
        self.base[38] = round(dose * 10)
        return self.add(4)

    def brew(self, seconds=28, grams=36.2, cup=0, drive=0x200):
        state = 0x1000 | drive
        if cup:
            self.add(0.5, r22=1, r33=state, r39=cup)
        self.add(
            seconds, lambda p, i: {22: 1, 33: state, 52: 180, 39: round(max(0, p - 0.2) / 0.8 * grams * 10)}
        )
        self.base[39] = round(grams * 10)
        self.add(4)
        self.base[39] = self.base[38] = 0
        return self.add(1)

    def flush(self, seconds=5):
        return self.add(seconds, r22=1, r33=0x1200, r52=1400).add(2)

    def backflush(self):
        for _ in range(5):
            self.add(3, r20=1, r22=1, r33=0x1307, r52=1000).add(2, r20=1, r22=1, r33=0x1101)
        return self.add(5)

    def steam(self, seconds=12):
        return self.add(seconds, r24=1, r33=0x4020).add(2)

    def hot_water(self, seconds=6):
        return self.add(seconds, r33=779, r52=1000).add(2)

    def warm_up(self, minutes=6):
        def heat(p, i):
            return {
                41: round(200 + 721 * min(1, p * 1.4)),
                42: round(200 + 714 * p),
                47: round(200 + 1110 * min(1, p * 1.2)),
                62: min(100, round(p * 140)),
                63: round(p * 100),
            }

        return self.add(minutes * 60, heat)


class Machine:
    """Accepts one listener at a time, like the real recording service."""

    def __init__(self, tls, rows, *, period=0, port=0, meta=None, hold=False, token="a" * 64):
        self.context, self.pin = tls
        self.rows, self.period, self.meta, self.hold, self.token = rows, period, meta, hold, token
        self.listener = socket.create_server(("127.0.0.1", port))
        self.port = self.listener.getsockname()[1]
        self.acks, self.connections = [], 0
        self.stopped = threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def auth(self):
        return {"token": self.token, "certificate_sha256": self.pin}

    def serve(self):
        while not self.stopped.is_set():
            try:
                raw, _ = self.listener.accept()
                self.connections += 1
                with raw, self.context.wrap_socket(raw, server_side=True) as link:
                    link.settimeout(5)
                    self.feed(link)
            except (OSError, ssl.SSLError):
                continue

    def feed(self, link):
        stream = link.makefile("rb")
        if stream.readline() != f"RP/1 {self.token}\n".encode():
            return
        link.sendall(json.dumps(self.meta or metadata()).encode() + b"\n")
        for seq, row in enumerate(self.rows):
            link.sendall(json.dumps(row).encode() + b"\n")
            answer = stream.readline()
            if answer != f"ACK {seq}\n".encode():
                return
            self.acks.append(seq)
            if self.period:
                time.sleep(self.period)
        link.settimeout(0.05)
        while self.hold and not self.stopped.is_set():
            try:
                if not link.recv(1):
                    return
            except TimeoutError:
                pass

    def close(self):
        self.stopped.set()
        self.listener.close()
