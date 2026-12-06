# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""RTTY (Baudot / ITA2, US-TTY figures): AFSK decoder and encoder.

Standard amateur RTTY is 45.45 baud, 170 Hz shift, 1.5 stop bits, with the mark tone
at 2125 Hz and space at 2295 Hz when received in LSB (the radio's RTTY mode gives the
same audio). In USB the tones are mirrored, so the app swaps them automatically.

Decoder: separate mark and space filters (complex mixers + one-bit matched filters),
automatic threshold correction (each tone normalised to its own recent peak, so
selective fading of one tone doesn't break copy), 16x oversampled start-bit hunting,
centre-of-bit sampling, stop-bit check, LTRS/FIGS shifts with unshift-on-space.
"""
from __future__ import annotations

import math

import numpy as np

from .cw import _Decimator

LTRS = ["", "E", "\n", "A", " ", "S", "I", "U", "\r", "D", "R", "J", "N", "F", "C", "K",
        "T", "Z", "L", "W", "H", "Y", "P", "Q", "O", "B", "G", None, "M", "X", "V", None]
FIGS = ["", "3", "\n", "-", " ", "\a", "8", "7", "\r", "$", "4", "'", ",", "!", ":", "(",
        "5", '"', ")", "2", "#", "6", "0", "1", "9", "?", "&", None, ".", "/", ";", None]
CODE_FIGS, CODE_LTRS = 27, 31
_ENC_L = {c: i for i, c in enumerate(LTRS) if c}
_ENC_F = {c: i for i, c in enumerate(FIGS) if c and c not in (" ", "\n", "\r")}

RATE = 8_000
BAUDS = (45.45, 50.0, 75.0)
SHIFTS = (170, 200, 425, 850)


class RttyDecoder:
    def __init__(self) -> None:
        self.decim = _Decimator()
        self.mark = 2125.0
        self.shift = 170.0
        self.baud = 45.45
        self.reverse = False          # user's reverse (on top of the automatic USB swap)
        self.usb = False              # radio is in USB/USB-D: tones mirrored
        self.usos = True              # unshift on space
        self.squelch = 0.3
        self._ph_m = self._ph_s = 0.0
        self._state_m = np.zeros(0, dtype=complex)
        self._state_s = np.zeros(0, dtype=complex)
        self._acc = np.zeros(0)
        self._pk_m = self._pk_s = 1e-6
        self._floor = 1e-6
        self.figs = False
        self._st = "idle"
        self._cnt = 0
        self._bits = 0
        self._nbit = 0
        self._prev = 1.0
        self.level = 0.0
        self.snr_db = 0.0
        self._hist = np.zeros(0)

    # tones actually present in the audio
    def tones(self) -> tuple[float, float]:
        m, s = self.mark, self.mark + self.shift
        if self.usb != self.reverse:
            m, s = s, m
        return m, s

    def process(self, samples48k: np.ndarray) -> str:
        x = self.decim(np.asarray(samples48k))
        if not len(x):
            return ""
        self._hist = np.concatenate([self._hist, x])[-2 * RATE:]
        fm, fs = self.tones()
        L = max(8, int(RATE / self.baud))
        em, self._ph_m, self._state_m = self._filt(x, fm, self._ph_m, self._state_m, L)
        es, self._ph_s, self._state_s = self._filt(x, fs, self._ph_s, self._state_s, L)
        n = min(len(em), len(es))
        em, es = em[:n], es[:n]
        # about 16 samples per bit (bit timing itself is fractional, see _uart)
        k = max(1, int(RATE / (self.baud * 16)))
        both = np.concatenate([self._acc, np.stack([em, es], 1).reshape(-1)]).reshape(-1, 2)
        usable = len(both) - len(both) % k
        dec = both[:usable].reshape(-1, k, 2).mean(axis=1)
        self._acc = both[usable:].reshape(-1)
        return self._uart(dec, RATE / (self.baud * k))

    @staticmethod
    def _filt(x, f, ph, state, L):
        n = np.arange(len(x))
        w = 2 * math.pi * f / RATE
        bb = x * np.exp(-1j * (ph + w * n))
        ph = (ph + w * len(x)) % (2 * math.pi)
        buf = np.concatenate([state, bb])
        if len(buf) < L:
            return np.zeros(0), ph, buf
        c = np.cumsum(np.concatenate([[0], buf]))
        out = np.abs((c[L:] - c[:-L]) / L)
        return out, ph, buf[-(L - 1):]

    def _uart(self, dec: np.ndarray, bl: float) -> str:
        """bl = samples per bit (fractional). Sample each bit at its centre."""
        out = []
        for m, s in dec:
            # automatic threshold correction: each tone against its own recent peak
            self._pk_m = max(m, self._pk_m * 0.9985)
            self._pk_s = max(s, self._pk_s * 0.9985)
            lo = min(m, s)
            self._floor += (0.001 if lo > self._floor else 0.02) * (lo - self._floor)
            sig = max(self._pk_m, self._pk_s)
            self.snr_db = 20 * math.log10(max(sig, 1e-9) / max(self._floor, 1e-9))
            d = (m - self._floor) / max(self._pk_m - self._floor, 1e-9) - \
                (s - self._floor) / max(self._pk_s - self._floor, 1e-9)
            self.level = min(1.0, max(0.0, (max(m, s) - self._floor) / max(sig - self._floor, 1e-9)))
            if self.snr_db < 6 + 24 * self.squelch:
                self._st = "idle"
                self._prev = d
                continue
            if self._st == "idle":
                if self._prev > 0 >= d:            # mark -> space: maybe a start bit
                    self._st, self._cnt, self._next = "start", 0.0, bl / 2 - 0.5
            else:
                self._cnt += 1
                if self._cnt >= self._next:
                    self._next += bl
                    if self._st == "start":
                        if d < 0:
                            self._st, self._bits, self._nbit = "data", 0, 0
                        else:
                            self._st = "idle"          # glitch
                    elif self._st == "data":
                        if d > 0:
                            self._bits |= 1 << self._nbit
                        self._nbit += 1
                        if self._nbit == 5:
                            self._st = "stop"
                    elif self._st == "stop":
                        if d > 0:
                            out.append(self._char(self._bits))
                        self._st = "idle"
            self._prev = d
        return "".join(out)

    def _char(self, code: int) -> str:
        if code == CODE_LTRS:
            self.figs = False
            return ""
        if code == CODE_FIGS:
            self.figs = True
            return ""
        ch = (FIGS if self.figs else LTRS)[code] or ""
        if ch == " " and self.usos:
            self.figs = False
        if ch == "\r":
            return ""
        if ch == "\a":
            return ""
        return ch

    def find_tones(self) -> float | None:
        """Look for a mark/space pair at the current shift in the last 2 s; returns the
        lower tone frequency (also applied) or None."""
        if len(self._hist) < RATE:
            return None
        S = np.abs(np.fft.rfft(self._hist * np.hanning(len(self._hist)), n=16384)) ** 2
        f = np.fft.rfftfreq(16384, 1 / RATE)
        df = f[1]
        sh = int(round(self.shift / df))
        sel = np.nonzero((f >= 300) & (f <= 3000 - self.shift))[0]
        # smooth a little so a tone's energy is counted wherever it falls
        Ssm = np.convolve(S, np.ones(5) / 5, mode="same")
        score = Ssm[sel] + Ssm[sel + sh]
        balance = np.minimum(Ssm[sel], Ssm[sel + sh])
        score = np.where(balance > 4 * np.median(Ssm), score, 0)
        if not score.any():
            return None
        lo = float(f[sel[int(np.argmax(score))]])
        self.mark = round(lo)      # self.mark is always the lower tone; tones() mirrors for USB
        return self.mark


# ---------------------------------------------------------------- encoder
def encode(text: str, usos: bool = True) -> list[int]:
    """Text -> Baudot codes, with the needed LTRS/FIGS shifts. Starts in LTRS."""
    codes = [CODE_LTRS, CODE_LTRS]
    figs = False
    for ch in text.upper():
        if ch == "\n":
            codes += [8, 2]                   # CR LF
            continue
        if ch == " ":
            codes.append(4)
            if usos:
                figs = False
            continue
        if ch in _ENC_L:
            if figs:
                codes.append(CODE_LTRS)
                figs = False
            codes.append(_ENC_L[ch])
        elif ch in _ENC_F:
            if not figs:
                codes.append(CODE_FIGS)
                figs = True
            codes.append(_ENC_F[ch])
    return codes


def modulate(text: str, mark: float = 2125.0, shift: float = 170.0, baud: float = 45.45,
             fs: int = 48_000, usb: bool = False, reverse: bool = False, amplitude: float = 1.0,
             lead_in: float = 0.3, tail: float = 0.15) -> np.ndarray:
    """AFSK audio for text: mark idle lead-in, 1 start, 5 data, 1.5 stop bits per character."""
    fm, fsp = mark, mark + shift
    if usb != reverse:
        fm, fsp = fsp, fm
    bits: list[tuple[int, float]] = [(1, lead_in * baud)]
    for code in encode(text):
        bits.append((0, 1.0))
        for i in range(5):
            bits.append(((code >> i) & 1, 1.0))
        bits.append((1, 1.5))
    bits.append((1, tail * baud))
    freqs = []
    t = 0.0
    sp_bit = fs / baud
    total = 0
    for b, nbits in bits:
        t += nbits * sp_bit
        n = int(round(t)) - total
        total += n
        freqs.append(np.full(n, fm if b else fsp))
    f = np.concatenate(freqs)
    phase = np.cumsum(2 * math.pi * f / fs)
    w = np.sin(phase)
    r = int(0.005 * fs)
    ramp = (1 - np.cos(np.pi * np.arange(r) / r)) / 2
    w[:r] *= ramp
    w[-r:] *= ramp[::-1]
    return (amplitude * w).astype(np.float32)
