"""Meraki Espresso local App integration."""

from homeassistant.const import Platform
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AppClient
from .const import DOMAIN
from .coordinator import MerakiCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON, Platform.EVENT]


async def async_setup_entry(hass, entry):
    client = AppClient(async_get_clientsession(hass), entry.data["url"], entry.data["token"])
    coordinator = MerakiCoordinator(hass, client, entry)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise
    coordinator.task = entry.async_create_background_task(hass, coordinator.listen(), "Meraki App events")
    return True


async def async_unload_entry(hass, entry):
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.close()
        return True
    return False
