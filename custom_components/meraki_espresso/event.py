"""Shot-saved event for automations. Existing history is not replayed on startup."""

from homeassistant.components.event import EventEntity

from .const import DOMAIN
from .entity import MerakiEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ShotSaved(hass.data[DOMAIN][entry.entry_id], entry, "shot_saved")])


class ShotSaved(MerakiEntity, EventEntity):
    _attr_name = "Shot saved"
    _attr_event_types = ["shot_saved"]

    def __init__(self, coordinator, entry, key):
        super().__init__(coordinator, entry, key)
        self.last_id = coordinator.data.get("last_saved")

    def _handle_coordinator_update(self):
        data = self.coordinator.data
        current = data.get("last_saved")
        if current and current != self.last_id:
            self._trigger_event(
                "shot_saved",
                {
                    "shot_id": current,
                    "brew_time": (data.get("last_shot") or {}).get("stop_elapsed"),
                    "settled_yield": (data.get("last_shot") or {}).get("settled_yield"),
                },
            )
        self.last_id = current
        super()._handle_coordinator_update()
