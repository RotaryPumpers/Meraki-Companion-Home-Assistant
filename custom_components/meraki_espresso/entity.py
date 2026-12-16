"""Shared App device identity and freshness handling."""

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


class MerakiEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry, key):
        super().__init__(coordinator)
        self._attr_unique_id = entry.entry_id + "_" + key
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": "Meraki Espresso",
            "manufacturer": "Independent community integration",
            "model": "Secure Link App",
            "sw_version": coordinator.data.get("version"),
        }

    @property
    def live_available(self):
        data = self.coordinator.data
        return super().available and data.get("recording") and data.get("age") is not None and data["age"] < 3

    def field(self, path):
        value = self.coordinator.data
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        return value
