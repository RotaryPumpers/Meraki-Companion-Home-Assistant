"""Brew activity from the existing App feed."""

from homeassistant.components.binary_sensor import BinarySensorEntity

from .const import DOMAIN
from .entity import MerakiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Brewing(hass.data[DOMAIN][entry.entry_id], entry, "brewing")])


class Brewing(MerakiEntity, BinarySensorEntity):
    _attr_name = "Brewing"

    @property
    def available(self):
        return self.live_available

    @property
    def is_on(self):
        return self.field(("live", "brewing"))
