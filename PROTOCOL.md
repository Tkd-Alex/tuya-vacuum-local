# Protocol Reference

Reverse-engineering notes for the Tuya local protocol used by Philips HomeRun
3000/3100 Aqua (XU3100, Tuya product `wmxapn5hrbtuaw36`) and similar OEM robots.

> **2026-11 rewrite.** Earlier versions of this file (and of the integration)
> treated the robot's *reports* as commands. The rules below were verified by
> capturing the app with a local listener and replaying frames on the robot.

## Key rules (verified)

1. **Commands are even, reports are odd** (`cmd + 1`). The robot echoes every
   accepted command as the matching report on DP15.
2. **Room cleaning is ONE DP15 frame: `0x52`.** It selects the rooms *and*
   starts cleaning; the robot sets `DP4=selectroom`, `DP1=True` itself.
   Do NOT send DP1 afterwards (it toggles pause). No wake/sync/0x27 needed.
3. **Return to dock = `DP4 = "chargego"`.** `DP3` is rejected by this firmware.
4. **Only 2 local TCP sessions are accepted.** Send commands on the same
   persistent connection you listen on (tuya-local may hold the other one).
5. `0x4D 01 3B 9A CA 03` is a robot report (reply to 0x4C), not a wake command.
   The bundle `57/55/39/13/53` with empty payloads is the robot's status
   snapshot (no zone, no spot, no room selection).

| Command | Report | Meaning |
|---|---|---|
| `0x15` | `0x53` | query current room selection (exception to the even/odd rule) |
| `0x4C` | `0x4D` | resume after fault / session query |
| `0x50` | `0x51` | store per-room preferences ("Piano di pulizia") |
| `0x52` | `0x53` | select rooms + start room cleaning |
| `0x54` | `0x55` | zone cleaning (starts immediately) |
| `0x56` | `0x57` | go-to / spot cleaning |

### 0x52 — room clean (12-byte block per room, in cleaning order)

```
AA 00 LL 52 01 <n>  { <id> 05 00 02 00 <passes-1> <suction> <water> FF 00 FF 01 } × n  <chk>
```
suction 1=eco 2=normal 3=high 4=max · water 0=off 1=low 2=medium 3=high ·
The tail `FF 00 FF 01` must be sent exactly like the app: with `00 00 FF 01` the
robot drops the selection after relocalising and returns to the dock.
In the 0x53 report `passes` is 1-based.

### 0x50 — per-room preferences (10-byte block)

```
AA 00 LL 50 01 <n>  { <id> 05 00 <passes-1> <suction> <water> FF FF 01 <carpet> } × n  <chk>
```

### 0x54 — zone clean

```
AA 00 LL 54 01 <n_zones> { <n_pts> (<x:int16> <y:int16>)×n_pts 05 00 00 00 <passes-1> <suction> <water> FF 00 FF <carpet> } <chk>
```

## Map file (cloud `app_map`)

24-byte header (12 × uint16 BE): version, map id, width, height, origin x,
origin y, resolution (cm/cell), charger x, charger y (cells × 10),
uncompressed size (uint32), compressed size. Then an LZ4 block containing the
`width × height` grid (room cells = `room_id << 2`, 0xF4 floor, 0xF9 wall,
0xFF unknown) followed by the room table:
`01 <n>` then per room `id:u16 order:u16 misc[22] name_len:u8 name[19] n_vertices:u8 (x:i16 y:i16)×n`
(`misc[6]=passes-1, misc[7]=suction, misc[8]=water`). After the LZ4 block an
optional path section: 13-byte header (`count` at bytes 7..8) + `(x:i16, y:i16)` points.

Robot coordinates: 1 unit = 5 mm; `col = (x + origin_x) / (res*2)`,
`row = (origin_y - y) / (res*2)`.

Live robot position / path during cleaning is **not** available on DP14/DP15 or
via the REST API (`realtime-map` is empty); the app receives it over Tuya P2P,
which works entirely on the LAN — see below.

## Live map (Tuya P2P)

Verified 2026-11 by hooking the Tuya Smart app (7.13.6) with Frida and
decrypting the UDP capture, then reimplemented in
[`custom_components/tuya_vacuum/p2p.py`](custom_components/tuya_vacuum/p2p.py).
Research log: [`docs/P2P_LIVE_TASK.md`](docs/P2P_LIVE_TASK.md); tools:
[`tools/p2p_re`](tools/p2p_re/README.md), [`tools/p2p_password`](tools/p2p_password/README.md).

