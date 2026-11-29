#!/usr/bin/env python3
"""Open a live P2P session with the robot outside Home Assistant.

Uses the integration's own implementation (custom_components/tuya_vacuum/p2p.py)
and a direct local Tuya connection for the signalling, then prints what the
robot streams and optionally saves the files.

    python3 p2p_live_test.py --ip 192.168.1.50 --device-id bf... \
        --local-key 'xxxxxxxxxxxxxxxx' --p2p-password 1a2b3c4d --seconds 20 --save out/

Read-only: it never sends a robot command. The robot accepts only 2 local TCP
sessions; if Home Assistant and another client (e.g. tuya-local) hold them,
stop one first. The robot streams even while docked, so no cleaning run is needed.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import queue
import sys
import time
from pathlib import Path

import tinytuya

REPO = Path(__file__).resolve().parents[2]
P2P_PATH = REPO / "custom_components" / "tuya_vacuum" / "p2p.py"
MAP_DECODER_PATH = REPO / "custom_components" / "tuya_vacuum" / "map_decoder.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", required=True, help="robot IP address")
    ap.add_argument("--device-id", required=True)
    ap.add_argument("--local-key", required=True)
    ap.add_argument("--p2p-password", required=True, help="8 hex chars, see tools/p2p_password")
    ap.add_argument("--version", type=float, default=3.3, help="Tuya protocol version (default 3.3)")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--save", metavar="DIR", help="save every received file (name.N) here")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("tinytuya", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    p2p = _load("p2p", P2P_PATH)
    md = _load("map_decoder", MAP_DECODER_PATH)

    if p2p.CMD_LAN_302 not in tinytuya.NO_PROTOCOL_HEADER_CMDS:
        tinytuya.NO_PROTOCOL_HEADER_CMDS.append(p2p.CMD_LAN_302)
    dev = tinytuya.Device(args.device_id, args.ip, args.local_key, version=args.version, persist=True)
    dev.set_socketTimeout(0.2)
    st = dev.status()
    if not st or "dps" not in st:
        sys.exit(f"Local connection failed: {st}  (wrong key/IP, or both local sessions in use)")
    print(f"local session ok, robot status: {st['dps'].get('5')}")

    out_q: queue.Queue[dict] = queue.Queue()
    save = Path(args.save) if args.save else None
    if save:
        save.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    latest: dict[str, bytes] = {}

    def on_file(name: str, data: bytes) -> None:
        counts[name] = counts.get(name, 0) + 1
        latest[name] = data
        extra = ""
        if name.startswith("cleanPath") and "map.bin.stream" in latest:
            vmap = md.parse_map(latest["map.bin.stream"])
            vmap.path = md.parse_path_file(data)
            extra = f"  points={len(vmap.path)} robot={md.last_valid_point(vmap)}"
        print(f"{time.strftime('%H:%M:%S')}  {name:22s} {len(data):6d} B{extra}", flush=True)
        if save:
            (save / f"{name}.{counts[name]}").write_bytes(data)

    session = p2p.P2PSession(args.device_id, args.ip, "tuya_vacuum_local",
                             p2p.auth_hash(args.p2p_password.lower(), args.local_key),
                             out_q.put, on_file)
    session.start()
    end = time.time() + args.seconds

    def pump_out() -> None:
        while not out_q.empty():
            raw = json.dumps(out_q.get(), separators=(",", ":")).encode()
            dev._send_receive(tinytuya.MessagePayload(p2p.CMD_LAN_302, raw), getresponse=False)

    try:
        while time.time() < end:
            pump_out()
            msg = dev.receive()
            if isinstance(msg, dict) and "header" in msg:
                session.signal_in(msg)
    except KeyboardInterrupt:
        pass
    finally:
        session.stop()
        time.sleep(0.5)
        pump_out()  # the session's "disconnect" message
        dev.close()
    total = sum(counts.values())
    print(f"done: {total} files {counts}" if total else
          "no data received (wrong P2P password? UDP blocked between this host and the robot?)")
    sys.exit(0 if total else 1)


if __name__ == "__main__":
    main()
