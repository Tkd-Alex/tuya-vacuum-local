# P2P research tools

Tools used to reverse-engineer and debug the Tuya P2P live map. The protocol is
described in [`PROTOCOL.md`](../../PROTOCOL.md#live-map-tuya-p2p); the research
log is in [`docs/P2P_LIVE_TASK.md`](../../docs/P2P_LIVE_TASK.md). To get the
**P2P password** use [`../p2p_password`](../p2p_password/README.md).

| File | Purpose |
|---|---|
| `p2p_live_test.py` | Open a live session **without Home Assistant**, using the integration's own `p2p.py`. Prints/saves what the robot streams. |
| `decode_pcap.py` | Decrypt a captured session (pcap + session key): verifies HMACs, rebuilds the KCP streams, prints control messages, reassembles the streamed files. |
| `frida_session_logger.js` | Frida script that logs the app's P2P JNI calls (signalling, RTC config, auth, file-transfer callbacks). |

## `p2p_live_test.py` — check the live map from a PC

```bash
pip install tinytuya cryptography pillow
python3 tools/p2p_re/p2p_live_test.py --ip 192.168.1.50 --device-id bf0123... \
    --local-key '<local key>' --p2p-password 1a2b3c4d --seconds 20 --save /tmp/p2p
```

Example output (robot docked; it streams even when idle):

```text
local session ok, robot status: charge_done
17:22:48  map.bin.stream           7424 B
17:22:48  cleanPath.bin.stream      461 B  points=112 robot=(27, -28)
17:22:48  navPath.bin.stream         13 B
...
done: 12 files {'map.bin.stream': 4, 'cleanPath.bin.stream': 4, 'navPath.bin.stream': 4}
```

- It is read-only: no robot commands are sent.
- The robot accepts **only two local TCP sessions**. If Home Assistant and another
  client (tuya-local, LocalTuya, ...) are connected, stop one of them first.
- `no data received` usually means a wrong P2P password, or UDP blocked between
  this computer and the robot (different VLAN, client isolation on the Wi-Fi).
- The local key ends up in your shell history and process list: use it on your own
  machine only.

## `decode_pcap.py` — decrypt a capture

Capture the UDP traffic between the app and the robot (e.g. `tcpdump -i any -w
p2p.pcap udp` inside a rooted emulator, or on your router), and get the session
AES key from the SDP offer (`a=aes-key:<32 hex>`), which `frida_session_logger.js`
logs.

```bash
python3 tools/p2p_re/decode_pcap.py p2p.pcap --robot 192.168.1.50 \
    --key 4142434445464748494a4b4c4d4e4f50 --out decoded/
```

```text
packets: {'push': 185, 'ack': 15}

== app conv 0: 3 segments, 468 bytes
   auth user='admin' hash=<32 chars, not shown>
   cmd 5 (query album) sub=0 request type=12 len=116: ffffffff6970635f73776565...
   cmd 6 (start download) sub=1 request type=13 len=208: 0500000000000000697063...
== robot conv 0: 2 segments, 1048 bytes
   cmd 5 (query album) sub=0 reply type=12 len=1000: ...
   cmd 6 (start download) sub=1 reply type=13 len=8: 0500000001000000
== robot conv 5: 180 segments, 110952 bytes
   map.bin.stream: 7716 bytes (header says 7716)
   ...
```

Requires `tshark` and `cryptography`.

## `frida_session_logger.js` — watch the app

Needs a rooted Android device or emulator with `frida-server` running. The
[`p2p_password`](../p2p_password/README.md) wizard sets one up (`avd`, `start`,
`frida`, `app` steps).

```bash
PID=$(adb -s emulator-5584 shell pidof com.tuya.smart)
frida -D emulator-5584 -p $PID -l tools/p2p_re/frida_session_logger.js > session.log
# then open the robot's page in the app
```

Attach to the running app; do not spawn it with `-f`. The log contains secrets
(session keys, the authorization hash, cloud tokens): keep it private.
