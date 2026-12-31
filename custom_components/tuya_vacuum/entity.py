"""Base entity."""
from __future__ import annotations

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import TuyaVacuumCoordinator


class ConfigExtra:
    """Auxiliary entities: Configuration category, hidden by default."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_visible_default = False


class TuyaVacuumEntity(CoordinatorEntity[TuyaVacuumCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: TuyaVacuumCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or "Tuya Vacuum",
            manufacturer="Tuya",
            model="Laser vacuum",
        )

    @property
    def available(self) -> bool:
        return self.coordinator.available
