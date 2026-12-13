# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""A fake IC-7760 that speaks CI-V, so the UI can be developed without the radio."""
from __future__ import annotations

import math
import random
import threading
import time

from . import civ
from .transports import Transport


class SimulatorTransport(Transport):
    name = "simulator"

    def __init__(self, radio_addr: int = civ.DEFAULT_RADIO_ADDR) -> None:
        super().__init__()
        self.addr = radio_addr
        self.parser = civ.FrameParser()
        self.freq = [14_074_000, 7_074_000]
        self.mode = [0x01, 0x00]
        self.filt = [1, 1]
        self.selected = 0
        self.levels = {civ.LVL_AF: 100, civ.LVL_RF: 255, civ.LVL_SQL: 0, civ.LVL_RFPOWER: 255,
                       civ.LVL_MICGAIN: 128, civ.LVL_NR: 0}
        self.tx = False
        self.split = False
        self.scope_on = True
        self.scope_out = False
        self.span = [50_000, 50_000]  # ± half-span
        self.data = [0, 0]
        self._audio_pos = 0
        self.data_off_mod = 0x00          # MIC
        self.data_mod = 0x03              # ACC
        self.atu = 0
        self.atu_tune_until = 0.0
        self.funcs: dict[int, int] = {}
        self.levels.update({0x0E: 128, 0x15: 100, 0x0C: 120, 0x09: 128, 0x16: 100})
        self.tx_audio_samples = 0
        self.cw_sent: list[str] = []
        # the radio's memory channels (1A 00): channel -> record; a few for the demo
        from . import radio_memory as rm
        self.mem_channels: dict[int, bytes] = {}
        for ch, hz, mode, data, name in ((1, 3_573_000, "USB", 1, "80m FT8"), (2, 7_074_000, "USB", 1, "40m FT8"),
                                         (3, 14_200_000, "USB", 0, "20m SSB"), (4, 14_030_000, "CW", 0, "20m CW"),
                                         (10, 29_600_000, "FM", 0, "10m FM")):
            self.mem_channels[ch] = rm.encode(rm.RadioMemory(ch, empty=False, freq=hz, mode=mode, data=data,
                                                             name=name))
        self._demo = None              # demo signals for the built-in decoders (see _make_audio)
        self.sub_rx = False      # start with the SUB receiver off, like a radio in single watch
        self.scope_dual = False  # like the IC-7760: SUB sweeps only stream in dual-scope mode
        self.scope_cfg = [{civ.SCOPE_MODE: b"\x00", civ.SCOPE_HOLD: b"\x00", civ.SCOPE_SPEED: b"\x01",
                           civ.SCOPE_REF: civ.scope_ref_bytes(0.0), civ.SCOPE_EDGE: b"\x01"} for _ in range(2)]
        self.rit = {0x00: b"\x00\x00\x00", 0x01: b"\x00", 0x02: b"\x00"}
        L = civ.int_to_bcd_be
        self.rxf = [{
            (civ.CMD_LEVEL, civ.LVL_AF): L(100), (civ.CMD_LEVEL, civ.LVL_RF): L(255),
            (civ.CMD_LEVEL, civ.LVL_SQL): L(0), (civ.CMD_LEVEL, civ.LVL_NR): L(128),
            (civ.CMD_LEVEL, civ.LVL_NB): L(128), (civ.CMD_LEVEL, civ.LVL_PBT_IN): L(128),
            (civ.CMD_LEVEL, civ.LVL_PBT_OUT): L(128), (civ.CMD_LEVEL, civ.LVL_NOTCH_POS): L(128),
            (civ.CMD_FUNC, civ.FN_PREAMP): b"\x01", (civ.CMD_FUNC, civ.FN_AGC): b"\x02",
            (civ.CMD_FUNC, civ.FN_NB): b"\x00", (civ.CMD_FUNC, civ.FN_NR): b"\x00",
            (civ.CMD_FUNC, civ.FN_ANF): b"\x00", (civ.CMD_FUNC, civ.FN_MNF): b"\x00",
            (civ.CMD_ATT, None): b"\x00", (civ.CMD_EXT, civ.EXT_FILTER_WIDTH): L(34, 1),
        } for _ in range(2)]
        self._lock = threading.Lock()
        # fixed "stations" on the bands: (freq offset from band, width Hz, strength)
        self._stations = [(random.uniform(-45_000, 45_000), random.choice([300, 2400, 2700]),
                           random.uniform(0.2, 0.9)) for _ in range(25)]

    # --- Transport API ---
    def open(self) -> None:
        self._start_reader(self._scope_loop)

    def write(self, data: bytes) -> None:
        for f in self.parser.feed(data):
            if f.cmd == civ.CMD_READ_ID and f.dst in (self.addr, 0x00):
                self._reply(civ.CMD_READ_ID, 0x00, self.addr)
            elif f.dst == self.addr:
                self._handle(f)

    # --- radio behaviour ---
    def _reply(self, cmd: int, *payload) -> None:
        self.on_data(civ.encode(civ.DEFAULT_CONTROLLER_ADDR, cmd, *payload, ctrl=self.addr))

    def _ok(self) -> None:
        self._reply(civ.OK)

    def _handle(self, f: civ.Frame) -> None:
        b = f.body
        s = self.selected
        with self._lock:
            if f.cmd == civ.CMD_READ_FREQ:
                self._reply(f.cmd, civ.freq_to_bcd(self.freq[s]))
            elif f.cmd == civ.CMD_READ_MODE:
                self._reply(f.cmd, self.mode[s], self.filt[s])
            elif f.cmd == civ.CMD_SET_FREQ:
                self.freq[s] = civ.bcd_to_freq(b[:5]); self._ok()
            elif f.cmd == civ.CMD_SET_MODE:
                self.mode[s] = b[0]
                if len(b) > 1:
                    self.filt[s] = b[1]
                self._ok()
            elif f.cmd == civ.CMD_VFO and b:
                if b[0] == 0xD2:
                    self._reply(f.cmd, 0xD2, self.selected)
                elif b[0] == 0xC2:
                    self._reply(f.cmd, 0xC2, int(self.sub_rx))
                else:
                    if b[0] in (0xD0, 0xD1):
                        self.selected = b[0] - 0xD0
                    elif b[0] in (0xC0, 0xC1):
                        self.sub_rx = b[0] == 0xC1
                    self._ok()
            elif f.cmd == civ.CMD_SEL_FREQ and b:
                rx = b[0]
                if len(b) >= 6:
                    self.freq[rx] = civ.bcd_to_freq(b[1:6]); self._ok()
                else:
                    self._reply(f.cmd, rx, civ.freq_to_bcd(self.freq[rx]))
            elif f.cmd == civ.CMD_SEL_MODE and b:
                rx = b[0]
                if len(b) >= 4:
                    self.mode[rx], self.data[rx], self.filt[rx] = b[1], b[2], b[3]; self._ok()
                else:
                    self._reply(f.cmd, rx, self.mode[rx], self.data[rx], self.filt[rx])
            elif f.cmd == civ.CMD_LEVEL and b:
                if len(b) >= 3:
                    self.levels[b[0]] = civ.bcd_be_to_int(b[1:3]); self._ok()
                else:
                    self._reply(f.cmd, b[0], civ.int_to_bcd_be(self.levels.get(b[0], 0)))
            elif f.cmd == civ.CMD_METER and b:
                self._reply(f.cmd, b[0], civ.int_to_bcd_be(self._meter(b[0])))
            elif f.cmd == civ.CMD_SEND_CW and b:
                if b[0] == 0xFF:
                    self.cw_sent.append("<stop>")
                else:
                    self.cw_sent.append(bytes(b).decode("ascii", "replace"))
                self._ok()
            elif f.cmd == civ.CMD_TX and b and b[0] == 0x00:
                if len(b) >= 2:
                    self.tx = bool(b[1]); self._ok()
                else:
                    self._reply(f.cmd, 0x00, int(self.tx))
            elif f.cmd == civ.CMD_TX and b and b[0] == 0x01:            # ATU
                if len(b) >= 2:
                    self.atu = b[1]
                    if b[1] == 2:
                        self.atu_tune_until = time.time() + 2.0      # "tuning" for 2 s
                    self._ok()
                else:
                    if self.atu == 2 and time.time() > self.atu_tune_until:
                        self.atu = 1                                  # tune finished, ATU on
                    self._reply(f.cmd, 0x01, self.atu)
            elif f.cmd == civ.CMD_FUNC and b:                           # global on/off functions
                if len(b) >= 2:
                    self.funcs[b[0]] = b[1]; self._ok()
                else:
                    self._reply(f.cmd, b[0], self.funcs.get(b[0], 0))
            elif f.cmd == civ.CMD_SPLIT:
                if b:
                    self.split = bool(b[0]); self._ok()
                else:
                    self._reply(f.cmd, int(self.split))
            elif f.cmd == civ.CMD_SCOPE and b:
                if b[0] == civ.SCOPE_ONOFF and len(b) > 1:
                    self.scope_on = bool(b[1]); self._ok()
                elif b[0] == civ.SCOPE_OUTPUT and len(b) > 1:
                    self.scope_out = bool(b[1]); self._ok()
                elif b[0] == civ.SCOPE_SINGLE_DUAL and len(b) > 1:
                    self.scope_dual = bool(b[1]); self._ok()
                elif b[0] == civ.SCOPE_SPAN and len(b) >= 7:
                    self.span[b[1]] = civ.bcd_to_freq(b[2:7]); self._ok()
                elif b[0] == civ.SCOPE_SPAN and len(b) == 2:
                    self._reply(f.cmd, b[0], b[1], civ.freq_to_bcd(self.span[b[1]]))
                elif b[0] in self.scope_cfg[0] and len(b) >= 2:
                    rx = b[1]
                    if len(b) > 2:
                        self.scope_cfg[rx][b[0]] = bytes(b[2:]); self._ok()
                    else:
                        self._reply(f.cmd, b[0], rx, self.scope_cfg[rx][b[0]])
                else:
                    self._ok()
            elif f.cmd == civ.CMD_RX and len(b) >= 2:
                self._handle_rx(b)
            elif f.cmd == civ.CMD_EXT and b[:1] == b"\x00" and len(b) >= 3:   # memory contents
                from . import radio_memory as rm
                ch = civ.bcd_be_to_int(b[1:3])
                if ch not in rm.ALL_CHANNELS:
                    return self._reply(civ.NG)
                if len(b) == 3:                                   # read
                    rec = self.mem_channels.get(ch)
                    self._reply(f.cmd, 0x00, rec if rec else bytes(b[1:3]) + b"\xff")
                elif len(b) == 4 and b[3] == 0xFF:                # clear
                    self.mem_channels.pop(ch, None); self._ok()
                elif len(b) == 1 + rm.RECORD_LEN:                 # write
                    if not rm.LOW_HZ <= civ.bcd_to_freq(b[4:9]) <= rm.HIGH_HZ:
                        return self._reply(civ.NG)
                    self.mem_channels[ch] = bytes(b[1:]); self._ok()
                else:
                    self._reply(civ.NG)
            elif f.cmd == civ.CMD_EXT and b[:3] == b"\x05\x01\x29":     # DATA OFF MOD
                if len(b) > 3:
                    self.data_off_mod = b[3]; self._ok()
                else:
                    self._reply(f.cmd, 0x05, 0x01, 0x29, self.data_off_mod)
            elif f.cmd == civ.CMD_EXT and b[:3] == b"\x05\x01\x30":     # DATA MOD
                if len(b) > 3:
                    self.data_mod = b[3]; self._ok()
                else:
                    self._reply(f.cmd, 0x05, 0x01, 0x30, self.data_mod)
            elif f.cmd == civ.CMD_RIT and b:
                if len(b) > 1:
                    self.rit[b[0]] = bytes(b[1:]); self._ok()
                else:
                    self._reply(f.cmd, b[0], self.rit[b[0]])
            else:
                self._reply(civ.NG)

    def _handle_rx(self, b: bytes) -> None:
        """29 <rx> <cmd> [sub] [data]: per-receiver functions."""
        rx, cmd = b[0], b[1]
        if cmd == civ.CMD_METER and len(b) >= 3:          # per-receiver S-meter
            v = self._meter(b[2])
            if rx == 1:
                v = max(0, v - 35) if self.sub_rx else 0
            return self._reply(civ.CMD_RX, rx, cmd, b[2], civ.int_to_bcd_be(v))
        if cmd == civ.CMD_ATT:
            key, head, data = (cmd, None), (rx, cmd), b[2:]
        else:
            if len(b) < 3:
                return self._reply(civ.NG)
            key, head, data = (cmd, b[2]), (rx, cmd, b[2]), b[3:]
        store = self.rxf[rx]
        if data:
            store[key] = bytes(data)
            if key == (civ.CMD_LEVEL, civ.LVL_AF) and rx == 0:
                self.levels[civ.LVL_AF] = civ.bcd_be_to_int(data)
            self._ok()
        elif key in store:
            self._reply(civ.CMD_RX, *head, store[key])
        else:
            self._reply(civ.NG)

    def _meter(self, which: int) -> int:
        t = time.time()
        if which == civ.MTR_S:
            return 0 if self.tx else int(60 + 50 * abs(math.sin(t * 0.7)) + random.uniform(0, 15))
        if not self.tx:
            return {civ.MTR_VD: 190, civ.MTR_ID: 10}.get(which, 0)
        return {
            civ.MTR_PO: int(self.levels[civ.LVL_RFPOWER] * (0.6 + 0.4 * abs(math.sin(t * 3)))),
            civ.MTR_SWR: 30, civ.MTR_ALC: int(60 + 40 * abs(math.sin(t * 5))),
            civ.MTR_COMP: int(40 * abs(math.sin(t * 4))), civ.MTR_VD: 180, civ.MTR_ID: 140,
        }.get(which, 0)

    def _scope_loop(self) -> None:
        try:
            self._scope_loop_inner()
        except RuntimeError:   # receiver went away (app closing) - just stop
            self._running = False

    def _scope_loop_inner(self) -> None:
        npts, chunks = 689, 14  # roughly IC-7610/7760 sized: 1 header packet + 14 data packets
        while self._running:
            time.sleep(1 / 20)
            # receive audio by elapsed time, so it runs at a true 48 kHz like the radio
            now = time.monotonic()
            last = getattr(self, "_audio_clock", None)
            self._audio_clock = now
            if last is not None:
                n = min(48_000, int(round((now - last) * 48_000)))
                if n > 0:
                    self._make_audio(n, 48_000)
            if not (self.scope_on and self.scope_out):
                continue
            for rx in ((0, 1) if self.scope_dual else (0,)):
                with self._lock:
                    center, span = self.freq[rx], self.span[rx]
                    fixed = self.scope_cfg[rx][civ.SCOPE_MODE][0] == 1
                if fixed:
                    # fixed mode: the header carries the low/high edges instead of centre/span
                    lo = (center // 250_000) * 250_000
                    f1, f2 = lo, lo + 350_000
                    amps = self._make_trace(lo + 175_000, 175_000, npts)
                else:
                    f1, f2 = center, span
                    amps = self._make_trace(center, span, npts)
                total = chunks + 1
                self._reply(civ.CMD_SCOPE, civ.SCOPE_WAVE, rx, civ.int_to_bcd_be(1, 1),
                            civ.int_to_bcd_be(total, 1), 0x01 if fixed else 0x00, civ.freq_to_bcd(f1),
                            civ.freq_to_bcd(f2), 0x00)
                size = math.ceil(npts / chunks)
                for i in range(chunks):
                    part = bytes(amps[i * size:(i + 1) * size])
                    self._reply(civ.CMD_SCOPE, civ.SCOPE_WAVE, rx, civ.int_to_bcd_be(i + 2, 1),
                                civ.int_to_bcd_be(total, 1), part)

    def send_audio(self, samples) -> None:
        """PC microphone audio 'transmitted' to the fake radio (counted for tests)."""
        self.tx_audio_samples += len(samples)

    def _make_audio(self, n: int, rate: int = 48_000) -> None:
        """Band noise plus demo signals that suit the selected receiver's mode, so the
        built-in decoders have something real to copy:
          CW / CW-R      : Morse at 22 wpm, 650 Hz
          RTTY, LSB(-D)  : 45.45 baud RTTY, mark 2125 Hz
          USB-D          : a few FT8 stations, on the real clock's 15 s slots
          otherwise      : a steady 1.8 kHz carrier"""
        import numpy as np
        mode = civ.MODES.get(self.mode[self.selected], "USB")
        data = self.data[self.selected]
        kind = "cw" if mode in ("CW", "CW-R") else (
            "rtty" if mode in ("RTTY", "RTTY-R") or (mode == "LSB" and data) else (
                "ft8" if mode == "USB" and data else "none"))
        audio = 0.03 * np.random.randn(n)
        if kind != "none":
            audio += self._demo_audio(kind, n, rate)
        else:
            t = (self._audio_pos + np.arange(n)) / rate
            audio += 0.06 * np.sin(2 * np.pi * 1800 * t)
        self._audio_pos += n
        self.on_audio(audio.astype(np.float32), rate)

    def _demo_audio(self, kind: str, n: int, rate: int):
        import numpy as np
        d = self._demo
        if d is None or d["kind"] != kind:
            d = self._demo = {"kind": kind, "wave": None, "pos": 0, "slot": None}
        if kind == "ft8":
            from .digital import ftx
            now = time.time()
            slot = math.floor(now / 15) * 15
            if d["slot"] != slot:
                d["slot"] = slot
                msgs = (("CQ G4ABC IO91", 820, 0.0), ("K1ABC W9XYZ -12", 1310, 0.25),
                        ("CQ DX JA1XYZ PM95", 1720, -0.15)) if int(slot / 15) % 2 == 0 else (
                       ("G4ABC DL1ABC JO62", 820, 0.1), ("W9XYZ K1ABC R-08", 1310, 0.0),
                       ("VK2ABC ZL1XYZ RR73", 2150, 0.3))
                total = np.zeros(int(15 * rate))
                for text, f0, dt in msgs:
                    w = ftx.synth(ftx.encode(text, ftx.FT8), ftx.FT8, f0, fs=rate, amplitude=0.05)
                    s = int((0.5 + dt) * rate)
                    total[s:s + len(w)] += w[:len(total) - s]
                d["wave"] = total
            start = int((now - n / rate - slot) * rate)      # this block ends 'now'
            if start < 0:
                return np.zeros(n)
            out = d["wave"][start:start + n]
            return np.pad(out, (0, n - len(out)))
        if d["wave"] is None or d["pos"] + n > len(d["wave"]):
            if kind == "cw":
                from .digital import cw
                text = "CQ CQ CQ DE G4ABC G4ABC K  G4ABC DE W9XYZ UR RST 579 579 NAME BOB BOB QTH OHIO BK  "
                env = cw.keying_envelope(text, 22, rate=rate)
                r = int(0.005 * rate)
                env = np.convolve(env, np.ones(r) / r, mode="same")
                w = 0.25 * env * np.sin(2 * np.pi * 650 * np.arange(len(env)) / rate)
            else:
                from .digital import rtty
                w = rtty.modulate("CQ CQ CQ DE G4ABC G4ABC G4ABC PSE K\nG4ABC DE W9XYZ UR 599 599 OHIO BK\n",
                                  mark=2125, amplitude=0.2, lead_in=0.5, tail=0.5)
            d["wave"] = np.concatenate([d["wave"][d["pos"]:] if d["wave"] is not None else np.zeros(0), w])
            d["pos"] = 0
        out = d["wave"][d["pos"]:d["pos"] + n]
        d["pos"] += n
        return out

    def _make_trace(self, center: int, span: int, n: int) -> list[int]:
        lo = center - span
        step = 2 * span / n
        band_anchor = (center // 100_000) * 100_000 + 50_000
        out = []
        t = time.time()
        for i in range(n):
            f = lo + i * step
            v = 12 + random.random() * 10
            for off, width, strength in self._stations:
                d = abs(f - (band_anchor + off))
                if d < width:
                    fade = 0.7 + 0.3 * math.sin(t * 2 + off)
                    v += strength * fade * 150 * (1 - d / width)
            out.append(max(0, min(civ.SCOPE_MAX_AMPLITUDE, int(v))))
        return out
