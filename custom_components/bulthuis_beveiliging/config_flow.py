"""Config flow: één keer toevoegen, geen vragen."""
from homeassistant.config_entries import ConfigFlow

from .const import DOMAIN


class BulthuisBeveiligingFlow(ConfigFlow, domain=DOMAIN):
    """Bulthuis Beveiliging toevoegen."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Direct aanmaken."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Bulthuis Beveiliging", data={})
