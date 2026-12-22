"""Config flow for Flo Alerts."""

import asyncio
from typing import Any

import probatio as vol
from aioflo.errors import FloError
from aiohttp import ClientError
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_LOCATION

from . import locations
from .api import active_alerts
from .const import DOMAIN


class FloAlertsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure an existing Flo location."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select a configured Flo location."""
        available = locations(self.hass)
        if not available:
            return self.async_abort(reason="no_flo")
        errors = {}
        if user_input is not None:
            location = user_input[CONF_LOCATION]
            if location in available:
                await self.async_set_unique_id(location)
                self._abort_if_unique_id_configured()
                try:
                    async with asyncio.timeout(45):
                        await active_alerts(available[location][0], location)
                except (
                    TimeoutError,
                    FloError,
                    ClientError,
                    ValueError,
                    TypeError,
                    KeyError,
                ):
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_create_entry(
                        title="Flo Alerts", data={CONF_LOCATION: location}
                    )
            else:
                errors["base"] = "invalid_location"
        return self.async_show_form(
            errors=errors,
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_LOCATION): vol.In(list(available))}
            ),
        )