The robot is an "IPC sweeper": it exposes a file album `ipc_sweeper_robot` over
Tuya's camera P2P stack and, once asked, **pushes its map, cleaning path and
navigation path every ~3 s** (also while docked). Layers, bottom-up:

```
 Tuya local TCP 6668 (existing session) ── cmd 0x20 JSON signalling: offer / answer / candidate / disconnect
 UDP (host candidates, LAN)            ── STUN binding (ICE)  +  KCP packets
   KCP segment payload                 ── IV(16) || AES-128-CBC(key, PKCS7(plain)),  20-byte HMAC-SHA1 tag
     conv 0  (control, stream)         ── auth, album query, start download
     conv 5  (data, stream)            ── 80-byte header + file chunk, repeated
```

### P2P password and authentication

The cloud assigns each device a **P2P password** (8 hex chars). The app gets it
from the mobile API `thing.m.rtc.config.get` (`password` field, next to
`p2pConfig` and `skill`); it is not exposed by the OpenAPI (`/v1.0/devices`,
`webrtc-configs`) nor by the HA device-sharing API. The session is authenticated
with:

```
user = "admin"
hash = md5(p2p_password + "||" + local_key)   # lowercase hex
```

### Signalling — cmd 0x20 on the local socket

Messages are Tuya local-protocol frames with **command 0x20** (`IPC_LAN_302`).
For protocol 3.3 the payload is `AES-128-ECB(local_key, json)` **without** the
`3.3` + 12-byte version header (with the header the robot answers
`parse data error`). The robot replies on the same socket with 0x20 frames,
several of which can arrive in one TCP read. (The app sends every message
twice, over LAN and over MQTT protocol 302; LAN alone is enough.)

```json
{"header": {"type": "offer", "from": "<any id>", "to": "<device id>",
            "sessionid": "<device id><unix ts><8 random>", "moto_id": "",
            "trace_id": "...", "is_pre": 0, "p2p_skill": 1603, "security_level": 3, "path": "lan"},
 "msg": {"sdp": "<SDP>", "preconnect": true, "token": [{"urls": "stun:<any>:3478"}],
         "tcp_token": {}, "log": {}}}
```

- `from` is not checked (the app uses the user id).
- `token` (ICE servers) must be a **non-empty** list, otherwise the robot gathers
  no candidates at all; a dummy STUN URL works for LAN-only sessions. The app
  fills it, `tcp_token` and `log` from the cloud RTC config, which is not needed.
- Then send a `candidate` message:
  `{"msg": {"candidate": "a=candidate:1 1 UDP 2130706431 <your ip> <udp port> typ host\r\n"}}`.
- The robot answers with `answer` (SDP), several `candidate` messages
  (`host` on the LAN, `srflx`, `relay`, then an empty one = end of candidates) and,
  when the session ends, `disconnect` with `{"close_reason_local": n, "close_reason": n}`
  (`10` = ICE timeout). Filter by `sessionid`: late messages of old sessions arrive too.
- Send `disconnect` (`close_reason: 0`) to end a session.

SDP of the offer (the answer has the same shape, `m=application 9 tuya 6001` and
`AES/KCP 3`):

```
v=0 / o=- <ts> 1 IN IP4 127.0.0.1 / s=- / t=0 0
a=group:BUNDLE imm0
a=msid-semantic: WMS <sessionid>
m=application 9 imm 6001
c=IN IP4 0.0.0.0
a=rtcp:9 IN IP4 0.0.0.0
a=ice-ufrag:<4 chars>
a=ice-pwd:<24 chars>
a=ice-options:trickle
a=aes-key:<hex of a 16-char ASCII key chosen by the offerer>
a=mid:imm0
a=rtpmap:6001 AES/KCP 330
a=ssrc:0 cname:<from>
```

The **session key is chosen by whoever sends the offer**; the robot echoes it.

### ICE

Plain RFC 5245 connectivity checks on the UDP socket announced in the candidate.
**The robot is the controlling agent**: it sends Binding Requests with
`USERNAME = <our ufrag>:<its ufrag>`, `ICE-CONTROLLING` and finally
`USE-CANDIDATE`. Answer each with a Binding Success Response
(`XOR-MAPPED-ADDRESS`, `MESSAGE-INTEGRITY` keyed with **our** `ice-pwd`,
`FINGERPRINT`); the source address of the request carrying `USE-CANDIDATE` is
the peer. **Authenticate every request before answering or nominating**: source IP =
the robot, `USERNAME` = `<our ufrag>:<its ufrag>`, `MESSAGE-INTEGRITY` valid for our
`ice-pwd`; otherwise any LAN host could get nominated and receive the auth hash.
Our own checks must use `ICE-CONTROLLED` (claiming CONTROLLING makes the
robot reply with error 487). Keep answering its checks for the whole session.

