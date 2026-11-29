# Research log: live map via Tuya P2P

How the live map of the `tuya_vacuum` integration was reverse-engineered. The
resulting protocol reference is in [`PROTOCOL.md`](../PROTOCOL.md#live-map-tuya-p2p);
user-facing tools are in [`tools/p2p_password`](../tools/p2p_password/README.md)
and [`tools/p2p_re`](../tools/p2p_re/README.md).

## Starting point
- Robot: Philips HomeRun 3000 Aqua XU3100, Tuya product `wmxapn5hrbtuaw36`,
  Tuya local protocol 3.3.
- Control protocol already solved (DP15 frames, see `PROTOCOL.md`).
- Live position is **not** available locally (DP14 never carries data, DP16
  `request` gets no reply) nor via REST (`/v1.0/users/sweepers/file/{id}/realtime-map`
  is always empty). The cloud only publishes map + path **after a completed run**.
- So the app gets live data over **Tuya P2P**. A related implementation for another
  robot (jeppesens/eufy-clean PR #182) suggested signalling over the local Tuya
  socket, ICE, KCP with HMAC-tagged packets.

## Method
1. Android emulator from a `google_apis` image (Play Store images cannot be rooted),
   `adb root`, Tuya Smart installed from the APK of a phone, user logged in.
2. Frida on the Java/JNI boundary (native arm64 code runs under ARM translation on an
   x86_64 emulator and cannot be hooked there).
3. `tcpdump` inside the emulator; the session AES key read from the SDP made it
   possible to decrypt everything offline.
4. Reimplementation in Python, tested against the robot (read-only while docked,
   then two real cleaning runs).

## Findings (2026-11-29, emulator + Frida Java hooks + tcpdump)
Captured with AVD `TuyaRE` (API 34 google_apis x86_64, `adb root`), Tuya Smart 7.13.6
(APK pulled from a phone), frida 17.28.1 (CLI only: the Python API in v17 has no Java bridge).
Native arm64 libs run under translation, so only Java/JNI boundaries were hooked; everything
below the JNI was recovered by decrypting a pcap taken inside the emulator.

### Flow seen in the app
1. `thing.m.rtc.config.get` (mobile API) → `p2pConfig` (ices, auth, tcp relay), `password`, `skill`.
2. Signalling (`ThingP2PSDK.sendMessageThroughMqtt(isLan, devId, json)`): each message is sent
   twice — **LAN**: Tuya local protocol frame **cmd 0x20 (IPC_LAN_302)**, payload = the JSON,
   encrypted with the local key like any 3.x frame; **MQTT**: protocol 302 to the device topic.
   The device answered via MQTT (the app had no free LAN socket: robot allows only 2).
   JSON: `{"header":{"from":<uid>,"to":<devId>,"sessionid":<devId+ts+rand>,"moto_id":"",
   "type":"offer|answer|candidate|disconnect","trace_id":..,"is_pre":0,"p2p_skill":1603,
   "security_level":3,"path":"lan|mqtt"},"msg":{"sdp":..,"preconnect":true,"token":<ices>,
   "tcp_token":..,"log":..}}`
3. SDP (offer by app; answer by device echoes the key):
   `m=application 9 imm 6001`, `a=ice-ufrag/ice-pwd`, `a=aes-key:<32 hex = 16 ASCII chars chosen by the APP>`,
   `a=rtpmap:6001 AES/KCP 330` (device: `AES/KCP 3`). Device candidates: host
   `<robot ip>:<udp>`, srflx, relay(TURN). LAN host path is used when on the same LAN.
4. ICE: plain RFC5245 STUN Binding req/resp (USERNAME, PRIORITY, ICE-CONTROLLING + USE-CANDIDATE
   from app, MESSAGE-INTEGRITY, FINGERPRINT, SOFTWARE) on the same UDP socket as the data.
5. Transport on that UDP 5-tuple: **KCP**, little-endian 24-byte header
   (conv u32, cmd u8 0x51 push/0x52 ack, frg, wnd u16=0x200, ts, sn, una, len), then `len` bytes
   payload, then **20-byte tag = HMAC-SHA1(aes_key, header+payload)** (also on ACKs).
   Payload of every PUSH segment = `IV(16) || AES-128-CBC(aes_key, IV, PKCS7(plaintext))`,
   each segment encrypted independently; conv is used in **stream mode** (frg=0), so plaintexts
   are concatenated into a byte stream.
   - conv 0 = control. Messages start with magic `78 56 34 12` (0x12345678 LE), then u32 cmd:
     `0` auth: `"admin"` (32B field) + `md5(password + "||" + localKey)` hex (64B field);
     `5` query album (`ipc_sweeper_robot`) → reply lists map.bin, cleanPath.bin, navPath.bin and
     `*.stream` variants; `6` start download: album name + u32 count + 64B names
     (`map.bin.stream`, `cleanPath.bin.stream`, `navPath.bin.stream`).
   - conv 5 = file data. Message = 80-byte header
     (`u32 1, u32 1000, u16 6, u16 1, u32 seq, u32 nfiles, name[48], u32 chunk_len, u32 total, u32 is_last`)
     + `chunk_len` bytes. After ONE start-download the robot **pushes all three files every ~3 s**.
6. Files: `map.bin.stream` = same format as cloud `app_map` (parses with `map_decoder.parse_map`,
   239×277, 5 rooms); `cleanPath.bin.stream` = path section (13-byte header + i16 x,y points,
   `parse_path_file`), last point = current pose; `navPath.bin.stream` = 13 bytes (empty when docked).
7. `sendAuthorizationInfo(session,0,0,"admin",md5hash,15000)` → the control conv 0 auth message.

### LAN-only session: WORKING (prototype, 2026-11-29)
Prototype `tools/p2p_re/p2p_client.py` (copy of scratchpad version) ran a full session against the
robot with no cloud involvement except the static auth hash:
- Signalling over our own Tuya 3.3 socket, cmd 0x20, payload = AES-ECB(localKey, json), **no "3.3"
  version header** (with the header the robot replies `parse data error`). Robot replies on the same
  socket with cmd 0x20 frames: `answer`, `candidate`(s), `disconnect`. Several frames arrive in one
  TCP read, so parse 55AA frames yourself (tinytuya `receive()` dropped them).
- `msg.token` must be a **non-empty** ICE server list or the robot gathers no candidates at all;
  a dummy `[{"urls":"stun:<any LAN ip>:3478"}]` is enough. `tcp_token`/`log` can be `{}`.
- ICE roles: the **robot is CONTROLLING** (sends USE-CANDIDATE); we must be CONTROLLED
  (0x8029), answer its Binding Requests (XOR-MAPPED-ADDRESS + MI with *our* ice-pwd + FINGERPRINT)
  and take the address of the request carrying USE-CANDIDATE as the peer.
- Then KCP conv 0: auth (no reply), query → reply cmd 5 (1000-byte body), download (conv 5) →
  reply cmd 6; files start arriving after ~0.2 s and repeat every 3 s. 60 s run: 20 rounds, stable,
  no keepalive needed besides answering the robot's STUN checks.
- Disconnect frames of *previous* sessions can arrive: filter by `sessionid`.

### Integrated (2026-11-29, not committed yet)
- `custom_components/tuya_vacuum/p2p.py`: `P2PSession` thread (STUN/ICE, KCP, AES/HMAC, album commands).
- `LocalLink` routes cmd 0x20 frames to the session and queues outgoing signals on the existing socket.
- Coordinator starts the session while cleaning/returning/paused (if `p2p_password` option is set),
  stops it when docked/offline, renders map + path + robot every round (~3 s); image attribute `live`.
- Options flow: optional "P2P password" (8 hex chars); hash = md5(pw + "||" + localKey) computed at runtime.
- Tested in a throwaway HA instance with two real single-room runs: auto start/stop, survives an HA restart.
- Rare live path file with a 14-byte header (all points shifted by one byte) seen once for ~1 min:
  `parse_path_file` now picks the smoothest header offset; robot position = last on-grid point.

### Getting the P2P password (open problem for other users)
- It is per device, 8 hex chars, generated by the cloud; only the mobile API `thing.m.rtc.config.get` returns it.
- NOT in: OpenAPI `/v1.0/devices/{id}`, `/v2.0/cloud/thing/{id}`, `webrtc-configs` (IoT Video Live
  Stream service: only ICE servers + auth); not derivable from id/uuid/localKey.
- NOT in the HA "device sharing" (QR login) API: `/v1.0/m/ipc/...` config paths are `uri path invalid`,
  `stream/actions/allocate` (webrtc) returns `{}`.
- Current way: guided script `tools/p2p_password/extract_p2p_password.py` (+ README): rooted emulator or phone,
  Frida hook on `MessageDigest` MD5 inputs `<8 hex>||<localKey>`, verified against `sendAuthorizationInfo`.

RE scripts: `tools/p2p_re/` (hooks + pcap decoder). Captures stay out of git (contain session keys).
