# Tuya Vacuum Local

<p align="center">
  <img src="https://raw.githubusercontent.com/Tkd-Alex/tuya-vacuum-local/main/custom_components/tuya_vacuum/brand/logo.svg" width="150" height="150" alt="Tuya Vacuum Local Logo">
</p>

Home Assistant integration for Tuya-based laser robot vacuums (developed on the
**Philips HomeRun 3000 Aqua XU3100**). Local push control plus the Tuya Cloud map.

- **Room cleaning** in any order, with per-room suction / water / passes
- Native **`vacuum.clean_area`** support → HA areas, Assist, Matter (Alexa, Google, Apple)
- One **"Clean <room>" button** per room — easy automations and voice routines
- **Map** with room names, charger, last cleaning path and restricted zones
- **Lovelace card + sidebar panel** with clickable rooms (no extra resources to add)
- Sensors: battery, status, area, time, consumables; selects for suction, water and cleaning mode
- Self-healing connection: finds the robot again if its IP changes, refreshes the local key from the cloud

## Installation

1. HACS → ⋮ → *Custom repositories* → `https://github.com/Tkd-Alex/tuya-vacuum-local` (Integration)
2. Install **Tuya Vacuum Local**, restart Home Assistant
3. *Settings → Devices & services → Add integration → Tuya Vacuum Local*

You need the **device id** and **local key** (`python -m tinytuya wizard`) and,
for the map and room names, a Tuya IoT Cloud project (*Client ID / Secret*, region).

> **Two local connections max.** The robot accepts only two local TCP sessions.
> This integration uses one; `tuya-local` (optional) can keep the other.

## Usage

### Card / panel
A **sidebar panel** is added automatically. For dashboards:

```yaml
type: custom:tuya-vacuum-card
entity: vacuum.orsetto
```

Tap rooms on the map (order matters), choose vacuum / mop / both or keep each room's
preferences, press **Start**.

### Actions

```yaml
# Clean rooms in order (names as in the app, or ids)
action: tuya_vacuum.clean_rooms
target: { entity_id: vacuum.orsetto }
data:
  rooms: [Cucina, Bagno]
  suction: strong        # optional: gentle | normal | strong | max
  water: "off"           # optional: off | low | medium | high
  passes: 1              # optional: 1-5

# Native HA action (map rooms to areas first: entity settings → "Areas")
action: vacuum.clean_area
target: { entity_id: vacuum.orsetto }
data: { cleaning_area_id: [cucina] }
```

Also available: `tuya_vacuum.set_room_preferences`, `tuya_vacuum.clean_zone`,
`tuya_vacuum.get_rooms` (returns the room list), `tuya_vacuum.refresh_map`.

The **Cleaning mode** select (`auto` = room preferences, `vacuum`, `mop`,
`vacuum_and_mop`) is applied to the next room clean — this is what voice
assistants use for "vacuum the kitchen" vs "mop the kitchen".

### Matter / Alexa ([Home-Assistant-Matter-Hub](https://github.com/riddix/home-assistant-matter-hub))
1. Map the vacuum segments to HA areas (vacuum entity settings).
2. In HAMH create a **separate bridge in Server Mode** containing only the vacuum
   (Alexa does not discover bridged robot vacuums).
3. Set *Cleaning mode entity* to the cleaning-mode select if it is not auto-detected.

## Live position
Not available yet: the robot sends its live position only over Tuya P2P to the app.
The map shows the path of the last cleaning, downloaded a few minutes after docking.

## Protocol
See [PROTOCOL.md](./PROTOCOL.md) — commands are even, reports odd; room cleaning is a
single `0x52` frame on DP15; dock is `DP4=chargego`.

## License
MIT
