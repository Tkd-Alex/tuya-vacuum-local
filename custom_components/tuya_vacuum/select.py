"""Global suction / water level selects."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import TuyaVacuumConfigEntry
from .const import CLEANING_MODES, DP_SUCTION, DP_WATER, SUCTION_OPTIONS, WATER_OPTIONS
from .entity import TuyaVacuumEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: TuyaVacuumConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    async_add_entities([
        DpSelect(c, "suction", DP_SUCTION, SUCTION_OPTIONS, "mdi:fan"),
        DpSelect(c, "water_level", DP_WATER, WATER_OPTIONS, "mdi:water"),
        CleaningModeSelect(c),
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


class CleaningModeSelect(TuyaVacuumEntity, SelectEntity, RestoreEntity):
    """Vacuum / mop / both — applied to room cleaning and global DPs.

    The entity id contains ``cleaning_mode`` so Matter bridges (HAMH)
    auto-detect it.
    """

    _attr_translation_key = "cleaning_mode"
    _attr_options = CLEANING_MODES
    _attr_icon = "mdi:robot-vacuum-variant"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "cleaning_mode")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) and last.state in CLEANING_MODES:
            self.coordinator.cleaning_mode = last.state

    @property
    def current_option(self) -> str:
        return self.coordinator.cleaning_mode

    async def async_select_option(self, option: str) -> None:
        self.coordinator.cleaning_mode = option
        # Also apply to whole-home cleaning (global DPs).
        if option == "vacuum":
            await self.coordinator.async_send({DP_WATER: "closed"})
        elif option == "vacuum_and_mop" and self.coordinator.dps.get(DP_WATER) in (None, "closed"):
            await self.coordinator.async_send({DP_WATER: "middle"})
        elif option == "mop":
            dps = {DP_SUCTION: "gentle"}
            if self.coordinator.dps.get(DP_WATER) in (None, "closed"):
                dps[DP_WATER] = "middle"
            await self.coordinator.async_send(dps)
        self.async_write_ha_state()
