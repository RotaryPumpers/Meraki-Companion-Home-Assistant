"""Build 145's authenticated, encrypted private recovery transfer. Never logs secrets."""

import base64
import gzip
import hashlib
import hmac
import json
import os
import secrets
import socket
import threading
import uuid
from contextlib import contextmanager
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .diagnostics import log_failure
from .shell import Stop

LIMIT = 96 * 1024 * 1024


def exact(source, count):
    data = bytearray()
    while len(data) < count:
        block = source.read(count - len(data))
        if not block:
            raise EOFError("Incomplete backup")
        data.extend(block)
    return bytes(data)


def tar_string(header, offset, size):
    return header[offset : offset + size].split(b"\0", 1)[0].decode("utf-8", "replace")


def tar_number(header, offset, size):
    value = tar_string(header, offset, size).strip()
    if value and not __import__("re").fullmatch(r"[+-]?[0-7]+", value):
        raise ValueError("Invalid tar number")
    return int(value, 8) if value else 0


def verify_archive(path):
    """Literal Build 145 tar rules; verify entries and gzip CRC without extracting."""
    try:
        with gzip.open(path, "rb") as source:
            expected, seen, total = None, set(), 0
            while True:
                header = exact(source, 512)
                if not any(header):
                    break
                if sum(header[:148]) + 8 * 32 + sum(header[156:]) != tar_number(header, 148, 8):
                    raise ValueError("Invalid tar checksum")
                name, prefix = tar_string(header, 0, 100), tar_string(header, 345, 155)
                if prefix:
                    name = prefix + "/" + name
                name = name.rstrip("/")
                if name.startswith("/") or ".." in name or name in seen or len(seen) >= 5000:
                    raise ValueError("Invalid backup path")
                seen.add(name)
                size, kind = tar_number(header, 124, 12), header[156]
                total += size
                if size < 0 or size > LIMIT or total > LIMIT:
                    raise ValueError("Invalid backup size")
                if expected is None:
                    if name != "recovery-manifest.json" or size > 2 * 1024 * 1024 or kind not in (0, 48):
                        raise ValueError("Missing backup manifest")
                    manifest = json.loads(exact(source, size).decode("utf-8", "replace"))
                    if manifest["schema"] != 1:
                        raise ValueError("Invalid backup manifest")
                    expected = {}
                    for row in manifest["files"]:
                        if row["Path"] in expected:
                            raise ValueError("Duplicate manifest entry")
                        expected[row["Path"]] = row
                else:
                    row = expected.pop(name)
                    if row["Kind"] == "file":
                        if kind not in (0, 48) or size != row["Size"]:
                            raise ValueError("Backup file size mismatch")
                        digest = hashlib.sha256()
                        left = size
                        while left:
                            block = exact(source, min(32768, left))
                            digest.update(block)
                            left -= len(block)
                        if digest.hexdigest() != row["SHA"]:
                            raise ValueError("Backup checksum mismatch")
                    elif row["Kind"] == "dir":
                        if kind != 53 or size:
                            raise ValueError("Invalid directory")
                    elif row["Kind"] == "link":
                        if kind != 50 or size or tar_string(header, 157, 100) != row["Target"]:
                            raise ValueError("Invalid link")
                    else:
                        raise ValueError("Invalid entry kind")
                exact(source, (512 - size % 512) % 512)
            if expected is None or expected:
                raise ValueError("Incomplete backup")
            while source.read(8192):
                pass  # Consume the gzip trailer/CRC exactly as the phone does.
    except EOFError:
        raise BackupArchiveEOF("Private recovery backup could not be verified") from None
    except (ValueError, KeyError, TypeError, OSError):
        raise Stop("Private recovery backup could not be verified") from None


