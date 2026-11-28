"""One "clean <room>" button per room on the map (easy automations / voice)."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TuyaVacuumConfigEntry, protocol
from .entity import TuyaVacuumEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: TuyaVacuumConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    known: set[int] = set()

    @callback
    def _add_new() -> None:
        new = [rid for rid in coordinator.rooms if rid not in known]
        known.update(new)
        if new:
            async_add_entities(RoomCleanButton(coordinator, rid) for rid in new)

    _add_new()
    coordinator.room_listeners.append(_add_new)
    entry.async_on_unload(lambda: coordinator.room_listeners.remove(_add_new))


class RoomCleanButton(TuyaVacuumEntity, ButtonEntity):
    _attr_translation_key = "clean_room"
    _attr_icon = "mdi:robot-vacuum"

    def __init__(self, coordinator, room_id: int) -> None:
        super().__init__(coordinator, f"clean_room_{room_id}")
        self._room_id = room_id

    @property
    def room_name(self) -> str:
        return self.coordinator.rooms.get(self._room_id, {}).get("name", f"Room {self._room_id}")

    @property
    def translation_placeholders(self) -> dict[str, str]:
        return {"room": self.room_name}

    @property
    def extra_state_attributes(self) -> dict:
        return {"room_id": self._room_id, "room_name": self.room_name}

    async def async_press(self) -> None:
        job = self.coordinator.room_defaults(self._room_id)
        await self.coordinator.async_send_frame(protocol.build_room_clean([job]))
