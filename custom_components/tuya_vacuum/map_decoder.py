"""Decoder / renderer for Tuya laser-vacuum map files (``app_map``).

File layout (all big endian)::

    header (24 bytes, 12 × uint16)
        [0] version  [1] map id   [2] width  [3] height
        [4] origin x [5] origin y [6] resolution (cm per cell)
        [7] charger x [8] charger y   (cell units × 10)
        [9..10] uncompressed size (uint32)  [11] compressed size
    LZ4 block  → width*height grid  +  room table
    optional path section (13-byte header, uint16 count at [7:9], int16 x,y pairs)

Grid cells: ``room_id << 2`` for rooms, 0xF4 floor without room, 0xF9 wall,
0xFF unknown.  Robot coordinates (1 unit = 5 mm) map to cells as
``col = (x + ox) / upc`` and ``row = (oy - y) / upc`` with ``upc = res * 2``.
"""
from __future__ import annotations

import io
import logging
import os
import struct
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

_LOGGER = logging.getLogger(__name__)

CELL_UNKNOWN = 0xFF
CELL_FLOOR = 0xF4
CELL_WALL = 0xF9

ROOM_COLORS = [
    (171, 199, 247), (247, 190, 165), (190, 226, 170), (240, 186, 222),
    (205, 186, 245), (250, 222, 150), (160, 222, 220), (236, 170, 170),
]


def lz4_block_decompress(src: bytes, size: int) -> bytes:
    """Minimal LZ4 block decoder (no external dependency)."""
    dst = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        dst += src[i:i + lit]
        i += lit
        if i >= n or len(dst) >= size:
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        mlen = (token & 0x0F) + 4
        if mlen == 19:
            while True:
                b = src[i]
                i += 1
                mlen += b
                if b != 255:
                    break
        start = len(dst) - off
        if off >= mlen:
            dst += dst[start:start + mlen]
        else:
            for k in range(mlen):
                dst.append(dst[start + k])
    return bytes(dst[:size])


@dataclass
class Room:
    room_id: int
    name: str
    order: int
    passes: int = 1
    suction: int = 2
    water: int = 0
    center_px: tuple[int, int] | None = None  # in rendered image pixels
    center: tuple[int, int] | None = None  # robot coordinates
    # Outline as stored by the app, in (row, col) cell units.
    outline: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class VacuumMap:
    width: int
    height: int
    origin_x: int
    origin_y: int
    resolution: int
    charger: tuple[float, float]  # cells
    grid: bytes
    rooms: dict[int, Room] = field(default_factory=dict)
    path: list[tuple[int, int]] = field(default_factory=list)

    @property
    def upc(self) -> int:
        """Robot units per cell."""
        # tenths of a cell, like the charger position; equals the former
        # resolution * 2 when resolution is 5 (the X6 reports 4)
        return 10

    def to_cell(self, x: float, y: float) -> tuple[float, float]:
        return (x + self.origin_x) / self.upc, (self.origin_y - y) / self.upc

    def to_robot(self, col: float, row: float) -> tuple[int, int]:
        return round(col * self.upc - self.origin_x), round(self.origin_y - row * self.upc)


def _parse_rooms(table: bytes, origin_x: int, origin_y: int, upc: int) -> list[Room]:
    rooms: list[Room] = []
    if len(table) < 2:
        return rooms
    count, p = table[1], 2
    for _ in range(count):
        if p + 47 > len(table):
            break
        rid, order = struct.unpack(">HH", table[p:p + 4])
        misc = table[p + 4:p + 26]
        nlen = table[p + 26]
        name = table[p + 27:p + 27 + min(nlen, 19)].decode("utf-8", "replace")
        vcount = table[p + 46]
        verts = [struct.unpack(">hh", table[p + 47 + 4 * i:p + 51 + 4 * i]) for i in range(vcount)]
        p += 47 + 4 * vcount
        # Outline vertices use (a, b) with row = (a + oy)/upc, col = (b + ox)/upc
        # (verified against the grid; differs from the path convention).
        outline = [((a + origin_y) / upc, (b + origin_x) / upc) for a, b in verts]
        rooms.append(Room(
            room_id=rid, name=name or f"Room {rid}", order=order,
            passes=misc[6] + 1, suction=misc[7] or 2, water=misc[8], outline=outline,
        ))
    return rooms


