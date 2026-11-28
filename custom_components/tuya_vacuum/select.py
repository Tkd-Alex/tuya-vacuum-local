"""Global suction / water level selects."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TuyaVacuumConfigEntry
from .const import DP_SUCTION, DP_WATER, SUCTION_OPTIONS, WATER_OPTIONS
from .entity import TuyaVacuumEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: TuyaVacuumConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    async_add_entities([
        DpSelect(c, "suction", DP_SUCTION, SUCTION_OPTIONS, "mdi:fan"),
        DpSelect(c, "water_level", DP_WATER, WATER_OPTIONS, "mdi:water"),
    ])


class DpSelect(TuyaVacuumEntity, SelectEntity):
    def __init__(self, coordinator, key: str, dp: str, options: list[str], icon: str) -> None:
        super().__init__(coordinator, key)
        self._dp = dp
        self._attr_options = options
        self._attr_translation_key = key
        self._attr_icon = icon

    @property
    def current_option(self) -> str | None:
        v = self.coordinator.dps.get(self._dp)
        return v if v in self.options else None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_send({self._dp: option})
