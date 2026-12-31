"""Binary protocol carried on DP15 (``command_trans``).

Every frame is ``AA <len_hi> <len_lo> <cmd> <payload…> <checksum>`` where
``len`` counts ``cmd`` + payload and ``checksum = sum(cmd + payload) & 0xFF``.

Commands sent by the app are EVEN, the robot answers/reports with cmd + 1:

    0x15 → 0x53   query current room selection
    0x4C → 0x4D   resume / session query
    0x50 → 0x51   store per-room cleaning preferences ("Piano di pulizia")
    0x52 → 0x53   select rooms AND start room cleaning (one frame, no DP1)
    0x54 → 0x55   zone cleaning (starts immediately)
    0x56 → 0x57   go-to / spot cleaning (starts immediately)
    0x38 → 0x39   restricted (no-go) zones

Verified on a Philips HomeRun 3000 Aqua (XU3100, Tuya product wmxapn5hrbtuaw36).
"""
from __future__ import annotations

import base64
import struct
from dataclasses import dataclass

CMD_ROOM_PREFS = 0x50
CMD_ROOM_PREFS_REPORT = 0x51
CMD_ROOM_CLEAN = 0x52
CMD_ROOM_CLEAN_REPORT = 0x53
CMD_ZONE_CLEAN = 0x54
CMD_ZONE_REPORT = 0x55
CMD_SPOT_CLEAN = 0x56
CMD_SPOT_REPORT = 0x57
CMD_RESUME = 0x4C
CMD_NOGO = 0x38
CMD_NOGO_REPORT = 0x39

# Per-room suction / water as used inside the binary frames.
SUCTION_CODES = {"gentle": 1, "normal": 2, "strong": 3, "max": 4}
WATER_CODES = {"off": 0, "low": 1, "medium": 2, "high": 3}
SUCTION_NAMES = {v: k for k, v in SUCTION_CODES.items()}
WATER_NAMES = {v: k for k, v in WATER_CODES.items()}
PASSES_CHOICES = (1, 2, 3, 4, 5)


@dataclass
class RoomJob:
    """One room to clean with its settings."""

    room_id: int
    suction: int = 2  # 1..4
    water: int = 0  # 0..3
    passes: int = 1  # 1..5
    carpet_boost: bool = False


def frame(cmd: int, payload: list[int] | bytes = ()) -> bytes:
    data = bytes([cmd]) + bytes(payload)
    return bytes([0xAA, len(data) >> 8, len(data) & 0xFF]) + data + bytes([sum(data) & 0xFF])


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def build_room_clean(jobs: list[RoomJob]) -> bytes:
    """0x52 — select rooms (in cleaning order) and start immediately.

    The trailing ``FF 00 FF 01`` must match the official app byte for byte:
    sending ``00 00 FF 01`` makes the robot drop the selection right after
    relocalisation and return to the dock (verified 2026-11-28).
    Carpet boost is not part of this frame; store it with ``build_room_prefs``.
    """
    payload = [0x01, len(jobs)]
    for j in jobs:
        payload += [
            j.room_id & 0xFF, 0x05, 0x00, 0x02, 0x00,
            max(0, min(4, j.passes - 1)),
            max(1, min(4, j.suction)),
            max(0, min(3, j.water)),
            0xFF, 0x00, 0xFF, 0x01,
        ]
    return frame(CMD_ROOM_CLEAN, payload)


def build_room_clean_std(room_ids: list[int], passes: int = 1) -> bytes:
    """0x14 - standard Tuya room selection (Liectroux X6). Only selects; DP4 starts."""
    return frame(0x14, [max(1, min(5, passes)), len(room_ids)] + [r & 0xFF for r in room_ids])


def build_room_prefs(jobs: list[RoomJob]) -> bytes:
    """0x50 — persist per-room preferences in the robot (does not start)."""
    payload = [0x01, len(jobs)]
    for j in jobs:
        payload += [
            j.room_id & 0xFF, 0x05, 0x00,
            max(0, min(4, j.passes - 1)),
            max(1, min(4, j.suction)),
            max(0, min(3, j.water)),
            0xFF, 0xFF, 0x01,
            0x01 if j.carpet_boost else 0x00,
        ]
    return frame(CMD_ROOM_PREFS, payload)


def build_zone_clean(
    zones: list[list[tuple[int, int]]],
    suction: int = 2,
    water: int = 0,
    passes: int = 1,
    carpet_boost: bool = False,
) -> bytes:
    """0x54 — clean one or more polygons (robot coordinates, 1 unit = 5 mm)."""
    payload = [0x01, len(zones)]
    for corners in zones:
        payload.append(len(corners))
        for x, y in corners:
            payload += list(struct.pack(">hh", int(x), int(y)))
        payload += [
            0x05, 0x00, 0x00, 0x00,
            max(0, min(4, passes - 1)),
            max(1, min(4, suction)),
            max(0, min(3, water)),
            0xFF, 0x00, 0xFF,
            0x01 if carpet_boost else 0x00,
        ]
    return frame(CMD_ZONE_CLEAN, payload)


def build_spot_clean(x: int, y: int, suction: int = 2, water: int = 0) -> bytes:
    """0x56 — go to a point and spot-clean (same layout as the 0x57 report)."""
    payload = [0x01] + list(struct.pack(">hh", int(x), int(y))) + [
        0x05, 0x00, 0x00, 0x00, 0x00,
        max(1, min(4, suction)), max(0, min(3, water)),
        0xFF, 0xFF, 0xFF, 0x01,
    ]
    return frame(CMD_SPOT_CLEAN, payload)


def iter_frames(raw: bytes):
    """Yield (cmd, payload) for every valid AA frame in a DP15 value."""
    i = 0
    while i + 4 <= len(raw):
        if raw[i] != 0xAA:
            i += 1
            continue
        length = (raw[i + 1] << 8) | raw[i + 2]
        end = i + 3 + length  # index of the checksum byte
        if length == 0 or end >= len(raw):
            i += 1
            continue
        data = raw[i + 3:end]
        if sum(data) & 0xFF == raw[end]:
            yield data[0], data[1:]
            i = end + 1
        else:
            i += 1


def parse_room_selection(payload: bytes) -> list[RoomJob]:
    """Parse a 0x53 report (12-byte blocks; passes are 1-based here)."""
    jobs = []
    if len(payload) < 2:
        return jobs
    count = payload[1]
    for n in range(count):
        blk = payload[2 + n * 12: 2 + (n + 1) * 12]
        if len(blk) < 12:
            break
        jobs.append(RoomJob(
            room_id=blk[0], passes=max(1, blk[5]), suction=blk[6],
            water=blk[7], carpet_boost=bool(blk[8] == 1),
        ))
    return jobs


def parse_nogo_zones(payload: bytes) -> list[dict]:
    """Parse a 0x39 report: ``01 <n> { <type> <n_pts> (x:i16 y:i16)×n_pts } × n``.

    Points use the path convention (see map_decoder.VacuumMap.to_cell).
    ``type`` 0 = no-go (observed); other values are kept as-is.
    """
    zones: list[dict] = []
    if len(payload) < 2:
        return zones
    count, p = payload[1], 2
    for _ in range(count):
        if p + 2 > len(payload):
            break
        ztype, npts = payload[p], payload[p + 1]
        p += 2
        pts = []
        for _ in range(npts):
            if p + 4 > len(payload):
                break
            pts.append(struct.unpack(">hh", payload[p:p + 4]))
            p += 4
        zones.append({"type": ztype, "points": pts})
    return zones
