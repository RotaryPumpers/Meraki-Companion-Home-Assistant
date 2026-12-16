"""Authenticated local App API, independent of Home Assistant for testing."""

import json
from urllib.parse import urlsplit

import aiohttp


class InvalidAuth(Exception):
    """The App rejected this API credential."""


class CannotConnect(Exception):
    """The App could not be reached or sent an invalid response."""


def validate_url(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("Use the App base URL without credentials or a path")
    return value.rstrip("/")


class AppClient:
    def __init__(self, session, url, token):
        self.session = session
        self.url = validate_url(url)
        self.headers = {"Authorization": "Bearer " + token}

    def check(self, response):
        if response.status in {401, 403}:
            raise InvalidAuth()
        if response.status not in {200, 202}:
            raise CannotConnect()

    async def state(self):
        try:
            async with self.session.get(
                self.url + "/state", headers=self.headers, timeout=aiohttp.ClientTimeout(total=5)
            ) as response:
                self.check(response)
                data = await response.json()
                if not isinstance(data, dict) or "recording" not in data or "version" not in data:
                    raise CannotConnect()
                return data
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            raise CannotConnect() from exc

    async def action(self, name):
        if name not in {"start", "disconnect"}:
            raise ValueError("Unsupported action")
        try:
            async with self.session.post(
                self.url + "/" + name, headers=self.headers, timeout=aiohttp.ClientTimeout(total=5)
            ) as response:
                self.check(response)
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise CannotConnect() from exc

    async def events(self):
        try:
            async with self.session.get(
                self.url + "/events",
                headers=self.headers,
                timeout=aiohttp.ClientTimeout(total=None, sock_read=20),
            ) as response:
                self.check(response)
                while not response.content.at_eof():
                    line = await response.content.readline()
                    if len(line) > 2_000_000:
                        raise CannotConnect()
                    if line.startswith(b"data: "):
                        data = json.loads(line[6:])
                        if not isinstance(data, dict) or "recording" not in data:
                            raise CannotConnect()
                        yield data
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            raise CannotConnect() from exc
