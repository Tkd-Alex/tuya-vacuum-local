"""Voice volume (standard protocol)."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity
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
    async_add_entities([VolumeNumber(c)])


class VolumeNumber(ConfigExtra, TuyaVacuumEntity, NumberEntity):
    _attr_translation_key = "volume"
    _attr_icon = "mdi:volume-high"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "volume")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.dps.get("26")

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_send({"26": int(value)})