### KCP + encryption

Standard KCP header, little-endian, 24 bytes:

```
conv:u32  cmd:u8 (0x51 push, 0x52 ack)  frg:u8 (always 0, stream mode)  wnd:u16 (0x200)
ts:u32  sn:u32  una:u32  len:u32   +  payload[len]  +  tag[20]
tag = HMAC-SHA1(aes_key, header + payload)          # on pushes and acks
payload = IV[16] || AES-128-CBC(aes_key, IV, PKCS7(plaintext))   # each segment on its own
```

Plaintexts of consecutive segments of a conv form a byte stream (KCP stream
mode). Acks: `cmd 0x52`, `ts`/`sn` of the acked segment, `una` = next expected
sn, `len 0`. Conv 0 carries control messages, conv 5 the files (the client picks
the data conv in the download request).

### Control messages (conv 0)

All little-endian, starting with magic `0x12345678`.

```
auth (client → robot, 104 bytes, no reply):
  magic:u32  0:u32  user[32] ("admin")  hash[64] (32 hex chars, NUL padded)

header of every other message (20 bytes):
  magic:u32  cmd:u16  sub:u16  flag:u32 (0 request, 1 reply)  100:u16  type:u16  body_len:u32

query album     cmd 5, sub 0, type 12, body 116: ffffffff  "ipc_sweeper_robot"[112]
  reply         cmd 5, type 12, body 1000 (file index; map.bin, cleanPath.bin, navPath.bin + *.stream)
start download  cmd 6, sub 1, type 13, body 208:
                data_conv:u32 (5)  0:u32  "ipc_sweeper_robot"[52]  count:u32 (3)
                "map.bin.stream"[48]  "cleanPath.bin.stream"[48]  "navPath.bin.stream"[48]
  reply         cmd 6, type 13, body 8: 05 00 00 00 01 00 00 00
```

### File stream (conv 5)

A sequence of messages, each an 80-byte header plus the chunk:

```
1:u32  1000:u32  6:u16  1:u16  seq:u32  n_files:u32  name[48]  chunk_len:u32  total_len:u32  is_last:u32
chunk[chunk_len]
```

Chunks are at most 1200 bytes; concatenate the chunks of a name until `is_last`.
After one *start download* the robot sends the three files every ~3 s until the
session is closed.

