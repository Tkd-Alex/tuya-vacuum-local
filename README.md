# Tuya Vacuum Local

<p align="center">
  <img src="https://raw.githubusercontent.com/Tkd-Alex/tuya-vacuum-local/main/custom_components/tuya_vacuum/brand/logo.svg" width="150" height="150" alt="Tuya Vacuum Local Logo">
</p>

Home Assistant integration for Tuya-based laser robot vacuums (developed on the
**Philips HomeRun 3000 Aqua XU3100**). Local push control, the Tuya Cloud map and,
optionally, a **live map over the LAN** (Tuya P2P).

- **Room cleaning** in any order, with different suction / water / passes per room
- Native **`vacuum.clean_area`** support → HA areas, Assist, Matter (Alexa, Google, Apple)
- One **"Clean <room>" button** per room — easy automations and voice routines
- **Map** with room names, charger, last cleaning path and restricted zones; the
  rooms being cleaned are highlighted live (also when started from the app or voice)
- Optional **live map**: robot position and cleaning path refreshed every ~3 s during a
  run, straight from the robot over the LAN, like the official app
- **Lovelace card + sidebar panel**: tap rooms, press Start — edit a room only if you want
- Sensors: battery, status, area, time, consumables; selects for suction, water and cleaning mode
- Self-healing connection: finds the robot again if its IP changes, refreshes the local key from the cloud

## Liectroux X6 (standard Tuya protocol)

Tested on a Liectroux X6 (product `usplrlxetnlmagaj`, local protocol 3.3). After adding the
device, enable **Standard Tuya protocol** in the integration options. Zone and spot cleaning
still use the original frames and were not tested on this model.

## Installation

1. HACS → ⋮ → *Custom repositories* → `https://github.com/Tkd-Alex/tuya-vacuum-local` (Integration)
2. Install **Tuya Vacuum Local**, restart Home Assistant
3. *Settings → Devices & services → Add integration → Tuya Vacuum Local*

