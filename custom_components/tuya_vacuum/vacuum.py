"""Vacuum entity."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.vacuum import (
    Segment, StateVacuumEntity, VacuumActivity, VacuumEntityFeature,
)
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TuyaVacuumConfigEntry, protocol
from .const import (
    DP_FAULT, DP_MODE, DP_PAUSE, DP_POWER_GO, DP_SEEK, DP_SUCTION, DP_WATER,
    STATUS_CLEANING, STATUS_DOCKED, STATUS_ERROR, STATUS_PAUSED, STATUS_RETURNING,
    FAN_SPEED_FROM_DP, FAN_SPEEDS,
)
from .entity import TuyaVacuumEntity

_LOGGER = logging.getLogger(__name__)

SUCTION_IN = vol.In(list(protocol.SUCTION_CODES))
WATER_IN = vol.In(list(protocol.WATER_CODES))

PASSES_IN = vol.All(vol.Coerce(int), vol.Range(min=1, max=5))

# Each setting is either one value for all rooms or a list with one value per room.
CLEAN_ROOMS_SCHEMA = {
    vol.Required("rooms"): vol.All(cv.ensure_list, [vol.Any(int, cv.string)], vol.Length(min=1)),
    vol.Optional("suction"): vol.Any(SUCTION_IN, [SUCTION_IN]),
    vol.Optional("water"): vol.Any(WATER_IN, [WATER_IN]),
    vol.Optional("passes"): vol.Any(PASSES_IN, [PASSES_IN]),
}
ROOM_PREFS_SCHEMA = {
    vol.Required("rooms"): vol.All(cv.ensure_list, [vol.Any(int, cv.string)], vol.Length(min=1)),
    vol.Optional("suction", default="normal"): SUCTION_IN,
    vol.Optional("water", default="off"): WATER_IN,
    vol.Optional("passes", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=5)),
    vol.Optional("carpet_boost", default=False): cv.boolean,
}
CLEAN_ZONE_SCHEMA = {
    vol.Required("zones"): list,
    vol.Optional("suction", default="normal"): SUCTION_IN,
    vol.Optional("water", default="off"): WATER_IN,
    vol.Optional("passes", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=5)),
    vol.Optional("carpet_boost", default=False): cv.boolean,
}

FEATURES = (
    VacuumEntityFeature.START
    | VacuumEntityFeature.PAUSE
    | VacuumEntityFeature.STOP
    | VacuumEntityFeature.RETURN_HOME
    | VacuumEntityFeature.FAN_SPEED
    | VacuumEntityFeature.LOCATE
    | VacuumEntityFeature.SEND_COMMAND
    | VacuumEntityFeature.STATE
    | VacuumEntityFeature.CLEAN_AREA
)


async def async_setup_entry(
    hass: HomeAssistant, entry: TuyaVacuumConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([TuyaVacuum(entry.runtime_data)])
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service("clean_rooms", CLEAN_ROOMS_SCHEMA, "async_clean_rooms")
    platform.async_register_entity_service("set_room_preferences", ROOM_PREFS_SCHEMA, "async_set_room_prefs")
    platform.async_register_entity_service("clean_zone", CLEAN_ZONE_SCHEMA, "async_clean_zone")
    platform.async_register_entity_service("refresh_map", {}, "async_refresh_map")
    platform.async_register_entity_service(
        "get_rooms", {}, "async_get_rooms", supports_response=SupportsResponse.ONLY)


def _parse_param_list(value: Any, n: int, mapping: dict[str, int], default: list[int]) -> list[int]:
    """Accept a single value or a per-room list; names or raw codes."""
    if value is None:
        return default
    values = value if isinstance(value, (list, tuple)) else [value]
    out = []
    for v in values:
        if isinstance(v, str) and v in mapping:
            out.append(mapping[v])
        else:
            out.append(int(v))
    if len(out) == 1:
        out *= n
    if len(out) != n:
        raise ServiceValidationError(f"Expected 1 or {n} values, got {len(out)}")
    return out


class TuyaVacuum(TuyaVacuumEntity, StateVacuumEntity):
    _attr_name = None
    _attr_supported_features = FEATURES
    _attr_fan_speed_list = list(FAN_SPEEDS)
    _attr_translation_key = "vacuum"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "vacuum")
        self._room_listener = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        @callback
        def _rooms_changed() -> None:
            self._check_segments_changed()

        self.coordinator.room_listeners.append(_rooms_changed)
        self.async_on_remove(lambda: self.coordinator.room_listeners.remove(_rooms_changed))

    @callback
    def _check_segments_changed(self) -> None:
        last = self.last_seen_segments if self.registry_entry else None
        if last is None:
            return
        current = {(s.id, s.name) for s in self._segments()}
        if current != {(s.id, s.name) for s in last}:
            self.async_create_segments_issue()

    # ── state ────────────────────────────────────────────────────

    @property
    def activity(self) -> VacuumActivity | None:
        st = self.coordinator.status
        if st is None:
            return None
        if st in STATUS_ERROR or self.coordinator.dps.get(DP_FAULT):
            return VacuumActivity.ERROR
        if st in STATUS_CLEANING:
            return VacuumActivity.CLEANING
        if st in STATUS_RETURNING:
            return VacuumActivity.RETURNING
        if st in STATUS_PAUSED:
            return VacuumActivity.PAUSED
        if st in STATUS_DOCKED:
            return VacuumActivity.DOCKED
        return VacuumActivity.IDLE

    @property
    def fan_speed(self) -> str | None:
        return FAN_SPEED_FROM_DP.get(self.coordinator.dps.get(DP_SUCTION))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        return {
            "status": c.status,
            "water_level": c.dps.get(DP_WATER),
            "cleaning_mode": c.cleaning_mode,
            "fault_code": c.dps.get(DP_FAULT),
            "rooms": {str(k): v.get("name") for k, v in sorted(c.rooms.items())},
            # Per-room preferences stored in the robot (used by the card as defaults).
            "room_settings": {
                str(k): {
                    "suction": protocol.SUCTION_NAMES.get(v.get("suction"), "normal"),
                    "water": protocol.WATER_NAMES.get(v.get("water"), "off"),
                    "passes": v.get("passes", 1),
                }
                for k, v in sorted(c.rooms.items())
            },
            "selected_rooms": [
                c.rooms.get(j.room_id, {}).get("name", str(j.room_id)) for j in c.last_selection
            ] if c.is_cleaning else [],
            # Room ids the robot is cleaning, in order (also when started from app/voice).
            "cleaning_rooms": [str(j.room_id) for j in c.last_selection] if c.is_cleaning else [],
        }

    # ── segments (native vacuum.clean_area) ──────────────────────

    def _segments(self) -> list[Segment]:
        return [
            Segment(id=str(rid), name=r.get("name", f"Room {rid}"))
            for rid, r in sorted(self.coordinator.rooms.items(), key=lambda i: i[1].get("order", i[0]))
        ]

    async def async_get_segments(self) -> list[Segment]:
        if not self.coordinator.rooms:
            await self.coordinator.async_refresh_map(force=True)
        return self._segments()

    async def async_clean_segments(self, segment_ids: list[str], **kwargs: Any) -> None:
        await self._clean([int(s) for s in segment_ids], {})

    # ── basic commands ───────────────────────────────────────────

    async def async_start(self) -> None:
        if self.coordinator.status in STATUS_PAUSED:
            await self.coordinator.async_send({DP_PAUSE: False})
        else:
            await self.coordinator.async_send({DP_POWER_GO: True})

    async def async_pause(self) -> None:
        await self.coordinator.async_send({DP_PAUSE: True})

    async def async_stop(self, **kwargs: Any) -> None:
        await self.coordinator.async_send({DP_POWER_GO: False})

    async def async_return_to_base(self, **kwargs: Any) -> None:
        mode = "goto_charge" if self.coordinator.standard_protocol else "chargego"
        await self.coordinator.async_send({DP_MODE: mode})

    async def async_locate(self, **kwargs: Any) -> None:
        await self.coordinator.async_send({DP_SEEK: True})

    async def async_set_fan_speed(self, fan_speed: str, **kwargs: Any) -> None:
        dp = FAN_SPEEDS.get(fan_speed, fan_speed if fan_speed in FAN_SPEED_FROM_DP else None)
        if dp is None:
            raise ServiceValidationError(f"fan_speed must be one of {list(FAN_SPEEDS)}")
        await self.coordinator.async_send({DP_SUCTION: dp})

    # ── room / zone cleaning ─────────────────────────────────────

    def _resolve(self, refs: list) -> list[int]:
        try:
            return [self.coordinator.resolve_room(r) for r in refs]
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    async def _clean(self, room_ids: list[int], opts: dict[str, Any]) -> None:
        if not room_ids:
            raise ServiceValidationError("No rooms given")
        c = self.coordinator
        n = len(room_ids)
        jobs = [c.room_defaults(r) for r in room_ids]
        suction = _parse_param_list(opts.get("suction"), n, protocol.SUCTION_CODES, [j.suction for j in jobs])
        water = _parse_param_list(opts.get("water"), n, protocol.WATER_CODES, [j.water for j in jobs])
        passes = _parse_param_list(opts.get("passes"), n, {}, [j.passes for j in jobs])
        for i, j in enumerate(jobs):
            j.suction, j.water, j.passes = suction[i], water[i], passes[i]
        # Cleaning-mode select (used by voice assistants / Matter) overrides
        # the room preferences unless explicit values were given.
        mode = c.cleaning_mode
        for j in jobs:
            if mode == "vacuum" and opts.get("water") is None:
                j.water = 0
            elif mode in ("mop", "vacuum_and_mop") and opts.get("water") is None and j.water == 0:
                j.water = 2
            if mode == "mop" and opts.get("suction") is None:
                j.suction = 1
        _LOGGER.info("Room clean: %s", jobs)
        await c.async_clean_rooms(
            jobs,
            set_suction=opts.get("suction") is not None or mode == "mop",
            set_water=opts.get("water") is not None or mode != "auto",
        )

    async def async_clean_rooms(self, rooms: list, **opts: Any) -> None:
        await self._clean(self._resolve(rooms), opts)

    async def async_set_room_prefs(self, rooms: list, suction: str, water: str,
                                   passes: int, carpet_boost: bool) -> None:
        jobs = [
            protocol.RoomJob(rid, protocol.SUCTION_CODES[suction], protocol.WATER_CODES[water],
                             passes, carpet_boost)
            for rid in self._resolve(rooms)
        ]
        await self.coordinator.async_send_frame(protocol.build_room_prefs(jobs))
        for j in jobs:
            self.coordinator.rooms.setdefault(j.room_id, {}).update(
                suction=j.suction, water=j.water, passes=j.passes)

    async def async_clean_zone(self, zones: list, suction: str, water: str,
                               passes: int, carpet_boost: bool) -> None:
        polys: list[list[tuple[int, int]]] = []
        for z in zones:
            if len(z) == 4 and not isinstance(z[0], (list, tuple)):
                x1, y1, x2, y2 = (int(v) for v in z)
                polys.append([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])
            else:
                polys.append([(int(p[0]), int(p[1])) for p in z])
        if not polys:
            raise ServiceValidationError("No zones given")
        await self.coordinator.async_send_frame(protocol.build_zone_clean(
            polys, protocol.SUCTION_CODES[suction], protocol.WATER_CODES[water], passes, carpet_boost))

    async def async_refresh_map(self) -> None:
        await self.coordinator.async_refresh_map(force=True)

    async def async_get_rooms(self) -> dict:
        c = self.coordinator
        return {"rooms": [
            {"id": rid, "name": r.get("name"), "order": r.get("order"),
             "suction": protocol.SUCTION_NAMES.get(r.get("suction")),
             "water": protocol.WATER_NAMES.get(r.get("water")), "passes": r.get("passes")}
            for rid, r in sorted(c.rooms.items())
        ]}

    async def async_send_command(self, command: str, params: dict | list | None = None, **kwargs: Any) -> None:
        """Compatibility with map cards (xiaomi-vacuum-map-card etc.)."""
        p = params if isinstance(params, dict) else {}
        if command in ("clean_rooms", "app_segment_clean", "clean_segment"):
            rooms = p.get("rooms", p.get("segments", params if isinstance(params, list) else []))
            await self._clean(self._resolve(rooms), p)
        elif command == "clean_zone":
            await self.async_clean_zone(
                p.get("zones", p.get("corners", [])), p.get("suction", "normal"),
                p.get("water", "off"), int(p.get("passes", 1)), bool(p.get("carpet_boost", False)))
        elif command in ("clean_spot", "goto"):
            await self.coordinator.async_send_frame(protocol.build_spot_clean(
                int(p["x"]), int(p["y"]),
                protocol.SUCTION_CODES.get(p.get("suction", "normal"), 2),
                protocol.WATER_CODES.get(p.get("water", "off"), 0)))
        elif command == "resume":
            await self.coordinator.async_send_frame(protocol.frame(protocol.CMD_RESUME))
        elif command == "raw":
            await self.coordinator.async_send_frame(bytes.fromhex(str(p["hex"]).replace(" ", "")))
        else:
            raise HomeAssistantError(f"Unknown command {command}")
