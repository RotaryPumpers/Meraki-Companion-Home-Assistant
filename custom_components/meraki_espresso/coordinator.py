"""Push updates from the App. Home Assistant never opens a second machine stream."""

import asyncio

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import CannotConnect, InvalidAuth
from .const import DOMAIN


class MerakiCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, client, entry):
        import logging

        super().__init__(hass, logging.getLogger(__name__), name=DOMAIN, config_entry=entry)
        self.client = client
        self.task = None

    async def _async_update_data(self):
        try:
            return await self.client.state()
        except InvalidAuth as exc:
            raise ConfigEntryAuthFailed("Check the App API token") from exc
        except CannotConnect as exc:
            raise UpdateFailed("Meraki Companion App unavailable") from exc

    async def listen(self):
        delay = 1
        while True:
            try:
                async for data in self.client.events():
                    self.async_set_updated_data(data)
                    delay = 1
            except InvalidAuth:
                self.async_set_update_error(ConfigEntryAuthFailed("Check the App API token"))
                self.config_entry.async_start_reauth(self.hass)
                return
            except CannotConnect:
                self.async_set_update_error(UpdateFailed("Meraki Companion App unavailable"))
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
            else:
                # The server rotates SSE connections once per minute.
                await asyncio.sleep(1)

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
