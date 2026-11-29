# Task: live robot position / cleaning path via Tuya P2P

Paste this file (or point to it) at the start of a new session.

## Goal
Show the robot's **live position and the path being cleaned** on the map of the
`tuya_vacuum` Home Assistant integration (this repo), like the official Tuya app
does during a run. End result: the coordinator receives live pose/path updates and
the map image + card (`custom_components/tuya_vacuum/frontend/tuya-vacuum-card.js`)
draw them while cleaning.

## What is already known (verified)
- Robot: Philips HomeRun 3000 Aqua XU3100, Tuya product `wmxapn5hrbtuaw36`,
  device id `bfbaf2aecdc0215e2ap8o8`, LAN IP 192.168.1.174, Tuya protocol 3.3.
- Local key and Tuya Cloud credentials: in the HA config entry of
  `tuya_vacuum` (entry "Orsetto lavatore") — never commit them.
- Control protocol is solved and documented in `PROTOCOL.md` (DP15 frames,
  commands even / reports odd, 0x52 room clean, map file format, no-go zones 0x39).
- Live position is **not** available locally (DP14 never carries data, DP16
  `request` gets no reply) nor via REST (`/v1.0/users/sweepers/file/{id}/realtime-map`
  is always empty). The cloud only publishes map + path **after a completed run**.
- So the app gets live data over **Tuya P2P**. Reference implementation for a
  similar robot: jeppesens/eufy-clean PR #182 (`api/p2p/framing.py`, `p2p_map.py`,
  `docs/P2P_MAP_CHANNEL.md`): signalling over the local Tuya 3.3 socket with the
  local key, RTC config from a cloud session, ICE (attr 0x802A), KCP transport
  with HMAC-tagged ACKs, LZ4 + protobuf payloads (pose, path, rooms).
  Tuya docs: developer.tuya.com → Android sweeper P2P.

## Plan
1. **Emulator** (user's PC, KVM available): existing AVD `Medium_Phone`
   (API 36, `google_apis_playstore`) is NOT rootable → create an AVD from a
   `google_apis` x86_64 image (ARM translation included) so `adb root` works.
   SDK: `~/Android/Sdk` (sdkmanager/avdmanager in `cmdline-tools/*/bin`).
2. **User** installs Tuya Smart in the emulator and logs in (their account).
   Do not handle their password.
3. **Claude**: push `frida-server`, find the P2P native libs of the Tuya app
   (`lib*P2P*`, `libThing*`), hook send/recv after decryption, start a run in the
   app and record the session: signalling messages, RTC/session API calls, and the
   decrypted map/pose/path frames.
4. Decode the frames (compare with the eufy-clean protobuf/LZ4 layout), then decide
   whether a Python P2P client is feasible (eufy-clean shows it is, ~2–3k lines).
5. Implement as an optional live feed in the coordinator (start when cleaning
   starts, stop on dock), render pose/path on the map; keep it off by default.

## Constraints (important)
- **Ask before any command that makes the robot move or make noise** (start,
  dock, locate). Silent queries (e.g. DP15 `0x4C` while docked) are fine.
- The robot accepts **only 2 local TCP sessions**: the HA integration holds one,
  `tuya-local` the other. For local experiments ask the user to disable one of them
  temporarily.
- Production HA at 192.168.1.83 (MCP available). **Do not touch the main
  Home-Assistant-Matter-Hub bridge** (12 devices, used by Alexa). The robot has its
  own Server-Mode bridge (port 5541).
- Phone with the Tuya app (OnePlus 7, not rooted) is reachable via
  `adb connect 192.168.1.172:5555` for screenshots/UI only.
- Use the project venv: `venv/bin/python` (tinytuya, requests, lz4, Pillow,
  homeassistant 2026.11 for a throwaway test instance).
