"""Config flow for Tuya Vacuum Local."""
from __future__ import annotations

from typing import Any

import tinytuya
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback

from .const import (
    CONF_CLIENT_ID, CONF_CLIENT_SECRET, CONF_DEVICE_ID, CONF_DEVICE_IP,
    CONF_DEVICE_KEY, CONF_DEVICE_VERSION, CONF_P2P_PASSWORD, CONF_REGION, CONF_STANDARD_PROTOCOL, DOMAIN, REGIONS,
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


def _cloud_name(data: dict) -> str | None:
    """Fetch the device name from Tuya Cloud (optional)."""
    import hashlib, hmac, time
    import requests
    from .const import REGIONS
    cid, secret = data.get(CONF_CLIENT_ID), data.get(CONF_CLIENT_SECRET)
    if not cid or not secret:
        return None
    base = REGIONS.get(data.get(CONF_REGION, "eu"), REGIONS["eu"])

    def sign(path: str, token: str = "") -> dict:
        ts = str(int(time.time() * 1000))
        s2s = "\n".join(["GET", hashlib.sha256(b"").hexdigest(), "", path])
        sg = hmac.new(secret.encode(), (cid + token + ts + s2s).encode(), hashlib.sha256).hexdigest().upper()
        return {"client_id": cid, "sign": sg, "t": ts, "sign_method": "HMAC-SHA256", "access_token": token}

    p = "/v1.0/token?grant_type=1"
    token = requests.get(base + p, headers=sign(p), timeout=10).json()["result"]["access_token"]
    p = f"/v1.0/devices/{data[CONF_DEVICE_ID]}"
    return requests.get(base + p, headers=sign(p, token), timeout=10).json().get("result", {}).get("name")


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
                try:
                    name = await self.hass.async_add_executor_job(_cloud_name, user_input)
                except Exception:  # noqa: BLE001
                    name = None
                return self.async_create_entry(title=name or "Robot vacuum", data=user_input)
            errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return TuyaVacuumOptionsFlow()


class TuyaVacuumOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        cur = {**self.config_entry.data, **self.config_entry.options}
        errors = {}
        if user_input is not None:
            pw = user_input.get(CONF_P2P_PASSWORD, "").strip()
            if pw and not (len(pw) == 8 and all(ch in "0123456789abcdefABCDEF" for ch in pw)):
                errors[CONF_P2P_PASSWORD] = "invalid_p2p_password"
            else:
                return self.async_create_entry(data={**user_input, CONF_P2P_PASSWORD: pw.lower()})
        schema = vol.Schema({
            vol.Required(CONF_DEVICE_IP, default=cur.get(CONF_DEVICE_IP, "")): str,
            vol.Optional(CONF_CLIENT_ID, default=cur.get(CONF_CLIENT_ID, "")): str,
            vol.Optional(CONF_CLIENT_SECRET, default=cur.get(CONF_CLIENT_SECRET, "")): str,
            vol.Optional(CONF_REGION, default=cur.get(CONF_REGION, "eu")): vol.In(list(REGIONS)),
            vol.Optional(CONF_P2P_PASSWORD, default=cur.get(CONF_P2P_PASSWORD, "")): str,
            vol.Optional(CONF_STANDARD_PROTOCOL, default=cur.get(CONF_STANDARD_PROTOCOL, False)): bool,
        })
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
