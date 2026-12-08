# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Tests for the Icom LAN client against a minimal fake radio on localhost."""
import socket
import struct
import threading
import time

from ic9700ctl import icomlan
from ic9700ctl.icomlan import IcomLanTransport, header, parse_header, passcode


def test_passcode_known_values():
    # 'a' (97) at index 0 -> table[97] = 0x38 ; index shifts the lookup
    assert passcode("a")[:1] == bytes([0x38])
    assert passcode("aa")[:2] == bytes([0x38, 0x2B])
    assert len(passcode("x" * 40)) == 16


def test_header_roundtrip():
    h = header(0x10, icomlan.T_ARE_YOU_THERE, 7, 0x01020304, 0xA0B0C0D0)
    assert len(h) == 16 and h[0] == 0x10 and h[4] == 0x03
    assert parse_header(bytes(h)) == (0x10, 3, 7, 0x01020304, 0xA0B0C0D0)


class FakeRadio:
    """Just enough of the radio side to exercise login + CI-V echo."""

    def __init__(self, good_password="secret"):
        self.ctrl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.ctrl.bind(("127.0.0.1", 0))
        self.civ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.civ.bind(("127.0.0.1", 0))
        self.aud = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.aud.bind(("127.0.0.1", 0))
        self.ctrl_port = self.ctrl.getsockname()[1]
        self.civ_port = self.civ.getsockname()[1]
        self.aud_port = self.aud.getsockname()[1]
        self.good = passcode(good_password)
        self.civ_rx = []
        self.audio_rx = []          # audio packets the client transmitted to us
        self.run = True
        for fn in (self._ctrl_loop, self._civ_loop, self._audio_loop):
            threading.Thread(target=fn, daemon=True).start()

    # 20 ms of a known ramp, sent the way the radio does: 1364 + 556 bytes
    TEST_PCM = struct.pack("<960h", *[(i * 37) % 30000 - 15000 for i in range(960)])

    def _audio_loop(self):
        s, rid = self.aud, 0x55556666
        s.settimeout(0.2)
        while self.run:
            try:
                p, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            _l, t, _seq, sent, _r = parse_header(p)
            if t == icomlan.T_ARE_YOU_READY:
                self._hs(s, p, addr, rid)
                for i, part in enumerate((self.TEST_PCM[:1364], self.TEST_PCM[1364:])):
                    pkt = header(0x18 + len(part), 0, i + 1, rid, sent) + bytes([0x80, 0x00]) \
                        + struct.pack(">H", i) + b"\x00\x00" + struct.pack(">H", len(part)) + part
                    s.sendto(bytes(pkt), addr)
                continue
            if self._hs(s, p, addr, rid):
                continue
            if len(p) > 0x18 and t == 0:
                self.audio_rx.append(bytes(p))

    def _hs(self, sock, p, addr, rid):
        _l, t, seq, sent, _r = parse_header(p)
        if t == icomlan.T_ARE_YOU_THERE:
            sock.sendto(bytes(header(0x10, icomlan.T_I_AM_HERE, 0, rid, sent)), addr); return True
        if t == icomlan.T_ARE_YOU_READY:
            sock.sendto(bytes(header(0x10, icomlan.T_ARE_YOU_READY, 1, rid, sent)), addr); return True
        return len(p) in (16, 21)

    def _ctrl_loop(self):
        s, rid = self.ctrl, 0x11112222
        s.settimeout(0.2)
        while self.run:
            try:
                p, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            if self._hs(s, p, addr, rid):
                continue
            sent = parse_header(p)[3]
            if len(p) == 0x80:
                r = header(0x60, 0, 1, rid, sent) + bytearray(0x60 - 16)
                r[26:32] = b"AUTHID"
                if p[80:96] != self.good:
                    r[48:52] = b"\xff\xff\xff\xfe"
                s.sendto(bytes(r), addr)
                if p[80:96] == self.good:
                    cap = header(0xA8, 0, 2, rid, sent) + bytearray(0xA8 - 16)
                    cap[66:82] = b"C" * 16; cap[82:89] = b"IC-7760"
                    s.sendto(bytes(cap), addr)
            elif len(p) == 0x90:
                self.conninfo = bytes(p)
                st = header(0x50, 0, 3, rid, sent) + bytearray(0x50 - 16)
                struct.pack_into(">H", st, 0x42, self.civ_port)
                struct.pack_into(">H", st, 0x46, self.aud_port)
                s.sendto(bytes(st), addr)

    def _civ_loop(self):
        s, rid = self.civ, 0x33334444
        s.settimeout(0.2)
        while self.run:
            try:
                p, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            if self._hs(s, p, addr, rid):
                continue
            if len(p) >= 22 and p[16] == 0xC1:
                payload = p[21:21 + p[17]]
                self.civ_rx.append(payload)
                sent = parse_header(p)[3]
                echo = header(0x15 + len(payload), 0, 9, rid, sent) + bytes([0xC1, len(payload), 0, 0, 1]) + payload
                s.sendto(bytes(echo), addr)

    def stop(self):
        self.run = False


def test_login_and_civ_roundtrip():
    radio = FakeRadio()
    t = IcomLanTransport("127.0.0.1", "user", "secret", control_port=radio.ctrl_port)
    got = []
    t.on_data = got.append
    t.open()
    assert t.radio_name == "IC-7760"
    t.write(b"\xFE\xFE\xB2\xE0\x03\xFD")
    end = time.time() + 2
    while not got and time.time() < end:
        time.sleep(0.02)
    t.close(); radio.stop()
    assert radio.civ_rx == [b"\xFE\xFE\xB2\xE0\x03\xFD"]
    assert got == [b"\xFE\xFE\xB2\xE0\x03\xFD"]


def test_audio_stream_receive_and_transmit():
    import numpy as np
    radio = FakeRadio()
    t = IcomLanTransport("127.0.0.1", "user", "secret", control_port=radio.ctrl_port)
    heard = []
    t.on_audio = lambda s, rate: heard.append((s, rate))
    t.open()
    end = time.time() + 2
    while len(heard) < 2 and time.time() < end:
        time.sleep(0.02)
    # requested 48 kHz LPCM16 mono, and the radio's two packets decode to the original samples
    assert radio.conninfo[112:116] == bytes([1, 1, 0x04, 0x04])
    assert struct.unpack_from(">II", radio.conninfo, 116) == (48000, 48000)
    samples = np.concatenate([s for s, _r in heard])
    expect = np.frombuffer(FakeRadio.TEST_PCM, "<i2").astype(np.float32) / 32768
    assert heard[0][1] == 48000 and np.allclose(samples, expect)
    # 20 ms of PC audio goes out as a 1364-byte and a 556-byte packet with the 24-byte header
    t.send_audio(np.full(960, 0.5, dtype=np.float32))
    end = time.time() + 2
    while len(radio.audio_rx) < 2 and time.time() < end:
        time.sleep(0.02)
    t.close(); radio.stop()
    sizes = [len(p) for p in radio.audio_rx[:2]]
    assert sizes == [24 + 1364, 24 + 556]
    first = radio.audio_rx[0]
    assert first[16:18] == b"\x80\x00" and struct.unpack_from(">H", first, 0x16)[0] == 1364
    assert struct.unpack_from("<h", first, 24)[0] == int(0.5 * 32767)


def test_bad_password_is_reported():
    radio = FakeRadio()
    t = IcomLanTransport("127.0.0.1", "user", "wrong", control_port=radio.ctrl_port)
    try:
        t.open()
        raise AssertionError("expected login failure")
    except icomlan.LanError as e:
        assert "Login refused" in str(e)
    finally:
        radio.stop()