class Receiver:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        der = self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.public = base64.b64encode(der).decode()
        self.pin, self.token = hashlib.sha256(der).hexdigest(), secrets.token_hex(32)
        self.path = self.directory / f"removal-{uuid.uuid4()}.tar.gz"
        self.sha = None
        self.failure = "Backup receiver was not reached; received 0 bytes (total unknown)."
        self.received, self.expected = 0, None
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.success = False

    def failure_details(self):
        return self.failure

    def failed(self, error, authenticated=False):
        if isinstance(error, EOFError):
            reason = "transfer ended early"
        elif isinstance(error, (TimeoutError, socket.timeout)):
            reason = "transfer timed out"
        elif isinstance(error, (InvalidTag, BackupCryptoError)):
            reason = "authentication or decryption failed"
        else:
            reason = "could not be verified"
        expected = "unknown" if self.expected is None else str(self.expected)
        self.failure = f"Backup {reason}; received {self.received} of {expected} bytes."
        if authenticated:
            self.done.set()
        log_failure("Backup receiver", receiver=self.failure, secrets=(self.token, self.pin, self.public))

    def receive(self, request):
        with self.lock:
            self._receive(request)

    def _receive(self, request):
        partial = self.path.with_name(self.path.name + ".partial")
        authenticated = False
        self.received, self.expected = 0, None
        try:
            request.connection.settimeout(1200)
            if (
                self.done.is_set()
                or len(request.headers) > 40
                or any(len(request.headers.get_all(k)) != 1 for k in request.headers)
            ):
                raise ValueError("Invalid headers")
            if any(len(k) + len(v) + 2 > 8192 for k, v in request.headers.items()):
                raise ValueError("Oversized backup header")
            if request.headers.get("Transfer-Encoding") is not None:
                raise ValueError("Invalid size")
            n = int(request.headers.get("X-RP-Bytes", "0"))
            wrapped = request.headers.get("X-RP-Key", "")
            if not 1 <= n <= LIMIT or len(wrapped) > 1024:
                raise ValueError("Invalid size")
            auth = hmac.new(
                bytes.fromhex(self.token), f"rp-backup-v1\n{wrapped}\n{n}".encode("ascii"), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(auth, request.headers.get("X-RP-Auth", "")):
                raise ValueError("Invalid authorization")
            authenticated = True
            self.expected = n + ((n + 32767) // 32768) * 16
            if str(self.expected) != request.headers.get("Content-Length"):
                raise ValueError("Invalid transfer length")
            wrapped_key = base64.b64decode(wrapped, validate=True)
            try:
                aes = self.key.decrypt(
                    wrapped_key,
                    padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
                )
            except ValueError:
                raise BackupCryptoError from None
            if len(aes) != 32:
                raise ValueError("Invalid key")
            left, index = n, 0
            with open(partial, "wb") as target:
                partial.chmod(0o600)
                while left:
                    count = min(32768, left)
                    encrypted = bytearray()
                    while len(encrypted) < count + 16:
                        block = request.rfile.read(count + 16 - len(encrypted))
                        if not block:
                            raise EOFError("Incomplete backup")
                        self.received += len(block)
                        encrypted.extend(block)
                    nonce = b"\0" * 4 + index.to_bytes(8, "big")
                    data = AESGCM(aes).decrypt(nonce, bytes(encrypted), None)
                    target.write(data)
                    left -= len(data)
                    index += 1
                target.flush()
                os.fsync(target.fileno())
            verify_archive(partial)
            partial.replace(self.path)
            self.sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
            body = json.dumps(dict(verified=True, sha256=self.sha)).encode()
            request.send_response(200)
            request.send_header("Content-Type", "application/json")
            request.send_header("Content-Length", str(len(body)))
            request.send_header("Connection", "close")
            request.end_headers()
            request.wfile.write(body)
            request.wfile.flush()
            try:
                request.connection.settimeout(5)
                if hasattr(request.connection, "recv"):
                    while request.connection.recv(1024):
                        pass
            except OSError:
                pass
            request.close_connection = True
            self.success = True
            self.done.set()
        except Exception as error:
            self.failed(error, authenticated)
            try:
                request.send_error(400, "Backup could not be verified")
            except OSError:
                pass
        finally:
            partial.unlink(missing_ok=True)

    def verified(self, output):
        self.done.wait(15)
        if not self.success:
            raise Stop(self.failure_details())
        if f"RP_PRIVATE_BACKUP_VERIFIED sha256={self.sha} machine_files_modified=no" not in output:
            self.failure = f"Backup could not be verified; received {self.received} of {self.expected} bytes."
            raise Stop(self.failure_details())
        return dict(file=self.path.name, sha256=self.sha)


class BackupCryptoError(Exception):
    """A standard-library decryption operation rejected the wrapped key."""


class BackupArchiveEOF(Stop, EOFError):
    """Phone EOF classification, also usable by receipt verification."""


@contextmanager
def listener(receiver, address, port, peer, bind="0.0.0.0", public=None):
    """Dedicated Build 145 backup listener. Only the chosen peer and POST /backup."""
    if not peer:
        raise Stop("A selected machine is required for the private backup receiver")

    class Handler(BaseHTTPRequestHandler):
        timeout = 1200

        def log_message(self, *_):
            pass

        def log_error(self, format, *args):
            if "Request timed out" in format:
                receiver.failed(TimeoutError())

        def handle(self):
            if self.client_address[0] != peer:
                return
            super().handle()

        def parse_request(self):
            self.command, self.request_version, self.close_connection = "POST", "HTTP/1.1", True
            self.requestline = self.raw_requestline.decode("ascii", "replace").rstrip("\r\n")
            try:
                if len(self.requestline) > 1024 or self.requestline != "POST /backup HTTP/1.1":
                    raise ValueError("Invalid request")
                self.path = "/backup"
                self.headers = Message()
                count = 0
                while True:
                    raw = self.rfile.readline(8194)
                    if len(raw) == 8194 and not raw.endswith(b"\n"):
                        raise ValueError("Oversized header")
                    if not raw or not raw.endswith(b"\n"):
                        raise EOFError("Incomplete header")
                    line = raw.replace(b"\r", b"").rstrip(b"\n")
                    if len(line) > 8192:
                        raise ValueError("Oversized header")
                    if not line:
                        break
                    count += 1
                    name, sep, value = line.partition(b":")
                    if count > 40 or not sep or not name or name.decode("ascii").lower() in self.headers:
                        raise ValueError("Invalid headers")
                    self.headers[name.decode("ascii").lower()] = value.decode("ascii").strip()
                return True
            except (OSError, ValueError, EOFError) as error:
                receiver.failed(error)
                self.send_error(400, "Backup could not be verified")
                return False

        def do_POST(self):
            if self.path != "/backup" or self.client_address[0] != peer:
                self.send_error(404)
                return
            receiver.receive(self)

    class BackupServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            log_failure("Private backup", receiver=receiver.failure_details())

    try:
        server = BackupServer((bind, port), Handler)
    except OSError:
        raise Stop("The private backup listener could not start. No machine files were changed") from None
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
    try:
        yield f"http://{address}:{public or server.server_address[1]}/backup"
    finally:
        server.shutdown()
        server.server_close()
