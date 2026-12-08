"""Config flow: één keer toevoegen; GitHub-sleutel (alleen lezen) en automatisch bijwerken in de opties."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import AUTO, DOMAIN, TOKEN


def _schema(token: str = "", auto: bool = False) -> vol.Schema:
    return vol.Schema({
        vol.Optional(TOKEN, default=token): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        vol.Optional(AUTO, default=auto): bool,
    })


class BulthuisBeveiligingFlow(ConfigFlow, domain=DOMAIN):
    """Bulthuis Beveiliging toevoegen."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Bulthuis Beveiliging", data={}, options=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema())

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return BulthuisOpties()


class BulthuisOpties(OptionsFlow):
    """Sleutel en automatisch bijwerken aanpassen."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        o = self.config_entry.options
        return self.async_show_form(step_id="init", data_schema=_schema(o.get(TOKEN, ""), o.get(AUTO, False)))
