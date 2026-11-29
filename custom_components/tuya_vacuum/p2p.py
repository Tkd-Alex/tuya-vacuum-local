"""Live map over Tuya P2P (LAN only).

The robot streams its map, cleaning path and navigation path every ~3 s over
a Tuya "IPC P2P" session. Everything happens on the LAN:

* signalling: JSON offer/answer/candidate messages wrapped in Tuya local
  protocol frames, command 0x20 (IPC_LAN_302), on the local session the
  integration already holds (see LocalLink);
* ICE: plain STUN connectivity checks on host candidates; the robot is the
  controlling agent and nominates us with USE-CANDIDATE;
* transport: KCP (stream mode) over UDP. Every segment payload is
  IV || AES-128-CBC(PKCS7) with the session key we put in the SDP, and every
  packet ends with HMAC-SHA1(key, header + payload);
* application: on conv 0 we authenticate ("admin",
  md5(p2p_password + "||" + local_key)), query the "ipc_sweeper_robot" album
  and start a download of the three *.stream files on conv 5; the robot then
  keeps pushing them.

See PROTOCOL.md for the byte layouts.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import queue
import secrets
import select
import socket
import string
import struct
import threading
import time
import zlib
from typing import Callable

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_LOGGER = logging.getLogger(__name__)

CMD_LAN_302 = 0x20
MAGIC = 0x12345678
ALBUM = b"ipc_sweeper_robot"
STREAM_FILES = (b"map.bin.stream", b"cleanPath.bin.stream", b"navPath.bin.stream")
DATA_CONV = 5
STUN_MAGIC = 0x2112A442
ICE_TIMEOUT = 10.0
DATA_TIMEOUT = 15.0


def auth_hash(p2p_password: str, local_key: str) -> str:
    return hashlib.md5(f"{p2p_password}||{local_key}".encode()).hexdigest()


def _rnd(n: int) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def _local_ip_towards(ip: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((ip, 9))
        return s.getsockname()[0]
    finally:
        s.close()


# ── STUN ────────────────────────────────────────────────────────────


def stun_build(mtype: int, txid: bytes, attrs: list[tuple[int, bytes]], mi_key: bytes) -> bytes:
    body = b""
    for t, v in attrs:
        body += struct.pack(">HH", t, len(v)) + v + b"\0" * (-len(v) % 4)
    hdr = struct.pack(">HHI", mtype, len(body) + 24, STUN_MAGIC) + txid
    body += struct.pack(">HH", 0x0008, 20) + hmac.new(mi_key, hdr + body, "sha1").digest()
    hdr = struct.pack(">HHI", mtype, len(body) + 8, STUN_MAGIC) + txid
    fp = (zlib.crc32(hdr + body) ^ 0x5354554E) & 0xFFFFFFFF
    body += struct.pack(">HHI", 0x8028, 4, fp)
    return struct.pack(">HHI", mtype, len(body), STUN_MAGIC) + txid + body


def stun_parse(data: bytes) -> tuple[int, bytes, dict[int, bytes]] | None:
    if len(data) < 20:
        return None
    mtype, length, magic = struct.unpack(">HHI", data[:8])
    if magic != STUN_MAGIC or mtype & 0xC000:
        return None
    attrs: dict[int, bytes] = {}
    i = 20
    while i + 4 <= min(len(data), 20 + length):
        t, ln = struct.unpack(">HH", data[i:i + 4])
        attrs[t] = data[i + 4:i + 4 + ln]
        i += 4 + ln + (-ln % 4)
    return mtype, data[8:20], attrs


def stun_integrity_ok(data: bytes, key: bytes) -> bool:
    """Verify MESSAGE-INTEGRITY (RFC 5389 15.4) of a STUN message with ``key``."""
    i = 20
    length = struct.unpack(">H", data[2:4])[0]
    while i + 4 <= min(len(data), 20 + length):
        t, ln = struct.unpack(">HH", data[i:i + 4])
        if t == 0x0008 and ln == 20:
            # Length field must cover everything up to and including this attribute.
            hdr = data[:2] + struct.pack(">H", i + 24 - 20) + data[4:20]
            expected = hmac.new(key, hdr + data[20:i], "sha1").digest()
            return hmac.compare_digest(expected, data[i + 4:i + 24])
        i += 4 + ln + (-ln % 4)
    return False


def _xor_mapped(ip: str, port: int) -> bytes:
    raw = bytes(a ^ b for a, b in zip(socket.inet_aton(ip), struct.pack(">I", STUN_MAGIC)))
    return struct.pack(">BBH", 0, 1, port ^ (STUN_MAGIC >> 16)) + raw


# ── crypto + KCP ────────────────────────────────────────────────────


class _Crypto:
    def __init__(self, key: bytes) -> None:
        self.key = key

    def encrypt(self, plain: bytes) -> bytes:
        iv = os.urandom(16)
        padder = padding.PKCS7(128).padder()
        data = padder.update(plain) + padder.finalize()
        enc = Cipher(algorithms.AES(self.key), modes.CBC(iv)).encryptor()
        return iv + enc.update(data) + enc.finalize()

    def decrypt(self, blob: bytes) -> bytes:
        dec = Cipher(algorithms.AES(self.key), modes.CBC(blob[:16])).decryptor()
        plain = dec.update(blob[16:]) + dec.finalize()
        return plain[:-plain[-1]]

    def tag(self, data: bytes) -> bytes:
        return hmac.new(self.key, data, "sha1").digest()


class _Conv:
    def __init__(self) -> None:
        self.snd_nxt = 0
        self.rcv_nxt = 0
        self.unacked: dict[int, tuple[float, bytes]] = {}
        self.rcv_buf: dict[int, bytes] = {}
        self.stream = bytearray()


class _Kcp:
    """Just enough KCP: stream mode, immediate ACKs, fixed-interval resend."""

    MSS = 1024
    KCP_PUSH, KCP_ACK = 0x51, 0x52

    def __init__(self, crypto: _Crypto, sendto: Callable[[bytes], None]) -> None:
        self._c = crypto
        self._sendto = sendto
        self._t0 = time.monotonic()
        self.convs: dict[int, _Conv] = {}

    def conv(self, n: int) -> _Conv:
        return self.convs.setdefault(n, _Conv())

    def _packet(self, conv: int, cmd: int, ts: int, sn: int, una: int, payload: bytes = b"") -> bytes:
        data = struct.pack("<IBBHIIII", conv, cmd, 0, 0x200, ts, sn, una, len(payload)) + payload
        return data + self._c.tag(data)

    def send(self, conv_n: int, data: bytes) -> None:
        cv = self.conv(conv_n)
        for i in range(0, len(data), self.MSS):
            ts = int((time.monotonic() - self._t0) * 1000) & 0xFFFFFFFF
            pkt = self._packet(conv_n, self.KCP_PUSH, ts, cv.snd_nxt, cv.rcv_nxt,
                               self._c.encrypt(data[i:i + self.MSS]))
            cv.unacked[cv.snd_nxt] = (time.monotonic(), pkt)
            cv.snd_nxt += 1
            self._sendto(pkt)

    def input(self, d: bytes) -> bool:
        """Feed one UDP datagram. Returns True if it carried new stream data."""
        if len(d) < 44:
            return False
        conv, cmd, _frg, _wnd, ts, sn, una, ln = struct.unpack("<IBBHIIII", d[:24])
        if cmd not in (self.KCP_PUSH, self.KCP_ACK) or len(d) < 44 + ln:
            return False
        if not hmac.compare_digest(self._c.tag(d[:24 + ln]), d[24 + ln:44 + ln]):
            _LOGGER.debug("P2P: dropping packet with bad tag")
            return False
        cv = self.conv(conv)
        for s in [s for s in cv.unacked if s < una]:
            del cv.unacked[s]
        if cmd == self.KCP_ACK:
            cv.unacked.pop(sn, None)
            return False
        new = False
        if sn >= cv.rcv_nxt and sn not in cv.rcv_buf:
            cv.rcv_buf[sn] = self._c.decrypt(d[24:24 + ln])
        while cv.rcv_nxt in cv.rcv_buf:
            cv.stream += cv.rcv_buf.pop(cv.rcv_nxt)
            cv.rcv_nxt += 1
            new = True
        self._sendto(self._packet(conv, self.KCP_ACK, ts, sn, cv.rcv_nxt))
        return new

    def resend(self) -> None:
        now = time.monotonic()
        for cv in self.convs.values():
            for sn, (sent, pkt) in list(cv.unacked.items()):
                if now - sent > 0.3:
                    cv.unacked[sn] = (now, pkt)
                    self._sendto(pkt)


# ── application messages ────────────────────────────────────────────


def _ctl_header(cmd: int, sub: int, typ: int, body_len: int) -> bytes:
    return struct.pack("<IHHIHHI", MAGIC, cmd, sub, 0, 100, typ, body_len)


def msg_auth(pw_hash: str) -> bytes:
    return struct.pack("<II", MAGIC, 0) + b"admin".ljust(32, b"\0") + pw_hash.encode().ljust(64, b"\0")


def msg_query() -> bytes:
    body = b"\xff\xff\xff\xff" + ALBUM.ljust(112, b"\0")
    return _ctl_header(5, 0, 12, len(body)) + body


def msg_download(files=STREAM_FILES, conv: int = DATA_CONV) -> bytes:
    body = struct.pack("<II", conv, 0) + ALBUM.ljust(52, b"\0") + struct.pack("<I", len(files))
    body += b"".join(f.ljust(48, b"\0") for f in files)
    return _ctl_header(6, 1, 13, len(body)) + body


# ── session ─────────────────────────────────────────────────────────


class P2PSession(threading.Thread):
    """Keeps a live P2P session open and reports the streamed files.

    ``send_signal(dict)`` must deliver a signalling message to the robot over
    the local Tuya session (cmd 0x20); incoming 0x20 messages are handed to
    :meth:`signal_in`. ``on_file(name, data)`` is called from this thread.
    """

    def __init__(self, device_id: str, device_ip: str, user_id: str, pw_hash: str,
                 send_signal: Callable[[dict], None],
                 on_file: Callable[[str, bytes], None]) -> None:
        super().__init__(name=f"tuya_vacuum_p2p_{device_id[-6:]}", daemon=True)
        self._dev = device_id
        self._ip = device_ip
        self._uid = user_id
        self._hash = pw_hash
        self._send_signal = send_signal
        self._on_file = on_file
        self._stop = threading.Event()
        self._signals: queue.Queue[dict] = queue.Queue()
        self.connected = False

    def stop(self) -> None:
        self._stop.set()

    def signal_in(self, msg: dict) -> None:
        self._signals.put(msg)

    def run(self) -> None:
        backoff = 3.0
        while not self._stop.is_set():
            try:
                if self._session():
                    backoff = 3.0
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("P2P session error: %s", err)
            self.connected = False
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 60.0)

    def _session(self) -> bool:
        """Run one session. Returns True if data was received."""
        while not self._signals.empty():
            self._signals.get_nowait()
        my_ip = _local_ip_towards(self._ip)
        ufrag, pwd, key = _rnd(4), _rnd(24), _rnd(16)
        crypto = _Crypto(key.encode())
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind((my_ip, 0))
        now = int(time.time())
        sid = f"{self._dev}{now}{_rnd(8)}"
        header = {"from": self._uid, "to": self._dev, "sessionid": sid, "moto_id": "",
                  "trace_id": f"ipc_p2p_android_{self._dev}_{now * 1000}", "is_pre": 0,
                  "p2p_skill": 1603, "security_level": 3, "path": "lan"}
        sdp = (
            f"v=0\r\no=- {now} 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\na=group:BUNDLE imm0\r\n"
            f"a=msid-semantic: WMS {sid}\r\nm=application 9 imm 6001\r\nc=IN IP4 0.0.0.0\r\n"
            f"a=rtcp:9 IN IP4 0.0.0.0\r\na=ice-ufrag:{ufrag}\r\na=ice-pwd:{pwd}\r\n"
            f"a=ice-options:trickle\r\na=aes-key:{key.encode().hex()}\r\na=mid:imm0\r\n"
            f"a=rtpmap:6001 AES/KCP 330\r\na=ssrc:0 cname:{self._uid}\r\n"
        )
        # A non-empty ICE server list is required or the robot gathers no candidates.
        self._send_signal({"header": {**header, "type": "offer"},
                           "msg": {"sdp": sdp, "preconnect": True, "tcp_token": {}, "log": {},
                                   "token": [{"urls": f"stun:{my_ip}:3478"}]}})
        self._send_signal({"header": {**header, "type": "candidate"},
                           "msg": {"candidate": f"a=candidate:1 1 UDP 2130706431 {my_ip} "
                                                f"{udp.getsockname()[1]} typ host\r\n"}})
        peer: tuple[str, int] | None = None
        kcp = _Kcp(crypto, lambda b: udp.sendto(b, peer))
        r_ufrag = r_pwd = None
        r_cands: list[tuple[str, int]] = []
        tiebreak = os.urandom(8)
        started = last_check = time.monotonic()
        last_data = 0.0
        partial: dict[str, list[bytes]] = {}
        got_data = False
        try:
            while not self._stop.is_set():
                now_m = time.monotonic()
                if peer is None and now_m - started > ICE_TIMEOUT:
                    raise TimeoutError("ICE timeout")
                if peer is not None and now_m - max(last_data, started) > DATA_TIMEOUT:
                    raise TimeoutError("no data")
                while not self._signals.empty():
                    msg = self._signals.get_nowait()
                    hdr = msg.get("header", {})
                    if hdr.get("sessionid") != sid:
                        continue
                    typ, body = hdr.get("type"), msg.get("msg") or {}
                    if typ == "answer":
                        for line in body.get("sdp", "").split("\r\n"):
                            if line.startswith("a=ice-ufrag:"):
                                r_ufrag = line.split(":", 1)[1]
                            elif line.startswith("a=ice-pwd:"):
                                r_pwd = line.split(":", 1)[1]
                    elif typ == "candidate":
                        c = body.get("candidate", "").split()
                        if len(c) >= 8 and c[7] == "host" and "." in c[4]:
                            r_cands.append((c[4], int(c[5])))
                    elif typ == "disconnect":
                        raise ConnectionError(f"robot closed the session: {body}")
                # Our checks (controlled role) keep NAT/consent state fresh on both sides.
                if peer is None and r_pwd and r_cands and now_m - last_check > 0.2:
                    last_check = now_m
                    for cand in r_cands:
                        attrs = [(0x0006, f"{r_ufrag}:{ufrag}".encode()),
                                 (0x0024, struct.pack(">I", 1853824767)),
                                 (0x8029, tiebreak)]
                        udp.sendto(stun_build(0x0001, os.urandom(12), attrs, r_pwd.encode()), cand)
                if peer is not None:
                    kcp.resend()
                ready, _, _ = select.select([udp], [], [], 0.1)
                if not ready:
                    continue
                data, addr = udp.recvfrom(65536)
                stun = stun_parse(data)
                if stun:
                    mtype, txid, attrs = stun
                    if mtype == 0x0001:
                        # Only the robot knows our ice-pwd (it travelled encrypted on the
                        # local session): drop checks that are not from it, otherwise any
                        # host on the LAN could get itself nominated and receive the auth hash.
                        if (addr[0] != self._ip or r_ufrag is None
                                or attrs.get(0x0006) != f"{ufrag}:{r_ufrag}".encode()
                                or not stun_integrity_ok(data, pwd.encode())):
                            _LOGGER.debug("P2P: ignoring unauthenticated STUN request from %s", addr[0])
                            continue
                        udp.sendto(stun_build(0x0101, txid, [(0x0020, _xor_mapped(*addr))],
                                              pwd.encode()), addr)
                        if peer is None and 0x0025 in attrs:  # nominated by the robot
                            peer = addr
                            self.connected = True
                            _LOGGER.debug("P2P connected to %s:%s", *addr)
                            kcp.send(0, msg_auth(self._hash))
                            kcp.send(0, msg_query())
                    continue
                if peer is None or addr != peer or not kcp.input(data):
                    continue
                self._handle_control(kcp)
                for name, blob in self._take_files(kcp.conv(DATA_CONV).stream, partial):
                    last_data = time.monotonic()
                    got_data = True
                    self._on_file(name, blob)
        finally:
            try:
                self._send_signal({"header": {**header, "type": "disconnect"},
                                   "msg": {"close_reason_local": 0, "close_reason": 0}})
            except Exception:  # noqa: BLE001
                pass
            udp.close()
        return got_data

    def _handle_control(self, kcp: _Kcp) -> None:
        stream = kcp.conv(0).stream
        while len(stream) >= 20:
            magic, cmd, _sub, _flag, _a, _typ, blen = struct.unpack("<IHHIHHI", stream[:20])
            if magic != MAGIC:
                _LOGGER.debug("P2P: unexpected control data, resetting")
                stream.clear()
                return
            if len(stream) < 20 + blen:
                return
            body = bytes(stream[20:20 + blen])
            del stream[:20 + blen]
            if cmd == 5:  # album listing -> start the streams
                kcp.send(0, msg_download())
            elif cmd == 6:
                status = struct.unpack("<I", body[4:8])[0] if len(body) >= 8 else -1
                _LOGGER.debug("P2P download started (status %s)", status)

    @staticmethod
    def _take_files(stream: bytearray, partial: dict[str, list[bytes]]):
        while len(stream) >= 80:
            chunk = struct.unpack("<I", stream[68:72])[0]
            if len(stream) < 80 + chunk:
                return
            msg = bytes(stream[:80 + chunk])
            del stream[:80 + chunk]
            name = msg[20:68].split(b"\0")[0].decode(errors="replace")
            last = struct.unpack("<I", msg[76:80])[0]
            partial.setdefault(name, []).append(msg[80:])
            if last:
                yield name, b"".join(partial.pop(name))
