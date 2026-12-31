"""Do not disturb and resume-cleaning switches (standard protocol)."""
from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TuyaVacuumConfigEntry
from .entity import ConfigExtra, TuyaVacuumEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: TuyaVacuumConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    if not c.standard_protocol:
        return
    async_add_entities([
        DpSwitch(c, "do_not_disturb", "25", "mdi:minus-circle-outline"),
        DpSwitch(c, "resume_cleaning", "27", "mdi:battery-sync"),
    ])


class DpSwitch(ConfigExtra, TuyaVacuumEntity, SwitchEntity):
    def __init__(self, coordinator, key: str, dp: str, icon: str) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._attr_icon = icon
        self._dp = dp

    @property
    def is_on(self) -> bool | None:
        v = self.coordinator.dps.get(self._dp)
        return None if v is None else bool(v)

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_send({self._dp: True})

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_send({self._dp: False})
