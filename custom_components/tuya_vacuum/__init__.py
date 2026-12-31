"""Tuya Vacuum Local — room/zone cleaning and maps for Tuya laser vacuums."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .coordinator import TuyaVacuumCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.VACUUM, Platform.IMAGE, Platform.SENSOR, Platform.BUTTON, Platform.SELECT,
             Platform.SWITCH, Platform.NUMBER]
STATIC_URL = "/tuya_vacuum_static"
CARD_JS = "tuya-vacuum-card.js"
PANEL_URL = "tuya-vacuum"

type TuyaVacuumConfigEntry = ConfigEntry[TuyaVacuumCoordinator]


async def _async_register_frontend(hass: HomeAssistant) -> str:
    """Serve the card JS and load it on every dashboard (no manual resource)."""
    data = hass.data.setdefault(DOMAIN, {})
    if "card_url" not in data:
        manifest = Path(__file__).parent / "manifest.json"
        version = json.loads(await hass.async_add_executor_job(manifest.read_text))["version"]
        await hass.http.async_register_static_paths([
            StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=False)
        ])
        data["card_url"] = f"{STATIC_URL}/{CARD_JS}?v={version}"
        frontend.add_extra_js_url(hass, data["card_url"])
    return data["card_url"]


async def async_setup_entry(hass: HomeAssistant, entry: TuyaVacuumConfigEntry) -> bool:
    coordinator = TuyaVacuumCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    card_url = await _async_register_frontend(hass)
    vacuum_id = er.async_get(hass).async_get_entity_id("vacuum", DOMAIN, f"{entry.entry_id}_vacuum")
    if vacuum_id and PANEL_URL not in hass.data.get("frontend_panels", {}):
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL,
            webcomponent_name="tuya-vacuum-panel",
            module_url=card_url,
            sidebar_title=entry.title or "Vacuum",
            sidebar_icon="mdi:robot-vacuum",
            config={"entity_id": vacuum_id},
            require_admin=False,
        )
        hass.data[DOMAIN]["panel_entry"] = entry.entry_id
    return True


async def _async_reload(hass: HomeAssistant, entry: TuyaVacuumConfigEntry) -> None:
    coordinator = entry.runtime_data
    if coordinator._skip_reload:  # IP/key self-update: the link already uses it
        coordinator._skip_reload = False
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: TuyaVacuumConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_stop()
        if hass.data.get(DOMAIN, {}).get("panel_entry") == entry.entry_id:
            frontend.async_remove_panel(hass, PANEL_URL)
            hass.data[DOMAIN].pop("panel_entry")
    return ok
