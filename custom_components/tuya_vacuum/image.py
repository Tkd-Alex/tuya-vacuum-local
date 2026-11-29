"""Map image entity."""
from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TuyaVacuumConfigEntry
from .entity import TuyaVacuumEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: TuyaVacuumConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([MapImage(entry.runtime_data)])


class MapImage(TuyaVacuumEntity, ImageEntity):
    _attr_translation_key = "map"
    _attr_content_type = "image/png"
    _unrecorded_attributes = frozenset(
        {"calibration_points", "rooms", "image_size", "charger_px", "vacuum_position"})

    def __init__(self, coordinator) -> None:
        TuyaVacuumEntity.__init__(self, coordinator, "map")
        ImageEntity.__init__(self, coordinator.hass)
        self._stamp = 0.0

    @property
    def available(self) -> bool:
        return self.coordinator.map_image is not None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._handle_coordinator_update()

    @callback
    def _handle_coordinator_update(self) -> None:
        if self.coordinator.map_updated != self._stamp:
            self._stamp = self.coordinator.map_updated
            self._attr_image_last_updated = datetime.fromtimestamp(self._stamp, timezone.utc)
        super()._handle_coordinator_update()

    @property
    def extra_state_attributes(self) -> dict:
        c = self.coordinator
        meta = dict(c.map_meta)
        meta["live"] = c.live_active
        if c.path_time:
            meta["path_time"] = datetime.fromtimestamp(c.path_time, timezone.utc).isoformat()
        if c.robot_position:
            meta["vacuum_position"] = {"x": c.robot_position[0], "y": c.robot_position[1]}
        return meta

    async def async_image(self) -> bytes | None:
        return self.coordinator.map_image
