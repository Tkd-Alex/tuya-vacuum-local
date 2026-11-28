"""Tuya Vacuum Local — room/zone cleaning and maps for Tuya laser vacuums."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import TuyaVacuumCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.VACUUM, Platform.IMAGE, Platform.SENSOR, Platform.BUTTON, Platform.SELECT]

type TuyaVacuumConfigEntry = ConfigEntry[TuyaVacuumCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: TuyaVacuumConfigEntry) -> bool:
    coordinator = TuyaVacuumCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: TuyaVacuumConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_stop()
    return ok
