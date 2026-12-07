# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Icom native LAN remote protocol (as used by RS-BA1), client side.

Control stream on UDP 50001 (login/auth), CI-V stream on UDP 50002.
Packet layouts follow the publicly documented reverse engineering of the
protocol (kappanhang, MIT; wfview). This is an independent implementation.

Every packet starts with a 16-byte header:
  0..3   total length, uint32 LE
  4..5   type, uint16 LE   (0 data/idle, 1 retransmit req, 3 are-you-there,
                            4 I-am-here, 5 disconnect, 6 are-you-ready, 7 ping)
  6..7   sequence, uint16 LE
  8..11  sender id, uint32 BE
  12..15 receiver id, uint32 BE
"""
from __future__ import annotations

import collections
import ipaddress
import logging
import os
import random
import select
import socket
import struct
import threading
import time

from .transports import Transport

log = logging.getLogger("icomctl.lan")

CONTROL_PORT = 50001
CIV_PORT = 50002
AUDIO_PORT = 50003

T_DATA, T_RETRANSMIT, T_ARE_YOU_THERE, T_I_AM_HERE, T_DISCONNECT, T_ARE_YOU_READY, T_PING = 0, 1, 3, 4, 5, 6, 7

# Audio stream: 24-byte header (16 common + 80 00, send-seq BE, 00 00, data-len BE), then PCM.
# 48 kHz LPCM 16-bit signed little-endian mono; 20 ms = 1920 bytes, sent as 1364 + 556.
AUDIO_HEADER = 0x18
AUDIO_RATE = 48_000
AUDIO_CODEC = 0x04
AUDIO_FRAME_BYTES = 1920

# Username/password obfuscation table, keys 32..126 (protocol constant).
_PASSCODE = {
    32: 0x47, 33: 0x5d, 34: 0x4c, 35: 0x42, 36: 0x66, 37: 0x20, 38: 0x23, 39: 0x46, 40: 0x4e, 41: 0x57,
    42: 0x45, 43: 0x3d, 44: 0x67, 45: 0x76, 46: 0x60, 47: 0x41, 48: 0x62, 49: 0x39, 50: 0x59, 51: 0x2d,
    52: 0x68, 53: 0x7e, 54: 0x7c, 55: 0x65, 56: 0x7d, 57: 0x49, 58: 0x29, 59: 0x72, 60: 0x73, 61: 0x78,
    62: 0x21, 63: 0x6e, 64: 0x5a, 65: 0x5e, 66: 0x4a, 67: 0x3e, 68: 0x71, 69: 0x2c, 70: 0x2a, 71: 0x54,
    72: 0x3c, 73: 0x3a, 74: 0x63, 75: 0x4f, 76: 0x43, 77: 0x75, 78: 0x27, 79: 0x79, 80: 0x5b, 81: 0x35,
    82: 0x70, 83: 0x48, 84: 0x6b, 85: 0x56, 86: 0x6f, 87: 0x34, 88: 0x32, 89: 0x6c, 90: 0x30, 91: 0x61,
    92: 0x6d, 93: 0x7b, 94: 0x2f, 95: 0x4b, 96: 0x64, 97: 0x38, 98: 0x2b, 99: 0x2e, 100: 0x50, 101: 0x40,
    102: 0x3f, 103: 0x55, 104: 0x33, 105: 0x37, 106: 0x25, 107: 0x77, 108: 0x24, 109: 0x26, 110: 0x74,
    111: 0x6a, 112: 0x28, 113: 0x53, 114: 0x4d, 115: 0x69, 116: 0x22, 117: 0x5c, 118: 0x44, 119: 0x31,
    120: 0x36, 121: 0x58, 122: 0x3b, 123: 0x7a, 124: 0x51, 125: 0x5f, 126: 0x52,
}


def passcode(text: str) -> bytes:
    out = bytearray(16)
    for i, ch in enumerate(text.encode("utf-8")[:16]):
        p = ch + i
        if p > 126:
            p = 32 + p % 127
        out[i] = _PASSCODE.get(p, 0)
    return bytes(out)


def header(length: int, ptype: int, seq: int, sent_id: int, rcvd_id: int) -> bytearray:
    return bytearray(struct.pack("<IHH", length, ptype, seq & 0xFFFF) + struct.pack(">II", sent_id, rcvd_id))


def parse_header(p: bytes) -> tuple[int, int, int, int, int]:
    length, ptype, seq = struct.unpack_from("<IHH", p, 0)
    sent, rcvd = struct.unpack_from(">II", p, 8)
    return length, ptype, seq, sent, rcvd


# ----------------------------------------------------------------- discovery
def _local_ipv4s() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # the address of the interface holding the default route
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return [ip for ip in ips if not ip.startswith(("127.", "169.254."))]


def discover(timeout: float = 1.5, extra_hosts: list[str] | None = None) -> list[str]:
    """Find Icom radios with LAN remote enabled: send 'are you there' to every
    host on the local /24 networks (plus broadcast) and collect 'I am here' replies."""
    targets: set[str] = set(extra_hosts or [])
    for ip in _local_ipv4s():
        net = ipaddress.ip_network(f"{ip}/24", strict=False)
        targets.add(str(net.broadcast_address))
        targets.update(str(h) for h in net.hosts() if str(h) != ip)
    targets.add("255.255.255.255")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("", 0))
    my_id = random.getrandbits(32)
    probe = bytes(header(0x10, T_ARE_YOU_THERE, 0, my_id, 0))
    for t in targets:
        try:
            sock.sendto(probe, (t, CONTROL_PORT))
        except OSError:
            pass
    found: dict[str, int] = {}
    end = time.monotonic() + timeout
    while (left := end - time.monotonic()) > 0:
        r, _, _ = select.select([sock], [], [], left)
        if not r:
            break
        try:
            data, (addr, _port) = sock.recvfrom(2048)
        except OSError:
            continue
        if len(data) >= 16 and parse_header(data)[1] == T_I_AM_HERE:
            found[addr] = parse_header(data)[3]
    for addr, radio_id in found.items():  # tidy up the half-open sessions
        try:
            sock.sendto(bytes(header(0x10, T_DISCONNECT, 0, my_id, radio_id)), (addr, CONTROL_PORT))
        except OSError:
            pass
    sock.close()
    return sorted(found, key=lambda a: tuple(int(x) for x in a.split(".")))


# ----------------------------------------------------------------- stream
class LanError(Exception):
    pass


class _Stream:
    """One UDP session (control or CI-V): handshake, tracked sequence numbers,
    idle keepalives, pings and retransmits."""

    def __init__(self, host: str, port: int, name: str) -> None:
        self.name = name
        self.addr = (host, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", 0))
        self.sock.connect(self.addr)
        lip, lport = self.sock.getsockname()
        o = [int(x) for x in lip.split(".")]
        self.my_id = (o[2] << 24) | (o[3] << 16) | (lport & 0xFFFF)
        self.local_port = lport
        self.remote_id = 0
        self.seq = 1
        self.ping_seq = 1
        self.sent: dict[int, bytes] = {}
        self.lock = threading.Lock()
        self.last_tracked = 0.0
        self.last_idle = 0.0
        self.last_ping = 0.0
        self.idle = True

    def hdr(self, length: int, ptype: int, seq: int = 0) -> bytearray:
        return header(length, ptype, seq, self.my_id, self.remote_id)

    def raw_send(self, data: bytes, times: int = 1) -> None:
        for _ in range(times):
            try:
                self.sock.send(data)
            except OSError:
                pass

    def recv(self, timeout: float) -> bytes | None:
        r, _, _ = select.select([self.sock], [], [], timeout)
        if not r:
            return None
        try:
            return self.sock.recv(4096)
        except (ConnectionResetError, OSError):
            return None

    def handshake(self) -> None:
        for _attempt in range(5):
            self.raw_send(bytes(self.hdr(0x10, T_ARE_YOU_THERE)), 2)
            if self._wait(lambda p: len(p) == 16 and parse_header(p)[1] == T_I_AM_HERE, 1.0, set_remote=True):
                break
        else:
            raise LanError(f"{self.name}: radio did not answer at {self.addr[0]}:{self.addr[1]}")
        for _attempt in range(5):
            self.raw_send(bytes(self.hdr(0x10, T_ARE_YOU_READY, 1)), 2)
            if self._wait(lambda p: len(p) == 16 and parse_header(p)[1] == T_ARE_YOU_READY, 1.0):
                return
        raise LanError(f"{self.name}: radio did not complete the handshake")

    def _wait(self, pred, timeout: float, set_remote: bool = False) -> bytes | None:
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            p = self.recv(left)
            if p is None:
                continue
            if pred(p):
                if set_remote:
                    self.remote_id = parse_header(p)[3]
                return p
            self.handle_common(p)
        return None

    def send_tracked(self, pkt: bytearray) -> None:
        with self.lock:
            struct.pack_into("<H", pkt, 6, self.seq)
            data = bytes(pkt)
            self.sent[self.seq] = data
            self.sent.pop((self.seq - 500) & 0xFFFF, None)
            self.seq = (self.seq + 1) & 0xFFFF
            self.last_tracked = time.monotonic()
            self.raw_send(data)

    def handle_common(self, p: bytes) -> bool:
        """Answer pings and retransmit requests. Returns True if consumed."""
        if len(p) < 16:
            return True
        _l, ptype, seq, _s, _r = parse_header(p)
        if ptype == T_PING and len(p) == 21:
            if p[16] == 0x00:  # radio pings us: echo it back as a reply
                reply = self.hdr(0x15, T_PING, seq) + bytes([0x01]) + p[17:21]
                self.raw_send(bytes(reply))
            return True
        if ptype == T_RETRANSMIT:
            if len(p) == 16:
                self._resend(seq)
            else:
                for off in range(16, len(p) - 3, 4):
                    a, b = struct.unpack_from("<HH", p, off)
                    for s in range(a, b + 1):
                        self._resend(s)
            return True
        if ptype in (T_I_AM_HERE, T_ARE_YOU_READY) and len(p) == 16:
            return True
        if ptype == T_DATA and len(p) == 16:  # radio idle
            return True
        return False

    def _resend(self, seq: int) -> None:
        data = self.sent.get(seq)
        if data is None:
            data = bytes(self.hdr(0x10, T_DATA, seq))
        self.raw_send(data, 2)

    def tick(self) -> None:
        now = time.monotonic()
        interval = 0.1 if now - self.last_tracked < 1.0 else 1.0
        if self.idle and now - self.last_idle >= interval:   # the audio stream sends no idles
            self.last_idle = now
            self.send_tracked(self.hdr(0x10, T_DATA))
        if now - self.last_ping >= 3.0:
            self.last_ping = now
            rid = bytes([random.getrandbits(8), 0x04, 0x83, 0x06])
            self.raw_send(bytes(self.hdr(0x15, T_PING, self.ping_seq) + bytes([0x00]) + rid))
            self.ping_seq = (self.ping_seq + 1) & 0xFFFF

    def close(self) -> None:
        if self.remote_id:
            self.raw_send(bytes(self.hdr(0x10, T_DISCONNECT)), 2)
        try:
            self.sock.close()
        except OSError:
            pass


# ----------------------------------------------------------------- transport
class IcomLanTransport(Transport):
    """Direct network connection to the radio's LAN port.

    Radio setup: MENU > SET > Network > Network Control ON, and a Network User
    (name + password) configured; the user's credentials are entered at connect."""

    name = "icom-lan"

    def __init__(self, host: str, username: str, password: str, control_port: int = CONTROL_PORT) -> None:
        super().__init__()
        self.host, self.username, self.password, self.control_port = host, username, password, control_port
        self.radio_name = ""
        self.ctrl: _Stream | None = None
        self.civ: _Stream | None = None
        self._civ_seq = 0
        self._auth_seq = 0
        self._auth_id = b"\x00" * 6
        self._ready = threading.Event()
        self._error: str | None = None
        self._rx_seen: set[int] = set()
        self._rx_order: collections.deque[int] = collections.deque()
        self._rx_last: int | None = None
        self._resync = False
        self.audio: _Stream | None = None
        self._tx_lock = threading.Lock()
        self._tx_pending = bytearray()
        self._tx_audio_seq = 0
        self._aud_seen: set[int] = set()
        self._aud_order: collections.deque[int] = collections.deque()
        self._aud_last: int | None = None
        self.stats = {"packets": 0, "duplicates": 0, "late": 0, "lost": 0, "bad_length": 0,
                      "audio_packets": 0, "audio_lost": 0, "audio_dup": 0, "audio_late": 0}

    # -- public API
    def open(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._run, name="icom-lan", daemon=True)
        self._thread.start()
        if not self._ready.wait(15):
            self._running = False
            raise LanError("Timed out connecting to the radio")
        if self._error:
            raise LanError(self._error)

    def write(self, data: bytes) -> None:
        civ = self.civ
        if not civ or not self._ready.is_set():
            return
        # one packet per CI-V frame, max 80 bytes each
        start = 0
        while start < len(data):
            end = data.find(b"\xFD", start)
            end = len(data) if end < 0 else end + 1
            for i in range(start, end, 80):
                self._send_civ(data[i:min(end, i + 80)])
            start = end

    def close(self) -> None:
        self._running = False
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(2)

    # -- audio (48 kHz, 16-bit signed little-endian mono, 20 ms frames)
    def send_audio(self, samples) -> None:
        """Queue PC audio for transmission (float32 -1..1 at AUDIO_RATE). Sent in
        20 ms frames, each as two packets (1364 + 556 bytes) like RS-BA1 does."""
        a = self.audio
        if a is None or not self._ready.is_set():
            return
        import numpy as np
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        with self._tx_lock:
            self._tx_pending += pcm
            while len(self._tx_pending) >= AUDIO_FRAME_BYTES:
                frame = bytes(self._tx_pending[:AUDIO_FRAME_BYTES])
                del self._tx_pending[:AUDIO_FRAME_BYTES]
                for part in (frame[:1364], frame[1364:]):
                    pkt = a.hdr(AUDIO_HEADER + len(part), T_DATA) + bytes([0x80, 0x00]) \
                        + struct.pack(">H", self._tx_audio_seq) + b"\x00\x00" + struct.pack(">H", len(part)) + part
                    self._tx_audio_seq = (self._tx_audio_seq + 1) & 0xFFFF
                    a.send_tracked(pkt)

    def _rx_audio(self, p: bytes) -> None:
        seq = struct.unpack_from("<H", p, 6)[0]
        if seq in self._aud_seen:
            self.stats["audio_dup"] += 1
            return
        self._aud_seen.add(seq)
        self._aud_order.append(seq)
        if len(self._aud_order) > 256:
            self._aud_seen.discard(self._aud_order.popleft())
        if self._aud_last is not None:
            gap = (seq - self._aud_last) & 0xFFFF
            if gap > 0x8000:
                self.stats["audio_late"] += 1
                return
            if gap > 1:
                self.stats["audio_lost"] += gap - 1
        self._aud_last = seq
        payload = p[AUDIO_HEADER:]
        if len(payload) % 2:
            payload = payload[:-1]
        import numpy as np
        samples = np.frombuffer(payload, dtype="<i2").astype(np.float32) / 32768.0
        self.stats["audio_packets"] += 1
        self.on_audio(samples, AUDIO_RATE)

    # -- packets
    def _send_civ(self, payload: bytes) -> None:
        c = self.civ
        pkt = c.hdr(0x15 + len(payload), T_DATA) + bytes([0xC1, len(payload), 0x00]) \
            + struct.pack(">H", self._civ_seq) + payload
        self._civ_seq = (self._civ_seq + 1) & 0xFFFF
        c.send_tracked(pkt)

    def _send_openclose(self, open_: bool) -> None:
        c = self.civ
        pkt = c.hdr(0x16, T_DATA) + bytes([0xC0, 0x01, 0x00]) + struct.pack(">H", self._civ_seq) \
            + bytes([0x05 if open_ else 0x00])
        self._civ_seq = (self._civ_seq + 1) & 0xFFFF
        c.send_tracked(pkt)

    def _inner(self, pkt: bytearray, payload_len: int, req: int) -> bytearray:
        """Fill the common 'token' block at 16..31 used by login/auth/conninfo."""
        struct.pack_into(">I", pkt, 16, payload_len)
        pkt[20] = 0x01
        pkt[21] = req
        struct.pack_into("<H", pkt, 23, self._auth_seq)
        self._auth_seq = (self._auth_seq + 1) & 0xFFFF
        return pkt

    def _send_login(self) -> None:
        pkt = self.ctrl.hdr(0x80, T_DATA) + bytearray(0x80 - 16)
        self._inner(pkt, 0x70, 0x00)
        pkt[26:28] = os.urandom(2)
        pkt[64:80] = passcode(self.username)
        pkt[80:96] = passcode(self.password)
        pkt[96:104] = b"icom-pc\x00"
        self.ctrl.send_tracked(pkt)

    def _send_auth(self, magic: int) -> None:
        pkt = self.ctrl.hdr(0x40, T_DATA) + bytearray(0x40 - 16)
        self._inner(pkt, 0x30, magic)
        pkt[26:32] = self._auth_id
        self.ctrl.send_tracked(pkt)

    def _send_conninfo(self, cap_id: bytes, civ_local: int, audio_local: int) -> None:
        pkt = self.ctrl.hdr(0x90, T_DATA) + bytearray(0x90 - 16)
        self._inner(pkt, 0x80, 0x03)
        pkt[26:32] = self._auth_id
        pkt[32:48] = cap_id
        from . import models
        name = (self.radio_name or models.current().key).encode()[:15]
        pkt[64:64 + len(name)] = name
        pkt[96:112] = passcode(self.username)
        # rx enable, tx enable, rx codec, tx codec: 0x04 = LPCM 16-bit mono
        pkt[112:116] = bytes([0x01, 0x01, AUDIO_CODEC, AUDIO_CODEC])
        struct.pack_into(">I", pkt, 116, AUDIO_RATE)    # rx sample rate
        struct.pack_into(">I", pkt, 120, AUDIO_RATE)    # tx sample rate
        struct.pack_into(">I", pkt, 124, civ_local)
        struct.pack_into(">I", pkt, 128, audio_local)
        struct.pack_into(">I", pkt, 132, 300)           # radio's tx audio buffer, ms
        pkt[136] = 0x01
        self.ctrl.send_tracked(pkt)

    # -- connection thread
    def _fail(self, msg: str) -> None:
        log.error("LAN connection failed: %s", msg)
        self._error = msg
        self._ready.set()

    def _run(self) -> None:
        try:
            self.ctrl = _Stream(self.host, self.control_port, "control")
            self.ctrl.handshake()
            log.info("control stream handshake ok with %s", self.host)
            self._send_login()
            r = self.ctrl._wait(lambda p: len(p) == 0x60, 3.0)
            if r is None:
                return self._fail("No reply to login")
            if r[48:52] == b"\xff\xff\xff\xfe":
                return self._fail("Login refused: check the Network User name/password set on the radio")
            self._auth_id = bytes(r[26:32])
            self._send_auth(0x02)
            self._send_auth(0x05)

            cap_id = None
            civ_port = CIV_PORT
            got_status = False
            end = time.monotonic() + 6
            civ_local = audio_local = 0
            while time.monotonic() < end and not got_status:
                self.ctrl.tick()
                p = self.ctrl.recv(0.05)
                if p is None or self.ctrl.handle_common(p):
                    continue
                n = len(p)
                if n >= 0xA8 and cap_id is None:     # capabilities: radio id + name
                    cap_id = bytes(p[66:82])
                    self.radio_name = p[82:114].split(b"\x00")[0].decode(errors="replace")
                    log.info("login ok; radio name %r", self.radio_name)
                    # open local ports for the CI-V and audio streams, then request both
                    self.civ = _Stream(self.host, civ_port, "civ")
                    self.audio = _Stream(self.host, AUDIO_PORT, "audio")
                    self.audio.idle = False
                    civ_local, audio_local = self.civ.local_port, self.audio.local_port
                    self._send_conninfo(cap_id, civ_local, audio_local)
                elif n == 0x90 and cap_id is not None:
                    if p[96] == 0:
                        pass  # radio busy / not granted; status packet will tell
                    self._auth_id = bytes(p[26:32])
                elif n == 0x50:
                    if p[48:51] == b"\xff\xff\xff":
                        return self._fail("Radio refused the connection (auth failed or radio in use)")
                    port = struct.unpack_from(">H", p, 0x42)[0]
                    if 1024 <= port <= 65535 and port != civ_port and self.civ is not None:
                        self.civ.close()
                        self.civ = _Stream(self.host, port, "civ")
                    aport = struct.unpack_from(">H", p, 0x46)[0]
                    if 1024 <= aport <= 65535 and aport != AUDIO_PORT and self.audio is not None:
                        self.audio.close()
                        self.audio = _Stream(self.host, aport, "audio")
                        self.audio.idle = False
                    got_status = True
            if cap_id is None:
                return self._fail("Logged in, but the radio sent no capabilities packet")
            if self.civ is None:
                self.civ = _Stream(self.host, civ_port, "civ")

            self.civ.handshake()
            self._send_openclose(True)
            log.info("CI-V stream open on radio port %d", self.civ.addr[1])
            if self.audio is not None:
                try:   # audio is optional: CI-V control still works without it
                    self.audio.handshake()
                    log.info("audio stream open on radio port %d (%d Hz, codec %02X)",
                             self.audio.addr[1], AUDIO_RATE, AUDIO_CODEC)
                except LanError as e:
                    log.warning("no audio stream: %s", e)
                    self.audio.close()
                    self.audio = None
            self._ready.set()
            self._loop()
        except LanError as e:
            self._fail(str(e))
        except Exception as e:  # pragma: no cover - surface anything unexpected
            self._fail(f"LAN error: {e!r}")
            if self._ready.is_set():
                self.on_error(f"LAN error: {e!r}")
        finally:
            self._shutdown()

    def _loop(self) -> None:
        last_auth = time.monotonic()
        last_rx = time.monotonic()
        streams = [s for s in (self.ctrl, self.civ, self.audio) if s is not None]
        socks = {s.sock: s for s in streams}
        while self._running:
            for st in streams:
                st.tick()
            if time.monotonic() - last_auth > 60:
                last_auth = time.monotonic()
                self._send_auth(0x05)
            r, _, _ = select.select(list(socks), [], [], 0.05)
            for s in r:
                st = socks[s]
                try:
                    p = s.recv(4096)
                except OSError:
                    continue
                last_rx = time.monotonic()
                if st.handle_common(p):
                    continue
                if st is self.civ and len(p) >= 22 and p[16] == 0xC1:
                    self._rx_civ(p)
                elif st is self.audio and len(p) > AUDIO_HEADER and parse_header(p)[1] == T_DATA:
                    self._rx_audio(p)
                elif st is self.ctrl and len(p) == 0x50 and p[48:51] == b"\x00\x00\x00" and p[64] == 0x01:
                    self._running = False
                    self.on_error("Radio closed the network session")
                    return
            if time.monotonic() - last_rx > 10:
                self._running = False
                self.on_error("Lost contact with the radio (no packets for 10 s)")
                return

    def _rx_civ(self, p: bytes) -> None:
        """Deliver one CI-V data packet, dropping duplicates and stale packets.
        The radio may send a packet more than once (retransmits); a repeated
        fragment would corrupt the CI-V byte stream, e.g. doubling scope data."""
        seq = struct.unpack_from("<H", p, 6)[0]
        if seq in self._rx_seen:
            self.stats["duplicates"] += 1
            return
        self._rx_seen.add(seq)
        self._rx_order.append(seq)
        if len(self._rx_order) > 512:
            self._rx_seen.discard(self._rx_order.popleft())
        if self._rx_last is not None:
            gap = (seq - self._rx_last) & 0xFFFF
            if gap > 0x8000:          # older than the last one: late arrival
                self.stats["late"] += 1
                return
            if gap > 1:
                self.stats["lost"] += gap - 1
                self._resync = True   # a frame fragment is missing: skip to the next frame start
        self._rx_last = seq
        self.stats["packets"] += 1
        # data length is 16-bit little-endian: scope sweeps run past 255 bytes
        length = struct.unpack_from("<H", p, 17)[0]
        if len(p) - 0x15 != length:
            self.stats["bad_length"] += 1
            length = min(length, len(p) - 21)
        payload = bytes(p[21:21 + length])
        if self._resync:
            i = payload.find(b"\xFE\xFE")
            if i < 0:
                return
            payload = payload[i:]
            self._resync = False
        self.on_data(payload)

    def _shutdown(self) -> None:
        try:
            if self.audio:
                self.audio.close()
            if self.civ:
                if self.civ.remote_id:
                    self._send_openclose(False)
                self.civ.close()
            if self.ctrl:
                if self.ctrl.remote_id and self._auth_id != b"\x00" * 6:
                    self._send_auth(0x01)
                    time.sleep(0.2)
                self.ctrl.close()
        except Exception:
            pass
        self._ready.set()
