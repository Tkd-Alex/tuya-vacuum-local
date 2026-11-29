#!/usr/bin/env python3
"""Decrypt a captured Tuya P2P (sweeper) session from a pcap.

    python3 decode_pcap.py capture.pcap --robot 192.168.1.50 --key <aes-key> [--out DIR]

--key is the session key from the SDP (`a=aes-key:<32 hex>`): pass the 32 hex
characters, or the 16-character ASCII string they encode. Get it from a Frida
log of the app (frida_session_logger.js prints the offer/answer) or from your
own client.

The tool needs `tshark` to read the pcap. It verifies the HMAC of every KCP
packet, decrypts each segment (IV || AES-128-CBC, PKCS7), rebuilds the KCP
streams per direction/conv, prints the control messages (conv 0) and
reassembles the files pushed on the data conv (map.bin.stream, ...).
See docs/P2P_LIVE_TASK.md for the format.
"""
from __future__ import annotations

import argparse
import collections
import hmac
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = 0x12345678
CTL_NAMES = {0: "auth", 5: "query album", 6: "start download"}


def parse_key(k: str) -> bytes:
    k = k.strip()
    if len(k) == 32:
        return bytes.fromhex(k)
    if len(k) == 16:
        return k.encode()
    sys.exit("--key must be 32 hex chars or a 16-char string")


def udp_payloads(pcap: Path, robot: str) -> list[tuple[float, str, bytes]]:
    if not shutil.which("tshark"):
        sys.exit("tshark not found (install Wireshark/tshark)")
    out = subprocess.run(
        ["tshark", "-r", str(pcap), "-Y", f"udp && ip.addr=={robot} && !stun",
         "-T", "fields", "-e", "frame.time_relative", "-e", "ip.src", "-e", "udp.payload"],
        capture_output=True, text=True, check=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[2]:
            rows.append((float(parts[0]), parts[1], bytes.fromhex(parts[2].replace(":", ""))))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcap", type=Path)
    ap.add_argument("--robot", required=True, help="robot IP address")
    ap.add_argument("--key", required=True, help="session AES key (32 hex or 16 chars)")
    ap.add_argument("--out", type=Path, help="write reassembled files here")
    args = ap.parse_args()
    key = parse_key(args.key)

    def decrypt(seg: bytes) -> bytes:
        dec = Cipher(algorithms.AES(key), modes.CBC(seg[:16])).decryptor()
        plain = dec.update(seg[16:]) + dec.finalize()
        return plain[:-plain[-1]]

    segs: dict[tuple[str, int], dict[int, bytes]] = collections.defaultdict(dict)
    stats = collections.Counter()
    for _t, src, d in udp_payloads(args.pcap, args.robot):
        if len(d) < 44:
            stats["short"] += 1
            continue
        conv, cmd, _frg, _wnd, _ts, sn, _una, ln = struct.unpack("<IBBHIIII", d[:24])
        if cmd not in (0x51, 0x52) or len(d) < 44 + ln:
            stats["not kcp"] += 1
            continue
        if not hmac.compare_digest(hmac.new(key, d[:24 + ln], "sha1").digest(), d[24 + ln:44 + ln]):
            stats["bad hmac"] += 1
            continue
        stats["push" if cmd == 0x51 else "ack"] += 1
        if cmd == 0x51:
            who = "robot" if src == args.robot else "app"
            segs[(who, conv)].setdefault(sn, decrypt(d[24:24 + ln]))
    print("packets:", dict(stats))
    if not segs:
        sys.exit("no decryptable KCP data (wrong key or robot IP?)")

    for (who, conv), by_sn in sorted(segs.items()):
        sns = sorted(by_sn)
        gaps = sns[-1] - sns[0] + 1 - len(sns)
        stream = b"".join(by_sn[s] for s in sns)
        print(f"\n== {who} conv {conv}: {len(sns)} segments, {len(stream)} bytes"
              + (f", {gaps} missing segments" if gaps else ""))
        if conv == 0:
            i = 0
            while i + 8 <= len(stream):
                magic, cmd = struct.unpack("<II", stream[i:i + 8])
                if magic != MAGIC:
                    print("   (unexpected bytes, stopping)")
                    break
                if cmd == 0 and who == "app":  # auth: no length field, fixed 104 bytes
                    user = stream[i + 8:i + 40].split(b"\0")[0].decode(errors="replace")
                    hash_len = len(stream[i + 40:i + 104].rstrip(b"\0"))
                    print(f"   auth user={user!r} hash=<{hash_len} chars, not shown>")
                    i += 104
                    continue
                _m, c, sub, flag, _a, typ, blen = struct.unpack("<IHHIHHI", stream[i:i + 20])
                body = stream[i + 20:i + 20 + blen]
                print(f"   cmd {c} ({CTL_NAMES.get(c, '?')}) sub={sub} {'reply' if flag else 'request'} "
                      f"type={typ} len={blen}: {body[:48].hex()}")
                i += 20 + blen
        else:
            files: dict[str, list[bytes]] = {}
            done = collections.Counter()
            i = 0
            while i + 80 <= len(stream):
                chunk = struct.unpack("<I", stream[i + 68:i + 72])[0]
                msg = stream[i:i + 80 + chunk]
                if len(msg) < 80 + chunk:
                    break
                i += 80 + chunk
                name = msg[20:68].split(b"\0")[0].decode(errors="replace")
                total, last = struct.unpack("<II", msg[72:80])
                files.setdefault(name, []).append(msg[80:])
                if last:
                    blob = b"".join(files.pop(name))
                    done[name] += 1
                    print(f"   {name}: {len(blob)} bytes (header says {total})")
                    if args.out:
                        args.out.mkdir(parents=True, exist_ok=True)
                        (args.out / f"{name}.{done[name]}").write_bytes(blob)
            print("   files:", dict(done))


if __name__ == "__main__":
    main()
