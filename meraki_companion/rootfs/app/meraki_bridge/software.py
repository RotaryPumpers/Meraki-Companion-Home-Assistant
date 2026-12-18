"""Companion's machine software: where it comes from and proof that it is genuine.

The machine checks the same signature again before it uses anything."""

import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PUBLIC_KEY = bytes.fromhex("b3e9b8d72a562540fe41584d4164916ffb2f8b7d4a286afee2e120fa29296aaa")
RELEASES = "https://api.github.com/repos/RotaryPumpers/Meraki-Companion/releases?per_page=30"
HOSTS = {
    "api.github.com",
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
}
PACKAGE = re.compile(r"RP-Machine-(beta-\d+\.\d+\.\d+)\.zip")
KIT = re.compile(r"Meraki-Machine-Setup-(beta-\d+\.\d+\.\d+)\.zip")
VERSION = re.compile(r"beta-\d+\.\d+\.\d+")
MEMBERS = {
    "rp-secure-link-armv7",
    "rp-capture-armv7",
    "rp-settings-service-059-armv7",
    "rp-temperature-control-armv7",
    "rp-yield-control-021-armv7",
    "rp-dose-control-032-armv7",
    "rp-home-control-041-armv7",
    "rp-preinfusion-control-030-armv7",
    "rp-maintenance-armv7",
}
MAX_PACKAGE, MAX_MEMBER = 110 * 1024 * 1024, 12 * 1024 * 1024
# First setup is tied to the exact installer it was tested with.
INSTALLERS = {
    "beta-0.3.0": dict(
        sha="01f225fb176dd595e35438122050a01dde547cc9aa7631c4c9038a9d422cf1c4",
        size=7471264,
        package="9524f8fea3ae17f62300a1cce2cf1f71b9e81f79fef3c6c6edc805df7f2ebfe5",
    )
}
NOT_GENUINE = "This is not genuine Companion machine software. Nothing was kept"


def order(version):
    return tuple(map(int, version.removeprefix("beta-").split(".")))


