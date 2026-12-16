"""Recorder buttons; neither button starts or stops the machine's pump."""

from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .api import CannotConnect, InvalidAuth
from .const import DOMAIN
from .entity import MerakiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            RecorderButton(coordinator, entry, action, name)
            for action, name in (("start", "Start recording"), ("disconnect", "Disconnect recorder"))
        ]
    )


class RecorderButton(MerakiEntity, ButtonEntity):
    def __init__(self, coordinator, entry, action, name):
        super().__init__(coordinator, entry, action)
        self.action = action
        self._attr_name = name

    async def async_press(self):
        try:
            await self.coordinator.client.action(self.action)
        except (CannotConnect, InvalidAuth) as exc:
            raise HomeAssistantError("Recorder command could not be confirmed") from exc
