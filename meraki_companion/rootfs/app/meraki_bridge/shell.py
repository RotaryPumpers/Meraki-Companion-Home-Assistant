"""The machine's own setup connection. Used for pairing and first setup, never for recording.

No login is attempted, and nothing that is sent or received is ever logged."""

import re
import secrets
import socket
import time

PORT = 23
LIMIT = 65536
PROMPT = re.compile(rb"(?s).*(?:^|\n)[^\n]{0,80}#\s*$")


class Stop(Exception):
    """A task ended early. The message is fixed text written for people."""


class Shell:
    def __init__(self, host, port=PORT, timeout=1500):
        self.command_timeout = timeout
        try:
            self.socket = socket.create_connection((host, port), timeout=5)
        except OSError:
            raise Stop("The machine did not answer. Check that it is switched on and on your WiFi") from None
        try:
            self.socket.settimeout(8)
            self.read_until(None, None)
            self.socket.settimeout(1)
        except (OSError, Stop):
            self.close()
            raise Stop("The machine did not open its setup connection. No login was attempted") from None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.socket.close()

    def byte(self):
        while time.monotonic() < self.deadline:
            self.socket.settimeout(min(1, max(0.001, self.deadline - time.monotonic())))
            try:
                data = self.socket.recv(1)
            except socket.timeout:
                continue
            if not data:
                raise ConnectionError("The connection to the machine was lost")
            return data[0]
        raise TimeoutError("Machine shell response timed out")

    def negotiate(self):
        """Turns down every telnet option. Returns a literal 255 if that was meant."""
        verb = self.byte()
        if verb == 255:
            return b"\xff"
        if verb == 250:
            last = 0
            while True:
                now = self.byte()
                if last == 255 and now == 240:
                    return b""
                last = now
        if 251 <= verb <= 254:
            option = self.byte()
            if verb in (251, 253):
                self.socket.sendall(bytes((255, 252 if verb == 253 else 254, option)))
        return b""

    def read_until(self, begin, end, timeout=8):
        self.deadline = time.monotonic() + timeout
        text = bytearray()
        while len(text) < LIMIT:
            c = self.byte()
            if c == 255:
                text += self.negotiate()
                continue
            if c == 13:
                text.append(10)
            elif c == 10:
                if text and text[-1] != 10:
                    text.append(10)
            elif c:
                text.append(c)
            if begin is None:
                if c in (10, 13, 32, 35) and PROMPT.match(text):
                    return ""
            elif c in (10, 13):
                a = text.find(b"\n" + begin + b"\n")
                z = text.find(b"\n" + end + b"\n", a + len(begin) + 2) if a >= 0 else -1
                if z >= 0:
                    return text[a + len(begin) + 2 : z].decode("utf-8", "replace").strip()
        raise Stop("The machine sent more than expected")

    def run(self, body, timeout=None):
        if len(body) > 2000 or "\r" in body:
            raise ValueError("Invalid command")
        tag = f"RP_SETUP_{secrets.token_hex(12)}"
        wire = f"{{ printf '\\n%s\\n' '{tag}_BEGIN';\n{body}\nprintf '\\n%s\\n' '{tag}_END';\n}}\r\n"
        self.socket.sendall(wire.encode("ascii"))
        try:
            return self.read_until(
                f"{tag}_BEGIN".encode(), f"{tag}_END".encode(), timeout or self.command_timeout
            )
        except (OSError, Stop):
            self.close()
            raise
