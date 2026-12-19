"""Pinned Secure Link client. Reads only; settings and software have their own modules."""

import hashlib
import hmac
import ipaddress
import itertools
import json
import os
import re
import socket
import ssl
from contextlib import contextmanager

from .monitor import Sample, now

DISPLAY_BUILDS = {
    "df0c10a7c72a710ff5fb703c39e97a47e69f4fc2032e0fb6be54000784665473": "1.1.1-69",
    "434068e7deb042ec6d6b98d004ce83f8dc2a1a178c4df927335c662369346281": "1.1.1-70",
}
NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def private_ipv4(value):
    address = ipaddress.IPv4Address(value)
    if not any(address in network for network in NETWORKS):
        raise ValueError("A private LAN IPv4 address is required")
    return str(address)


def pairing(path):
    with path.open() as source:
        if os.fstat(source.fileno()).st_mode & 0o077:
            raise ValueError("Pairing file must be owner-only")
        data = json.loads(source.read(8192))
    return check_pairing(data)


def check_pairing(data):
    if not isinstance(data, dict):
        raise ValueError("Unsupported pairing file")
    if data.get("protocol") != "rp-secure-stream-v1" or data.get("port") != 9443:
        raise ValueError("Unsupported pairing file")
    for key in ("certificate_sha256", "token"):
        if not isinstance(data.get(key), str) or not re.fullmatch(r"[a-f0-9]{64}", data[key]):
            raise ValueError("Invalid pairing file")
    return data


def read_row(stream):
    line = stream.readline(4098)
    if not line:
        raise ConnectionError("Recording service closed the connection")
    if len(line) > 4097 or not line.endswith(b"\n") or not line.startswith(b"{"):
        raise ValueError("Recording service returned an unexpected response")
    return line, json.loads(line)


def validate_metadata(row):
    expected = dict(
        type="metadata",
        format="rp-display-cache-v1",
        stream_protocol=2,
        register_count=112,
        period_ms=500,
        source="display_cache",
        sensor_synchronous=False,
    )
    if any(row.get(key) != value for key, value in expected.items()):
        raise ValueError("Unsupported recorder or display version")
    build = DISPLAY_BUILDS.get(row.get("display_sha256"))
    if build is None:
        raise ValueError("Unsupported recorder or display version")
    if "display_build" in row and row["display_build"] != build:
        raise ValueError("Unsupported recorder or display version")


def decode(row, seq, previous):
    if row.get("type") != "sample" or type(row.get("seq")) is not int or row["seq"] != seq:
        raise ValueError("Recording sample arrived out of order")
    ns, gap, duration = (row.get(key) for key in ("uptime_ns", "gap_ns", "read_duration_ns"))
    if (
        any(type(x) is not int or x < 0 for x in (ns, gap, duration))
        or duration > 1_000_000_000
        or gap != (0 if previous is None else ns - previous)
        or (previous is not None and ns <= previous)
    ):
        raise ValueError("Invalid recording timestamp")
    for key, count, upper in (("registers", 112, 65535), ("preferences", 13, 255)):
        values = row.get(key)
        if (
            not isinstance(values, list)
            or len(values) != count
            or any(type(x) is not int or not 0 <= x <= upper for x in values)
        ):
            raise ValueError("Invalid recording sample")
    r = row["registers"]
    active = r[22] == 1 or bool(r[33] & 0x1000)
    if r[22] > 1 or r[41] > 1800 or r[42] > 1600 or (active and r[16]):
        raise ValueError("Conflicting brew state or temperature")
    return Sample(ns, now(), r, row["preferences"], active)


@contextmanager
def pinned(host, port, auth, attach=lambda connection: None, timeout=20):
    """An encrypted connection to the paired machine, checked before anything is sent."""
    # Exact leaf pin authenticates the endpoint before sending the pairing token.
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname = False
    tls.verify_mode = ssl.CERT_NONE
    tls.minimum_version = tls.maximum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection((host, port), timeout=5) as tcp:
        attach(tcp)
        with tls.wrap_socket(tcp, server_hostname=host) as connection:
            attach(connection)
            actual = hashlib.sha256(connection.getpeercert(binary_form=True)).hexdigest()
            if not hmac.compare_digest(actual, auth["certificate_sha256"]):
                raise ValueError("Meraki certificate does not match pairing")
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connection.settimeout(timeout)
            yield connection


def read_answer(stream, limit=8192, capture=None):
    """One line of JSON, which must be an object."""
    line = stream.readline(limit + 1)
    if capture:
        capture(line.decode("utf-8", "replace"))
    if not line:
        raise ConnectionError("The machine closed the connection")
    if len(line) > limit or not line.endswith(b"\n"):
        raise ValueError("The machine sent an unexpected answer")
    answer = json.loads(line)
    if not isinstance(answer, dict):
        raise ValueError("The machine sent an unexpected answer")
    return answer


def check_link(host, port, auth):
    """Proves a pairing works. Opens no recording and changes nothing."""
    with pinned(host, port, auth, timeout=8) as connection:
        connection.sendall(f"RP-STATE/1 {auth['token']}\n".encode("ascii"))
        with connection.makefile("rb") as stream:
            answer = read_answer(stream)
    if answer.get("ui") not in ("stock", "merakiplus", "unknown") or not answer.get("status"):
        raise ValueError("The machine sent an unexpected answer")
    return answer


@contextmanager
def secure_link(host, port, auth, attach):
    """Open one recording connection. Yields (metadata line, sample iterator)."""
    with pinned(host, port, auth, attach) as connection:
        connection.sendall(f"RP/1 {auth['token']}\n".encode("ascii"))
        with connection.makefile("rb") as stream:
            first, metadata = read_row(stream)
            validate_metadata(metadata)

            def samples():
                previous = None
                for seq in itertools.count():
                    line, row = read_row(stream)
                    sample = decode(row, seq, previous)
                    yield line, sample
                    # Reached only after the caller has handled and stored the sample.
                    connection.sendall(f"ACK {seq}\n".encode("ascii"))
                    previous = sample.ns

            yield first, samples()
