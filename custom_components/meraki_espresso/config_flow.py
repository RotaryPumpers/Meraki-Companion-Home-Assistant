"""Connect to an installed Meraki Companion App."""

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AppClient, CannotConnect, InvalidAuth, validate_url
from .const import DEFAULT_URL, DOMAIN


class MerakiFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                url = validate_url(user_input["url"])
                client = AppClient(async_get_clientsession(self.hass), url, user_input["token"])
                data = await client.state()
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except (CannotConnect, ValueError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(data.get("instance_id", url))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Meraki Espresso", data={"url": url, "token": user_input["token"]}
                )
        return self.async_show_form(
            step_id="user",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("url", default=DEFAULT_URL): str,
                    vol.Required("token"): str,
                }
            ),
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            try:
                client = AppClient(async_get_clientsession(self.hass), entry.data["url"], user_input["token"])
                await client.state()
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={"token": user_input["token"]})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required("token"): str}),
            errors=errors,
        )