def parse_map(raw: bytes) -> VacuumMap:
    if len(raw) < 24:
        raise ValueError("map file too short")
    h = struct.unpack(">12H", raw[:24])
    width, height = h[2], h[3]
    total = (h[9] << 16) | h[10]
    clen = h[11]
    if not width or not height or not clen:
        raise ValueError(f"invalid map header {h}")
    data = lz4_block_decompress(raw[24:24 + clen], total)
    grid = data[:width * height]
    vmap = VacuumMap(
        width=width, height=height, origin_x=h[4], origin_y=h[5],
        resolution=h[6] or 5, charger=(h[7] / 10, h[8] / 10), grid=grid,
    )
    used = {v >> 2 for v in set(grid) if v < 0xF0}
    for room in _parse_rooms(data[width * height:], vmap.origin_x, vmap.origin_y, vmap.upc):
        if room.room_id not in used:  # listed but has no cells: skip
            continue
        vmap.rooms[room.room_id] = room

    vmap.path = parse_path_file(raw[24 + clen:])
    return vmap


def parse_path_file(raw: bytes) -> list[tuple[int, int]]:
    """Parse a standalone ``robot_map`` / path file (normally a 13-byte header).

    Rarely (seen on the live P2P stream) the header is one byte longer, which
    shifts every point by a byte. Real paths move in small steps while a
    misaligned read jumps by thousands, so use the header size that gives the
    smoothest path.
    """
    if len(raw) < 17:
        return []
    n = struct.unpack(">H", raw[7:9])[0]

    # Long paths may be LZ4 compressed (seen on the X6): bytes 11-12 hold the
    # compressed size. Keep the raw data unless it expands to exactly n points.
    clen = struct.unpack(">H", raw[11:13])[0]
    if clen and 13 + clen <= len(raw):
        try:
            data = lz4_block_decompress(raw[13:13 + clen], n * 4)
        except Exception:  # noqa: BLE001
            data = b""
        if len(data) == n * 4:
            raw = raw[:13] + data

    def points(off: int) -> list[tuple[int, int]]:
        cnt = min(n, (len(raw) - off) // 4)
        return [struct.unpack(">hh", raw[off + 4 * i:off + 4 + 4 * i]) for i in range(cnt)]

    def roughness(pts: list[tuple[int, int]]) -> float:
        sample = pts[:64]
        if len(sample) < 2:
            return 0.0
        return sum(abs(x1 - x0) + abs(y1 - y0)
                   for (x0, y0), (x1, y1) in zip(sample, sample[1:])) / (len(sample) - 1)

    best = points(13)
    if roughness(best) > 1000:  # 13 is right for every normal file; only then look further
        for off in (14, 12, 15):
            cand = points(off)
            if cand and roughness(cand) < roughness(best) / 4:
                _LOGGER.debug("Path file with %d-byte header: %s", off, raw[:16].hex(" "))
                best = cand
                break
    return best


def last_valid_point(vmap: "VacuumMap") -> tuple[int, int] | None:
    """Last path point that lies on the map grid (the robot's position)."""
    for x, y in reversed(vmap.path[-20:]):
        c, r = vmap.to_cell(x, y)
        if 0 <= c < vmap.width and 0 <= r < vmap.height:
            return x, y
    return None


MAX_PATH_STEP = 150  # robot units (75 cm): larger jumps start a new segment


def path_segments(vmap: VacuumMap) -> list[list[tuple[float, float]]]:
    """Split the path into drawable segments (cell coords), dropping garbage.

    Path files sometimes carry trailing non-point data and segment breaks;
    points outside the grid end a segment, big jumps start a new one.
    """
    segments: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    prev = None
    for x, y in vmap.path:
        c, r = vmap.to_cell(x, y)
        inside = 0 <= c < vmap.width and 0 <= r < vmap.height
        if not inside or (prev and abs(x - prev[0]) + abs(y - prev[1]) > MAX_PATH_STEP):
            if len(cur) > 1:
                segments.append(cur)
            cur = []
        if inside:
            cur.append((c, r))
            prev = (x, y)
        else:
            prev = None
    if len(cur) > 1:
        segments.append(cur)
    return segments


def _font(size: int):
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render(
    vmap: VacuumMap,
    scale: int = 4,
    robot: tuple[int, int] | None = None,
    highlight: set[int] | None = None,
    no_go: list[dict] | None = None,
) -> tuple[bytes, dict]:
    """Render the map to PNG; returns (png, calibration/room metadata)."""
    W, H = vmap.width, vmap.height
    lut = [(0, 0, 0, 0)] * 256
    lut[CELL_FLOOR] = (214, 220, 228, 255)
    lut[CELL_WALL] = (70, 74, 82, 255)
    for v in range(0xF0):
        rid = v >> 2
        lut[v] = (*ROOM_COLORS[rid % len(ROOM_COLORS)], 255)
    for v in range(0xF0, 0x100):
        if v not in (CELL_FLOOR, CELL_WALL):
            lut[v] = (0, 0, 0, 0)

    img = Image.new("RGBA", (W, H))
    img.putdata([lut[v] for v in vmap.grid])
    img = img.resize((W * scale, H * scale), Image.NEAREST)
    draw = ImageDraw.Draw(img)

    # Room centroids from the grid.
    sums: dict[int, list[int]] = {}
    for idx, v in enumerate(vmap.grid):
        if v < 0xF0:
            s = sums.setdefault(v >> 2, [0, 0, 0])
            s[0] += idx % W
            s[1] += idx // W
            s[2] += 1

    # Last cleaning path.
    # Semi-transparent white, drawn on its own layer so it blends with the room colours
    # (ImageDraw on an RGBA image overwrites alpha instead of blending).
    segs = [[(c * scale + scale / 2, r * scale + scale / 2) for c, r in seg] for seg in path_segments(vmap)]
    if segs:
        path_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        pd = ImageDraw.Draw(path_layer)
        for pts in segs:
            pd.line(pts, fill=(255, 255, 255, 190), width=max(3, scale - 1), joint="curve")
        img.alpha_composite(path_layer)

    # Restricted zones (drawn on a separate layer for transparency).
    nogo_px: list[list[list[float]]] = []
    if no_go:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        for z in no_go:
            pts = [vmap.to_cell(x, y) for x, y in z.get("points", [])]
            pts = [(c * scale, r * scale) for c, r in pts]
            if len(pts) >= 3:
                ld.polygon(pts, fill=(229, 57, 53, 70), outline=(229, 57, 53, 255), width=max(2, scale // 2))
                nogo_px.append([list(p) for p in pts])
        img.alpha_composite(layer)
        draw = ImageDraw.Draw(img)

    font = _font(max(12, scale * 4))
    meta_rooms = {}
    for rid, (sc, sr, cnt) in sums.items():
        col, row = sc / cnt, sr / cnt
        px, py = int(col * scale), int(row * scale)
        room = vmap.rooms.get(rid)
        name = room.name if room else f"Room {rid}"
        if room:
            room.center_px = (px, py)
            room.center = vmap.to_robot(col, row)
        meta_rooms[str(rid)] = {
            "name": name, "x": vmap.to_robot(col, row)[0], "y": vmap.to_robot(col, row)[1],
            "pixel_x": px, "pixel_y": py,
            "outline": [[round(c * scale), round(r * scale)] for r, c in room.outline] if room else [],
        }
        bb = draw.textbbox((0, 0), name, font=font)
        tw, th, pad = bb[2] - bb[0], bb[3] - bb[1], 6
        fill = (255, 255, 255, 235) if not highlight or rid in highlight else (255, 255, 255, 140)
        draw.rounded_rectangle(
            [px - tw / 2 - pad, py - th / 2 - pad, px + tw / 2 + pad, py + th / 2 + pad],
            radius=8, fill=fill, outline=(90, 90, 90, 255), width=1,
        )
        draw.text((px, py), name, fill=(30, 30, 30, 255), font=font, anchor="mm")

    # Charger.
    cx, cy = vmap.charger[0] * scale, vmap.charger[1] * scale
    r = scale * 3
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(46, 190, 90, 255), outline=(255, 255, 255, 255), width=2)

    # Robot.
    if robot:
        c, rr = vmap.to_cell(*robot)
        rx, ry, r = c * scale, rr * scale, scale * 3
        draw.ellipse([rx - r, ry - r, rx + r, ry + r], fill=(40, 110, 230, 255), outline=(255, 255, 255, 255), width=2)

    # Crop to content (keep a margin) to avoid a huge empty canvas.
    bbox = img.getbbox()
    offset = (0, 0)
    if bbox:
        m = scale * 6
        bbox = (max(0, bbox[0] - m), max(0, bbox[1] - m), min(img.width, bbox[2] + m), min(img.height, bbox[3] + m))
        img = img.crop(bbox)
        offset = (bbox[0], bbox[1])
        for v in meta_rooms.values():
            v["pixel_x"] -= offset[0]
            v["pixel_y"] -= offset[1]
            v["outline"] = [[x - offset[0], y - offset[1]] for x, y in v["outline"]]
        nogo_px = [[[x - offset[0], y - offset[1]] for x, y in z] for z in nogo_px]

    def cal(col: float, row: float) -> dict:
        x, y = vmap.to_robot(col, row)
        return {"map": {"x": col * scale - offset[0], "y": row * scale - offset[1]}, "vacuum": {"x": x, "y": y}}

    meta = {
        "calibration_points": [cal(0, 0), cal(W, 0), cal(0, H)],
        "rooms": meta_rooms,
        "image_size": [img.width, img.height],
        "charger_px": [round(cx - offset[0]), round(cy - offset[1])],
        "no_go_zones_px": [[[round(x), round(y)] for x, y in z] for z in nogo_px],
    }
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), meta
