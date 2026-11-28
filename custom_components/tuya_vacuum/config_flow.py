"""Config flow for Tuya Vacuum Local."""
from __future__ import annotations

from typing import Any

import tinytuya
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback

from .const import (
    CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_DEVICE_ID, CONF_DEVICE_IP,
    CONF_DEVICE_KEY, CONF_DEVICE_VERSION, CONF_REGION, DOMAIN, REGIONS,
)

USER_SCHEMA = vol.Schema({
    vol.Required(CONF_DEVICE_ID): str,
    vol.Required(CONF_DEVICE_IP): str,
    vol.Required(CONF_DEVICE_KEY): str,
    vol.Optional(CONF_DEVICE_VERSION, default=3.3): vol.In([3.3, 3.4, 3.5]),
    vol.Optional(CONF_CLIENT_ID, default=""): str,
    vol.Optional(CONF_CLIENT_SECRET, default=""): str,
    vol.Optional(CONF_REGION, default="eu"): vol.In(list(REGIONS)),
})


def _probe(data: dict) -> bool:
    d = tinytuya.Device(data[CONF_DEVICE_ID], data[CONF_DEVICE_IP], data[CONF_DEVICE_KEY],
                        version=float(data[CONF_DEVICE_VERSION]))
    d.set_socketTimeout(5)
    st = d.status()
    return bool(st and "dps" in st)


class TuyaVacuumConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        errors = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_DEVICE_ID])
            self._abort_if_unique_id_configured()
            try:
                ok = await self.hass.async_add_executor_job(_probe, user_input)
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                return self.async_create_entry(title=f"Vacuum {user_input[CONF_DEVICE_IP]}", data=user_input)
            errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return TuyaVacuumOptionsFlow()


class TuyaVacuumOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        cur = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = vol.Schema({
            vol.Required(CONF_DEVICE_IP, default=cur.get(CONF_DEVICE_IP, "")): str,
            vol.Optional(CONF_CLIENT_ID, default=cur.get(CONF_CLIENT_ID, "")): str,
            vol.Optional(CONF_CLIENT_SECRET, default=cur.get(CONF_CLIENT_SECRET, "")): str,
            vol.Optional(CONF_REGION, default=cur.get(CONF_REGION, "eu")): vol.In(list(REGIONS)),
        })
        return self.async_show_form(step_id="init", data_schema=schema)