| File | Content |
|---|---|
| `map.bin.stream` | Same format as the cloud `app_map` (see [Map file](#map-file-cloud-app_map)) |
| `cleanPath.bin.stream` | Cleaning path: 13-byte header (`count:u16` at bytes 7..8) + `(x:i16, y:i16)` big-endian points; the **last point is the robot's position** |
| `navPath.bin.stream` | Navigation path (13 bytes = empty while docked) |

During a run the path restarts from the dock position after relocalising. Once
(for about a minute) the path header was 14 bytes long, shifting every point by
one byte; the integration picks the header size that gives the smoothest path.
When the robot starts a run it may keep sending the previous run's path until it
has relocalised.

---

# Legacy notes (pre-2026-11, partially wrong)

## Frame Format

All binary commands share the same AA-frame envelope:

```
AA  [len_hi]  [len_lo]  [cmd_byte]  [payload…]  [checksum]
```

- **Header**: `0xAA`
- **Length**: 2-byte big-endian — number of data bytes that follow (excluding checksum)
- **cmd_byte**: command identifier (first data byte, included in length count)
- **checksum**: `sum(cmd_byte + all_payload_bytes) & 0xFF`

Python builder:

```python
def aa_frame(cmd: int, payload: list) -> bytes:
    data = bytes([cmd] + list(payload))
    return bytes([0xAA, 0x00, len(data)]) + data + bytes([sum(data) & 0xFF])
```

Multiple AA-frames are often **concatenated into a single DP15 write** (a "bundle").

---

## Datapoints (DPs)

| DP  | Type | Name                  | Notes |
|-----|------|-----------------------|-------|
| 1   | bool | power_go              | Start / stop trigger |
| 2   | bool | pause                 | Pause cleaning |
| 3   | bool | switch_charge         | Return to dock |
| 4   | enum | mode                  | `smart` `zone` `pose` `part` `chargego` |
| 5   | enum | status                | `standby` `cleaning` `paused` `charging` `charge_done` `selectroom` `zone_clean` `goto_pos` `repositing` `fault` `emptying` |
| 6   | int  | clean_time_min        | Minutes elapsed in current session |
| 7   | int  | clean_area_m2         | m² cleaned in current session |
| 8   | int  | battery_pct           | Battery % |
| 9   | enum | suction               | `gentle` `normal` `strong` `strong_plus` (global) |
| 10  | enum | cistern               | `closed` `low` `middle` `high` (global mop level) |
| 11  | bool | locate                | Play locating sound |
| 14  | Raw  | path_data             | Never used locally; the live map comes over Tuya P2P (see [Live map](#live-map-tuya-p2p)) |
| 15  | Raw  | command_trans         | **Main command channel** — all binary protocol commands |
| 28  | int  | fault                 | 0=ok, 128=0x80 generic fault, 67108864=0x4000000 stuck/lidar |
| 29  | int  | total_clean_area      | Cumulative m² |
| 30  | int  | total_clean_count     | Total sessions |
| 31  | int  | total_clean_time_min  | Cumulative minutes |
| 107 | int  | dp_107                | Increases slowly during and between sessions; likely lidar rotation counter |
| 132 | int  | dp_132 (sensor_life)  | 剩余充电时间 — Sensor remaining life in minutes (also used as remaining charge time) |

> **Note on DP14 / map data**: The robot transmits the floor map via Tuya's P2P
> cloud channel, not via the local TCP socket (port 6668). DP14 is defined in the
> device schema but is never observed carrying map data over the local connection.
> Use the Tuya Cloud Sweeper API to fetch stored maps after a cleaning session.
> **Update 2026-11:** the live map is available over Tuya P2P on the LAN, see
> [Live map (Tuya P2P)](#live-map-tuya-p2p).

---

## Room Cleaning (`mode = selectroom`)

### Fixed preamble

Two DP15 writes required before any room command:

```
WAKE:  qgAGTQE7msoD8A==
       → AA 00 06 4D 01 3B 9A CA 03 F0   (cmd=0x4D)

SYNC:  qgACVwFYqgADVQEAVqoAAzkBADqqAAMTAQAUqgADUwEAVA==
       → bundle of cmd=0x57/0x55/0x39/0x13/0x53 short frames
```

### CMD 0x51 — room configuration

Each room occupies a 10-byte block. One or more rooms can be packed into a single frame.

```
AA [len_hi] [len_lo]  51  01  [num_rooms]
  [room_id] [05] [00] [b1] [b2] [passes] [suction] [water] [01] [00]
  (repeat per room)
  [checksum]
```

| Field   | Byte in block | Values |
|---------|---------------|--------|
| room_id | 0             | 0–4 (device-specific, discover with `test-room`) |
| 05, 00  | 1–2           | Fixed structural bytes |
| b1      | 3             | Per-room value from device memory (captured) |
| b2      | 4             | Per-room value from device memory (captured) |
| passes  | 5             | 1–5 (observed: 0 in multi-room app commands = use device default) |
| suction | 6             | 1=gentle 2=normal 3=strong 4=max — **0xFF = inherit global DP9** |
| water   | 7             | 0=off 1=low 2=middle 3=high — **0xFF = inherit global DP10** |
| 01, 00  | 8–9           | Fixed trailing bytes |

> **FF FF = "global settings"**: when suction and water are both 0xFF,
> the robot uses whatever DP9/DP10 are currently set to.
> This is the default when using preset-based cleaning.

> **b1 and b2 are device-specific** — they must be captured per room from your
> specific device using `vacuum_listener.py`. Do not guess or copy from another device.

**Single room example** (room_id=0, global settings):
```
AA 00 0D 51  01 01  00 05 00 00 02 01 FF FF 01 00  5A
             ↑  ↑   ←────── 10-byte room block ─────→
           ver num
```

**Multi-room example** (rooms 4,3,2 in one frame — captured from app):
```
AA 00 21 51  01 03
  04 05 00 00 02 00 FF FF 01 00
  03 05 00 00 02 00 FF FF 01 00
  02 05 00 00 02 00 FF FF 01 00
  70
```

### CMD 0x27 — cleaning order

```
AA  00  [4+N]  27  01  [num_rooms]  [room_id_0]  [room_id_1]  …  [checksum]
```

### CMD 0x4C — fault recovery *(newly discovered)*

Sent by the app when the robot stops due to a fault (stuck, lidar blocked).
Clears fault state and resumes cleaning.

```
AA 00 01 4C 4C     (cmd=0x4C, no payload, checksum=0x4C)
```

Observed in cloud logs at 18:19:32–18:20:17 after `DP28=67108864` (stuck fault).
After three sends: `DP28→0`, `DP5→standby`, then robot resumed.

### Motor trigger

```
DP1 = True
DP4 = "selectroom"
```

### Complete sequence

```
DP15 ← WAKE   (cmd=0x4D)
DP15 ← SYNC   (bundle)
DP15 ← CMD 0x51  (one frame per room, or all rooms in one frame)
DP15 ← CMD 0x27  (cleaning order)
DP1  ← True
DP4  ← "selectroom"
```

---

## Zone Cleaning (`mode = zone`)

Data in **CMD 0x55** inside a bundle.

### Bundle

```
DP15 ← AA frame 0x57  payload=[01]            (short — fixed)
       AA frame 0x55  payload=[zone_data]
       AA frame 0x39  payload=[01 00]
       AA frame 0x13  payload=[01 00]
       AA frame 0x53  payload=[01 00]
```

### CMD 0x55 payload — N zones

```
01  [num_zones]
  [num_corners]
  [X1_hi X1_lo]  [Y1_hi Y1_lo]
  [X2_hi X2_lo]  [Y2_hi Y2_lo]
  …
  05  00  00  00
  [passes]  [suction]  [water]
  FF  00  FF  [carpet: 0=off 1=on]
  (repeat for each zone)
```

### Coordinate system

```
Origin  : dock / charging station position
Units   : 200 units = 1 metre  (1 unit = 5 mm)
Type    : signed int16 big-endian (">h" in Python struct)
Range   : ±32 767 units = ±163 m
```

Verified across five independent measurements (max deviation < 1.5%):

| Real size | Units measured | Ratio       |
|-----------|----------------|-------------|
| 1.7 m     | 338            | 198.8 ≈ 200 |
| 3.8 m     | 759            | 199.7 ≈ 200 |
| 4.6 m     | 930            | 202.2 ≈ 200 |
| 2.4 m     | 477            | 198.8 ≈ 200 |
| 3.0 m     | 600            | 200.0 = 200 |

### Motor trigger

```
DP1 = True
DP4 = "zone"
```

---

## Spot Cleaning (`mode = pose`)

Data in **CMD 0x57** (roles of 0x57 and 0x55 are swapped vs zone).

### Bundle

```
DP15 ← AA frame 0x57  payload=[spot_data]
       AA frame 0x55  payload=[01 00]       (short — fixed)
       AA frame 0x39  payload=[01 00]
       AA frame 0x13  payload=[01 00]
       AA frame 0x53  payload=[01 00]
```

### CMD 0x57 payload

```
01
[X_hi X_lo]    ← signed int16, same coordinate system as zones
[Y_hi Y_lo]
05  00  00  00
[passes]  [suction]  [water]
FF  FF  FF  01
```

### Motor trigger

```
DP1 = True
DP4 = "pose"
```

---

## Map Data

> **Update 2026-11:** live map/path over LAN P2P: [Live map (Tuya P2P)](#live-map-tuya-p2p).
> The format of the files below is decoded in [Map file](#map-file-cloud-app_map).

The floor map is **not transmitted via local connection** (port 6668).
It is uploaded by the robot to Tuya's cloud via a separate P2P channel.

Use the Tuya Cloud Sweeper API to retrieve it:

| Endpoint | Description |
|----------|-------------|
| `GET /v1.0/users/sweepers/file/{device_id}/realtime-map` | Current/live map URLs (valid 1h). Returns layout (type 0), path (type 1), incremental path (type 2), planning (type 3). |
| `GET /v1.0/users/sweepers/file/{device_id}/list?file_type=pic&page_no=1&page_size=20` | List all stored map files with IDs and timestamps. |
| `GET /v1.0/users/sweepers/file/{device_id}/download?id={file_id}` | Download specific map by file ID. Returns `app_map` and `robot_map` URLs. |

Files are typically `.bin` or `.txt` binary format (Tuya proprietary, not yet decoded).

---

## Preset values (from Philips HomeRun / Tuya app)

| App preset name | Suction | Water | Passes |
|-----------------|---------|-------|--------|
| Wee & Dry       | 2       | 3     | 1      |
| Vacuum only     | 2       | 0     | 1      |
| Silent          | 1       | 1     | 1      |
| Intensive       | 4       | 3     | 5      |

---

## Fault codes (DP28)

| Value      | Hex          | Meaning |
|------------|--------------|---------|
| 0          | 0x00000000   | No fault |
| 128        | 0x00000080   | Generic fault (e.g. bin full, side brush stuck) |
| 67108864   | 0x04000000   | Robot stuck / lidar blocked |

**Recovery**: send CMD 0x4C (`AA 00 01 4C 4C`) to clear fault and resume.

---

## Other observed commands

| CMD  | Observed in | Payload | Meaning |
|------|-------------|---------|---------|
| 0x4D | app→device + device→cloud | `01 3B 9A CA 03` | Wake / session ping (required before room cleaning) |
| 0x4C | app→device | (none) | **Fault recovery / resume** |
| 0x5B | app→device | `01 [step]` | Volume control step |
| 0x33 | device→cloud | schedule bytes | Do Not Disturb schedule |
| 0x53 | device→app  | status bytes | Room settings status report (device→app direction) |

---

## Known unknowns

- **DP14 map format**: binary format of the `.bin`/`.txt` map files from cloud not yet decoded.
- **b1/b2 bytes** in CMD 0x51 (positions 3–4 in room block): per-room values stored in device firmware. Origin unclear. Must be captured per-device.
- **DP107**: increases steadily (~0.7 units/min) during and between sessions. Likely lidar rotation counter or internal diagnostics metric.
- **CMD 0x4D payload** (`01 3B 9A CA 03`): meaning of the 5-byte payload unknown. Fixed value observed across all sessions.

---

## Confirmed in production — session 2026-05-23

### CMD 0x53 — multi-room status report (device → app)

Captured every ~10 minutes during a 40-minute cleaning session.
Format confirmed: identical to CMD 0x51 multi-room, **sent by the device** as a
status broadcast (not a command).

```
AA  [len]  53  01  [num_rooms]
  [room_id]  05  00  [b1]  [b2]  [passes]  [suction]  [water]  FF  00  FF  01
  (× num_rooms)
  [checksum]
```

Observed during cleaning (suction=3=strong, water=3=high, passes=1):
```
room_id=3 (Cucina)      suction=3 water=3
room_id=4 (Bagno)       suction=3 water=3
room_id=2 (Camera)      suction=3 water=3
room_id=1 (Stanzetta)   suction=3 water=3
room_id=0 (Ingresso)    suction=3 water=3
```

Cleaning order reflected in the room block order: Cucina→Bagno→Camera→Stanzetta→Ingresso.

### Cleaning path — P2P only

The white cleaning path lines shown in the Tuya app are transmitted exclusively
via Tuya P2P protocol (not via local port 6668, not via REST API during cleaning).

- `DP14 (path_data)` is defined in the schema but **never observed** carrying data
  over the local TCP connection during actual cleaning.
- `GET /realtime-map` returns `[]` during cleaning — only populated after the session ends.
- After cleaning: the `robot_map` file from `GET /download` contains the full path.
- Real-time tracking during cleaning requires implementing the Tuya P2P SDK protocol
  (documented for Android at developer.tuya.com/en/docs/app-development/android-sweeper-p2p).
  **Done in 2026-11:** see [Live map (Tuya P2P)](#live-map-tuya-p2p).

### Cloud files — confirmed structure

Downloaded map files use **LZ4 block compression** (not custom RLE):
- Header: 24 bytes (12 × big-endian uint16)
- Compressed data: `raw[24 : 24 + header.compressed_length]`
- Decompressed: first `width × height` bytes = room grid, remainder = room name section
- Room cell values: 0x00, 0x04, 0x08, 0x0C, 0x10 (room IDs 0-4, spacing of 4)
- Wall: 0xF9  |  Free space: 0xF4  |  Background: 0xFF

### Session stats (2026-05-23)

- Duration: ~40 min (16:03 → 16:43), interrupted by fault mid-session
- Battery: 97% → 56% (41% consumed)
- Area: ~35 m² across two sub-sessions
- Fault code: DP28 fired during first session, robot recovered automatically