# Ed25519 checking, so that no extra package is needed. It only ever sees public values.
P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, -1, P) % P
ROOT = pow(2, (P - 1) // 4, P)
BASE = bytes([0x58]) + bytes([0x66]) * 31


def point(data):
    y = int.from_bytes(data, "little")
    sign, y = y >> 255, y & (1 << 255) - 1
    if y >= P:
        raise ValueError
    square = (y * y - 1) * pow(D * y * y + 1, -1, P) % P
    x = pow(square, (P + 3) // 8, P)
    if x * x % P != square:
        x = x * ROOT % P
    if x * x % P != square or (x == 0 and sign):
        raise ValueError
    return (P - x if x & 1 != sign else x), y


def add(a, b):
    t = D * a[0] * b[0] * a[1] * b[1] % P
    return (
        (a[0] * b[1] + a[1] * b[0]) * pow(1 + t, -1, P) % P,
        (a[1] * b[1] + a[0] * b[0]) * pow(1 - t, -1, P) % P,
    )


def times(a, n):
    result = (0, 1)
    while n:
        if n & 1:
            result = add(result, a)
        a, n = add(a, a), n >> 1
    return result


def signed(message, signature, key=PUBLIC_KEY):
    if len(signature) != 64 or len(key) != 32:
        return False
    try:
        r, a = point(signature[:32]), point(key)
    except ValueError:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= L or (0, 1) in (times(a, 8), times(r, 8)):
        return False
    k = int.from_bytes(hashlib.sha512(signature[:32] + key + message).digest(), "little") % L
    return times(point(BASE), s) == add(r, times(a, k))


def digest(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify(path, key=PUBLIC_KEY):
    """The version of a genuine, complete package."""
    try:
        if Path(path).stat().st_size > MAX_PACKAGE:
            raise ValueError
        with zipfile.ZipFile(path) as package:
            rows = {item.filename: item for item in package.infolist()}
            if len(rows) != len(package.infolist()) or set(rows) != MEMBERS | {"release.json", "release.sig"}:
                raise ValueError
            if any(not 1 <= item.file_size <= MAX_MEMBER for item in rows.values()):
                raise ValueError
            if rows["release.json"].file_size > 32768 or rows["release.sig"].file_size != 64:
                raise ValueError
            raw = package.read("release.json")
            if not signed(raw, package.read("release.sig"), key):
                raise ValueError
            release = json.loads(raw)
            if (
                release["schema"] != 2
                or release["profile"] != "us-110"
                or release["mcu"] != "5.1.4"
                or not VERSION.fullmatch(release["release"])
                or sorted(f["name"] for f in release["files"]) != sorted(MEMBERS)
            ):
                raise ValueError
            for item in release["files"]:
                data = package.read(item["name"])
                if len(data) != item["size"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                    raise ValueError
            return release["release"]
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile, RuntimeError):
        raise ValueError(NOT_GENUINE) from None


class Shelf:
    """Keeps one verified package, and its installer when there is one."""

    def __init__(self, directory, key=PUBLIC_KEY, installers=INSTALLERS, fetch=None):
        self.directory, self.key, self.installers = directory, key, installers
        self.fetch = fetch or download
        self.package, self.installer = directory / "package.zip", directory / "installer"
        self.version, self.can_install = None, False
        self.look()

    def bundled(self):
        """Load only the three pinned Build 145 assets, without an internet request."""
        root = Path(__file__).parents[1] / "phone-setup"
        expected = {
            "RP-Machine-beta-0.3.0.zip": "9524f8fea3ae17f62300a1cce2cf1f71b9e81f79fef3c6c6edc805df7f2ebfe5",
            "installer-armv7": "01f225fb176dd595e35438122050a01dde547cc9aa7631c4c9038a9d422cf1c4",
            "service-return-armv7": "76392298f62ccc7024f95bd62d62e75938b5afeedc3ac0ab33d498c4c99ff168",
        }
        for name, sha in expected.items():
            if digest(root / name) != sha:
                raise ValueError("Bundled Build 145 files failed verification")
        verify(root / "RP-Machine-beta-0.3.0.zip", self.key)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # A selected newer signed package stays selected for updates. Setup uses
        # the pinned package directly, so an update cannot silently change it.
        self.setup_package, self.setup_installer = (
            root / "RP-Machine-beta-0.3.0.zip",
            root / "installer-armv7",
        )
        self.service_return = root / "service-return-armv7"
        if not self.version:
            shutil.copyfile(self.setup_package, self.package)
            shutil.copyfile(self.setup_installer, self.installer)
        self.look()
        return self

    def look(self):
        self.version, self.can_install = None, False
        if self.package.exists():
            try:
                self.version = verify(self.package, self.key)
            except ValueError:
                self.package.unlink()
                return
            known = self.installers.get(self.version)
            self.can_install = bool(
                known
                and digest(self.package) == known["package"]
                and self.installer.exists()
                and digest(self.installer) == known["sha"]
            )

    def put(self, source):
        """Takes a machine package, a setup file, or a Companion phone app that holds both."""
        with tempfile.TemporaryDirectory() as folder:
            package, installer = Path(folder) / "package.zip", Path(folder) / "installer"
            try:
                with zipfile.ZipFile(source) as outer:
                    names = {Path(name).name: name for name in outer.namelist()}
                    inner = next((name for name in names if PACKAGE.fullmatch(name)), None)
                    if inner:
                        self.unpack(outer, names[inner], package, MAX_PACKAGE)
                        if "installer-armv7" in names:
                            self.unpack(outer, names["installer-armv7"], installer, MAX_MEMBER)
            except (zipfile.BadZipFile, OSError, RuntimeError):
                raise ValueError("That file can't be read. Choose the machine setup file") from None
            if not package.exists():
                source.seek(0)
                with open(package, "wb") as target:
                    shutil.copyfileobj(source, target)
            version = verify(package, self.key)
            known = self.installers.get(version)
            genuine = installer.exists() and known and digest(installer) == known["sha"]
            if installer.exists() and not genuine:
                raise ValueError(NOT_GENUINE)
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copyfile(package, self.package)
            if genuine:
                shutil.copyfile(installer, self.installer)
        self.look()
        return version

    @staticmethod
    def unpack(outer, name, target, limit):
        if outer.getinfo(name).file_size > limit:
            raise ValueError(NOT_GENUINE)
        with outer.open(name) as source, open(target, "wb") as out:
            shutil.copyfileobj(source, out)

    def newest(self):
        """The newest published version: (version, address, checksum address)."""
        best = None
        for release in json.loads(self.fetch(RELEASES, 2_000_000)):
            if release.get("draft") or release.get("prerelease"):
                continue
            files = {f["name"]: f["browser_download_url"] for f in release.get("assets", [])}
            for name, address in files.items():
                match = KIT.fullmatch(name) or PACKAGE.fullmatch(name)
                if not match or name + ".sha256" not in files:
                    continue
                # A setup file beats a bare package of the same version. It can do both jobs.
                rank = (order(match[1]), name.startswith("Meraki"))
                if best is None or rank > best[0]:
                    best = (rank, match[1], address, files[name + ".sha256"])
        return best and best[1:]

    def get(self, found):
        _, address, checksum = found
        expected = self.fetch(checksum, 1024).decode("ascii", "replace").split()[:1]
        data = self.fetch(address, MAX_PACKAGE)
        if expected != [hashlib.sha256(data).hexdigest()]:
            raise ValueError("The download was incomplete. Try again")
        with tempfile.TemporaryFile() as file:
            file.write(data)
            file.seek(0)
            return self.put(file)


class OnlyGitHub(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, address):
        allowed(address)
        return super().redirect_request(request, response, code, message, headers, address)


def allowed(address):
    parts = urlsplit(address)
    if parts.scheme != "https" or parts.hostname not in HOSTS:
        raise OSError("Unexpected download address")


def download(address, limit):
    allowed(address)
    request = Request(address, headers={"User-Agent": "Meraki-Companion-Home-Assistant"})
    with build_opener(OnlyGitHub).open(request, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise OSError("Download too large")
    return data
