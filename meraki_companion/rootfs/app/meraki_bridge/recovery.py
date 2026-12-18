"""Build 145's authenticated, encrypted private recovery transfer. Never logs secrets."""

import base64
import hashlib
import hmac
import json
import secrets
import tarfile
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .shell import Stop

LIMIT = 96 * 1024 * 1024


def verify_archive(path):
    """Verify the manifest and every member; never extract recovery material."""
    try:
        with tarfile.open(path, "r|gz") as archive:
            entries = iter(archive)
            first = next(entries, None)
            if (
                first is None
                or first.name != "recovery-manifest.json"
                or not first.isfile()
                or first.size > 2 * 1024 * 1024
            ):
                raise ValueError
            manifest = json.load(archive.extractfile(first))
            if manifest["schema"] != 1:
                raise ValueError
            expected = {f["Path"]: f for f in manifest["files"]}
            if len(expected) != len(manifest["files"]) or len(expected) > 4999:
                raise ValueError
            seen, total = {first.name}, first.size
            for member in entries:
                name = member.name.rstrip("/")
                total += member.size
                if (
                    len(seen) >= 5000
                    or name.startswith("/")
                    or ".." in name
                    or name in seen
                    or total > LIMIT
                    or member.size > LIMIT
                ):
                    raise ValueError
                seen.add(name)
                row = expected.pop(name)
                if row["Kind"] == "file":
                    if (
                        not member.isfile()
                        or member.size != row["Size"]
                        or hashlib.file_digest(archive.extractfile(member), "sha256").hexdigest()
                        != row["SHA"]
                    ):
                        raise ValueError
                elif row["Kind"] == "dir":
                    if not member.isdir() or member.size:
                        raise ValueError
                elif row["Kind"] == "link":
                    if not member.issym() or member.size or member.linkname != row["Target"]:
                        raise ValueError
                else:
                    raise ValueError
            if expected:
                raise ValueError
        # Consume the entire gzip stream so its CRC/trailer is checked too.
        import gzip

        with gzip.open(path, "rb") as source:
            size = 0
            while block := source.read(65536):
                size += len(block)
                if size > LIMIT + 6_000_000:
                    raise ValueError
    except (ValueError, KeyError, TypeError, OSError, tarfile.TarError):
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

    def receive(self, request):
        partial = self.path.with_suffix(".partial")
        try:
            if (
                self.sha
                or request.headers.get("Transfer-Encoding")
                or len(request.headers) > 40
                or any(len(request.headers.get_all(k)) != 1 for k in request.headers)
            ):
                raise ValueError
            n = int(request.headers.get("X-RP-Bytes", "0"))
            wrapped = request.headers.get("X-RP-Key", "")
            if not 1 <= n <= LIMIT or len(wrapped) > 1024:
                raise ValueError
            auth = hmac.new(
                bytes.fromhex(self.token), f"rp-backup-v1\n{wrapped}\n{n}".encode("ascii"), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(auth, request.headers.get("X-RP-Auth", "")):
                raise ValueError
            if int(request.headers.get("Content-Length", "0")) != n + ((n + 32767) // 32768) * 16:
                raise ValueError
            aes = self.key.decrypt(
                base64.b64decode(wrapped, validate=True),
                padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
            )
            if len(aes) != 32:
                raise ValueError
            request.connection.settimeout(1200)
            left, index = n, 0
            with open(partial, "xb") as target:
                partial.chmod(0o600)
                while left:
                    count = min(32768, left)
                    encrypted = request.rfile.read(count + 16)
                    if len(encrypted) != count + 16:
                        raise ValueError
                    data = AESGCM(aes).decrypt(index.to_bytes(12, "big"), encrypted, None)
                    target.write(data)
                    left -= len(data)
                    index += 1
                target.flush()
                import os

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
            request.close_connection = True
        except Exception:
            partial.unlink(missing_ok=True)
            request.send_error(400, "Backup could not be verified")

    def verified(self, output):
        if (
            not self.sha
            or f"RP_PRIVATE_BACKUP_VERIFIED sha256={self.sha} machine_files_modified=no" not in output
        ):
            raise Stop("Backup confirmation mismatch. No files were removed")
        return dict(file=self.path.name, sha256=self.sha)