| Field | Where to find it |
|---|---|
| Device ID, Local key | `pip install tinytuya && python -m tinytuya wizard` |
| IP address | your router (give the robot a DHCP reservation; if it changes anyway the integration finds it again) |
| Tuya Cloud Client ID / Secret / region | [platform.tuya.com](https://platform.tuya.com) → Cloud → your project → Overview. Optional, but needed for the **map and room names** |
| P2P password *(options, optional)* | Enables the **live map** — see [Live map](#live-map) |

> **Two local connections max.** The robot accepts only two local TCP sessions.
> This integration uses one; `tuya-local` (optional) can keep the other. Close other
> local tools (LocalTuya, scripts) or the integration will log that it is refused.

Rooms are read from the robot's map automatically — split, merge and rename them in
the Tuya / Philips app, the integration follows.

## How cleaning settings work

Three layers, from most to least specific — you only need the first one if you want:

1. **What you choose for a run** (card, `clean_rooms` action): applies to that run only.
2. **Cleaning mode** select (`select.<name>_cleaning_mode`):
   | Option | Effect on room cleaning |
   |---|---|
   | `auto` | use each room's preferences as they are |
   | `vacuum` | water off (suction from the room preference) |
   | `vacuum_and_mop` | water on (room preference, or *medium* if the room has none) |
   | `mop` | water on, suction eco |

   Voice assistants and Matter use this select for "vacuum" vs "mop"; a good default is `vacuum`.
3. **Room preferences** stored in the robot (like the app's *cleaning plan*): suction,
   water, passes per room. Change them in the app or with:
   ```yaml
   action: tuya_vacuum.set_room_preferences
   target: { entity_id: vacuum.orsetto }
   data: { rooms: [Bagno], suction: max, water: high, passes: 2 }
   ```
   They are visible in the vacuum's `room_settings` attribute.

**Whole home** (Start with no rooms) uses the global *Suction* and *Mop water* selects.

## Usage

### Card / panel
A **sidebar panel** is added automatically. For dashboards (no resource to add):

```yaml
type: custom:tuya-vacuum-card
entity: vacuum.orsetto
# map_entity: image.orsetto_map   # optional, auto-detected
# title: Orsetto                   # optional
# show_map: false                  # optional
```

1. Tap rooms on the map or the chips — the order you tap is the cleaning order.
2. Each selected room shows its preferences in one line; press **Start** to use them,
   or tap the line to change mode / suction / water / passes for that room only.
3. With no room selected, **Start** cleans the whole home.

Zoom with the mouse wheel or pinch, drag to move, double-tap to reset.

### Native tile card
The built-in tile card works too: add the **Vacuum commands** and **Fan speed**
features to the vacuum, and **Select options** tiles for the cleaning-mode and mop-water selects.

### Actions

```yaml
# Clean rooms in order (names as in the app, or ids). Each setting is optional and
# can be one value for all rooms or a list with one value per room.
action: tuya_vacuum.clean_rooms
target: { entity_id: vacuum.orsetto }
data:
  rooms: [Cucina, Bagno]
  suction: [max, normal]     # gentle | normal | strong | max
  water: [low, "off"]        # off | low | medium | high
  passes: [1, 2]             # 1-5

# Native HA action (map rooms to areas first: vacuum entity settings → Areas)
action: vacuum.clean_area
target: { entity_id: vacuum.orsetto }
data: { cleaning_area_id: [cucina] }
```

Also available: `tuya_vacuum.clean_zone`, `tuya_vacuum.get_rooms` (returns rooms
and their preferences), `tuya_vacuum.refresh_map`, and one `button.<name>_clean_<room>`
per room.

Example automation — vacuum the kitchen every day at noon:

```yaml
triggers:
  - trigger: time
    at: "12:00:00"
actions:
  - action: button.press
    target: { entity_id: button.orsetto_clean_kitchen }
```

### Matter / Alexa ([Home-Assistant-Matter-Hub](https://github.com/riddix/home-assistant-matter-hub))
1. Map the vacuum segments to HA areas (vacuum entity settings → Areas).
2. In HAMH create a **separate bridge in Server Mode** containing only the vacuum
   (Alexa does not discover robot vacuums inside a normal bridge).
3. In the bridge's entity mapping set **Cleaning mode entity** to the cleaning-mode
   select, then restart the bridge. The log should list *Vacuum, Vacuum & Mop, Mop*.
4. Pair with Alexa (Add device → Matter). Rooms appear as modes named after the room:
   *"Alexa, start <name> in the kitchen"*, *"Alexa, send <name> to the dock"*.
   Alexa currently does not forward stop/pause for Matter robot vacuums.

## Live map
Like the official app, the integration can show the **robot's position and the path
being cleaned in real time** (refreshed every ~3 s) instead of only after the run.
The data comes straight from the robot over your LAN (Tuya P2P): no cloud calls while
cleaning.

**Enable it**
1. Get your robot's **P2P password** (8 hexadecimal characters). Tuya only gives it
   to its own app, so it has to be read once from the app with the guided script
   [`tools/p2p_password`](tools/p2p_password/README.md). The script uses an Android
   emulator and takes about 20 minutes the first time.
2. *Settings → Devices & services → Tuya Vacuum Local → Configure* → paste it in
   **P2P password (live map)**.

**How it behaves**
- The live session starts when the robot starts cleaning (also when started from the
  app or by voice) and stops when it docks. Between runs the map shows the last run
  from the cloud, as before.
- The card shows a red **LIVE** badge on the map; it turns grey if no update arrived
  for 15 s. The map entity has a `live` attribute (`true`/`false`) and
  `vacuum_position`.
- Signalling uses the local connection the integration already holds (no third TCP
  session). The data itself flows over UDP: Home Assistant and the robot must be able to
  reach each other directly. Different VLANs or Wi-Fi client isolation break it.
- The password does not depend on the local key, so re-pairing the robot does not
  require extracting it again.
- To debug it without Home Assistant: [`tools/p2p_re`](tools/p2p_re/README.md)
  (`p2p_live_test.py`).

Without the password everything else works as before: while cleaning, the map
highlights the rooms being cleaned, and the path of the run is downloaded from the
cloud a few minutes after docking.

## Protocol
See [PROTOCOL.md](./PROTOCOL.md) — commands are even, reports odd; room cleaning is a
single `0x52` frame on DP15; dock is `DP4=chargego`. The live map (signalling over
command 0x20, ICE, KCP with AES/HMAC, the streamed files) is in
[PROTOCOL.md → Live map](./PROTOCOL.md#live-map-tuya-p2p).

## License
MIT
