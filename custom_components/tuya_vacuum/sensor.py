"""Sensors."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfArea, UnitOfTime, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TuyaVacuumConfigEntry
from .const import (
    DP_BATTERY, DP_CLEAN_AREA, DP_CLEAN_TIME, DP_EDGE_BRUSH, DP_FAULT, DP_FILTER,
    DP_MOP, DP_ROLL_BRUSH, DP_STATUS, DP_TOTAL_AREA, DP_TOTAL_COUNT, DP_TOTAL_TIME,
)
from .entity import TuyaVacuumEntity


@dataclass(frozen=True, kw_only=True)
class VacSensorDescription(SensorEntityDescription):
    value_fn: Callable[[dict[str, Any]], Any]


def _dp(dp: str) -> Callable[[dict[str, Any]], Any]:
    return lambda d: d.get(dp)


def _hours(dp: str) -> Callable[[dict[str, Any]], Any]:
    return lambda d: round(d[dp] / 60, 1) if d.get(dp) is not None else None


SENSORS = (
    VacSensorDescription(key="battery", translation_key="battery", device_class=SensorDeviceClass.BATTERY,
                         native_unit_of_measurement=PERCENTAGE, state_class=SensorStateClass.MEASUREMENT,
                         value_fn=_dp(DP_BATTERY)),
    VacSensorDescription(key="status", translation_key="status", value_fn=_dp(DP_STATUS)),
    VacSensorDescription(key="clean_area", translation_key="clean_area", native_unit_of_measurement=UnitOfArea.SQUARE_METERS,
                         state_class=SensorStateClass.MEASUREMENT, value_fn=_dp(DP_CLEAN_AREA)),
    VacSensorDescription(key="clean_time", translation_key="clean_time", native_unit_of_measurement=UnitOfTime.MINUTES,
                         device_class=SensorDeviceClass.DURATION, state_class=SensorStateClass.MEASUREMENT,
                         value_fn=_dp(DP_CLEAN_TIME)),
    VacSensorDescription(key="fault", translation_key="fault", entity_category=EntityCategory.DIAGNOSTIC,
                         value_fn=_dp(DP_FAULT)),
    VacSensorDescription(key="total_area", translation_key="total_area", native_unit_of_measurement=UnitOfArea.SQUARE_METERS,
                         state_class=SensorStateClass.TOTAL_INCREASING, entity_category=EntityCategory.DIAGNOSTIC,
                         value_fn=_dp(DP_TOTAL_AREA)),
    VacSensorDescription(key="total_count", translation_key="total_count", state_class=SensorStateClass.TOTAL_INCREASING,
                         entity_category=EntityCategory.DIAGNOSTIC, value_fn=_dp(DP_TOTAL_COUNT)),
    VacSensorDescription(key="total_time", translation_key="total_time", native_unit_of_measurement=UnitOfTime.MINUTES,
                         device_class=SensorDeviceClass.DURATION, state_class=SensorStateClass.TOTAL_INCREASING,
                         entity_category=EntityCategory.DIAGNOSTIC, value_fn=_dp(DP_TOTAL_TIME)),
    VacSensorDescription(key="edge_brush", translation_key="edge_brush", native_unit_of_measurement=UnitOfTime.HOURS,
                         entity_category=EntityCategory.DIAGNOSTIC, value_fn=_hours(DP_EDGE_BRUSH)),
    VacSensorDescription(key="roll_brush", translation_key="roll_brush", native_unit_of_measurement=UnitOfTime.HOURS,
                         entity_category=EntityCategory.DIAGNOSTIC, value_fn=_hours(DP_ROLL_BRUSH)),
    VacSensorDescription(key="filter", translation_key="filter", native_unit_of_measurement=UnitOfTime.HOURS,
                         entity_category=EntityCategory.DIAGNOSTIC, value_fn=_hours(DP_FILTER)),
    VacSensorDescription(key="mop", translation_key="mop", native_unit_of_measurement=UnitOfTime.HOURS,
                         entity_category=EntityCategory.DIAGNOSTIC, value_fn=_hours(DP_MOP)),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: TuyaVacuumConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(VacSensor(entry.runtime_data, d) for d in SENSORS)


CONSUMABLE_DPS = {"edge_brush": DP_EDGE_BRUSH, "roll_brush": DP_ROLL_BRUSH,
                  "filter": DP_FILTER, "mop": DP_MOP}


class VacSensor(TuyaVacuumEntity, SensorEntity):
    entity_description: VacSensorDescription

    def __init__(self, coordinator, description: VacSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        # Standard-protocol models already report the consumables in hours.
        dp = CONSUMABLE_DPS.get(self.entity_description.key)
        if dp and self.coordinator.standard_protocol:
            return self.coordinator.dps.get(dp)
        return self.entity_description.value_fn(self.coordinator.dps)
