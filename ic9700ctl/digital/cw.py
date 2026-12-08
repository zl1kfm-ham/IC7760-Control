# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""CW (Morse) decoder with automatic tone and speed tracking, plus Morse timing helpers
for the keyboard sender.

Decoder chain (input: 48 kHz receive audio)
  1. decimate to 8 kHz
  2. tone finder: FFT of the last second, strongest steady peak in the search range
     (AFC follows the station; or the tone can be fixed)
  3. I/Q mix to 0 Hz at the tone, low-pass matched to the current speed -> envelope (1 kHz)
  4. adaptive threshold between the noise floor and the signal peak, with hysteresis
     and a squelch (no garbage printed from noise)
  5. key-down / key-up durations; the dot length is learned continuously by splitting
     recent key-down times into dots and dashes (handles hand-sent and keyer CW, 5-60 wpm)
  6. element gaps / letter gaps / word gaps from the same dot length -> characters
"""
from __future__ import annotations

import math
from collections import deque

import numpy as np

MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
    "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
    "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..", "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.", ".": ".-.-.-", ",": "--..--",
    "?": "..--..", "/": "-..-.", "=": "-...-", "+": ".-.-.", "-": "-....-", "(": "-.--.", ")": "-.--.-",
    "'": ".----.", ":": "---...", ";": "-.-.-.", '"': ".-..-.", "@": ".--.-.", "!": "-.-.--",
    "&": ".-...",
}
PROSIGNS = {"<SK>": "...-.-", "<KN>": "-.--.", "<AR>": ".-.-.", "<BT>": "-...-", "<AS>": ".-...",
            "<SOS>": "...---...", "<HH>": "........"}
DECODE = {v: k for k, v in MORSE.items()}
DECODE.update({"...-.-": "<SK>", "........": "<HH>", "...---...": "<SOS>", "-.--.": "(", ".-.-.": "+"})

RATE_IN = 48_000
RATE = 8_000
ENV_RATE = 1_000


def morse_units(text: str) -> int:
    """Length of text in dot units at standard spacing (for timing the sender)."""
    units = 0
    for word in text.upper().split(" "):
        if not word:
            units += 7
            continue
        for ch in word:
            code = MORSE.get(ch)
            if code:
                units += sum(1 if e == "." else 3 for e in code) + len(code) - 1 + 3
        units += 4          # 3 (letter gap) + 4 = 7 word gap
    return units


def seconds(text: str, wpm: float) -> float:
    return morse_units(text) * 1.2 / max(5.0, wpm)


class _Decimator:
    """48 kHz -> 8 kHz with a windowed-sinc low-pass, block by block."""

    def __init__(self, factor: int = 6, taps: int = 121) -> None:
        n = np.arange(taps) - (taps - 1) / 2
        fc = 0.45 / factor
        h = np.sinc(2 * fc * n) * np.hamming(taps)
        self.h = (h / h.sum()).astype(np.float64)
        self.f = factor
        self.tail = np.zeros(taps - 1)
        self.phase = 0

    def __call__(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate([self.tail, x.astype(np.float64)])
        y = np.convolve(buf, self.h, mode="valid")
        self.tail = buf[-(len(self.h) - 1):]
        out = y[self.phase::self.f]
        self.phase = (self.phase - len(y)) % self.f
        return out


class CwDecoder:
    def __init__(self) -> None:
        self.decim = _Decimator()
        self.tone = 700.0
        self.afc = True
        self.fmin, self.fmax = 300.0, 1200.0
        self.squelch = 0.35            # 0..1 (higher = needs a stronger signal)
        self.dot_ms = 60.0             # 20 wpm to start
        self._hist = np.zeros(0)       # last second at 8 kHz, for the tone finder
        self._since_fft = 0
        self._phase = 0.0
        self._lp_state = np.zeros(0, dtype=complex)
        self._env_acc = np.zeros(0)
        self.noise = 1e-6
        self.peak = 1e-5
        self.key = False
        self.run_ms = 0.0              # length of the current key-down / key-up run
        self.code = ""
        self.marks: deque[float] = deque(maxlen=24)
        self.word_done = True
        self.level = 0.0               # 0..1, for a signal bar
        self.snr_db = 0.0
        self._pending_tone = None

    @property
    def wpm(self) -> float:
        return 1200.0 / self.dot_ms

    def reset(self) -> None:
        self.code = ""
        self.marks.clear()
        self.key = False
        self.run_ms = 0.0

    # ------------------------------------------------------------ audio in
    def process(self, samples48k: np.ndarray) -> str:
        """Feed receive audio; returns any newly decoded text."""
        x = self.decim(np.asarray(samples48k))
        if not len(x):
            return ""
        self._hist = np.concatenate([self._hist, x])[-RATE:]
        self._since_fft += len(x)
        if self.afc and self._since_fft >= RATE // 4 and len(self._hist) >= RATE // 2:
            self._since_fft = 0
            self._find_tone()
        env = self._envelope(x)
        return self._slice(env)

    def _find_tone(self) -> None:
        h = self._hist * np.hanning(len(self._hist))
        S = np.abs(np.fft.rfft(h, n=8192)) ** 2
        f = np.fft.rfftfreq(8192, 1 / RATE)
        sel = (f >= self.fmin) & (f <= self.fmax)
        if not sel.any():
            return
        Ss = S[sel]
        i = int(np.argmax(Ss))
        if Ss[i] < 12 * np.median(Ss):           # nothing steady enough to lock on
            return
        new = float(f[sel][i])
        if abs(new - self.tone) < 8:
            self.tone += 0.3 * (new - self.tone)  # fine-track
        elif self._pending_tone is not None and abs(new - self._pending_tone) < 15:
            self.tone = new                       # seen twice in a row: move
            self._pending_tone = None
            self.reset()
        else:
            self._pending_tone = new

    def _envelope(self, x: np.ndarray) -> np.ndarray:
        n = np.arange(len(x))
        w = 2 * math.pi * self.tone / RATE
        bb = x * np.exp(-1j * (self._phase + w * n))
        self._phase = (self._phase + w * len(x)) % (2 * math.pi)
        # low-pass: two boxcars ~ half a dot long (close to a matched filter; the
        # bandwidth follows the speed)
        L = int(max(8, min(600, self.dot_ms * RATE / 1000 / 2)))
        buf = np.concatenate([self._lp_state, bb])
        if len(buf) < 2 * L:
            self._lp_state = buf
            return np.zeros(0)
        c = np.cumsum(np.concatenate([[0], buf]))
        m1 = (c[L:] - c[:-L]) / L
        c2 = np.cumsum(np.concatenate([[0], m1]))
        m2 = (c2[L:] - c2[:-L]) / L
        self._lp_state = buf[-(2 * L - 2):]
        env = np.abs(m2)
        env = np.concatenate([self._env_acc, env])
        k = RATE // ENV_RATE
        usable = len(env) - len(env) % k
        out = env[:usable].reshape(-1, k).mean(axis=1)
        self._env_acc = env[usable:]
        return out

    def _slice(self, env: np.ndarray) -> str:
        if not len(env):
            return ""
        # levels from the last 3 s: noise = 20th percentile (CW is off at least that much
        # of the time), signal = 95th percentile; robust against long dashes and fading
        self._envhist = np.concatenate([getattr(self, "_envhist", np.zeros(0)), env])[-3 * ENV_RATE:]
        h = self._envhist
        if len(h) < ENV_RATE // 2:
            return ""
        self.noise, sig = np.percentile(h, (20, 95))
        self.peak = max(sig, self.noise * 1.01)
        span = self.peak - self.noise
        self.snr_db = 20 * math.log10(max(self.peak, 1e-12) / max(self.noise, 1e-12))
        ok = self.snr_db > 6 + 24 * self.squelch
        hi = self.noise + 0.55 * span
        lo = self.noise + 0.40 * span
        out = []
        for v in env:
            self.level = min(1.0, max(0.0, (v - self.noise) / span)) if span > 0 else 0.0
            new_key = self.key
            if not self.key and v > hi and ok:
                new_key = True
            elif self.key and (v < lo or not ok):
                new_key = False
            self.run_ms += 1000 / ENV_RATE
            if new_key != self.key:
                out.append(self._edge(self.key, self.run_ms))
                self.key = new_key
                self.run_ms = 0.0
            elif not self.key:
                out.append(self._gap_timeout())
        return "".join(out)

    # ------------------------------------------------------------ timing
    def _edge(self, was_down: bool, ms: float) -> str:
        dot = self.dot_ms
        if was_down:
            if ms < max(8.0, 0.4 * dot):          # click / noise spike
                return ""
            if ms < 6 * dot:                      # (a long carrier isn't Morse timing)
                self.marks.append(ms)
                self._learn_speed()
            self.code += "." if ms < 2.0 * self.dot_ms else "-"
            if len(self.code) > 9:
                self.code = ""
            self.word_done = False
            return ""
        return ""   # gaps are handled continuously in _gap_timeout

    def _gap_timeout(self) -> str:
        dot = self.dot_ms
        s = ""
        if self.code and self.run_ms > 2.2 * dot:       # letter finished
            s = DECODE.get(self.code, "*")
            self.code = ""
        if not self.word_done and not self.code and self.run_ms > 5.0 * dot:
            self.word_done = True
            s += " "
        return s

    def _learn_speed(self) -> None:
        m = np.array(self.marks)
        if len(m) < 4:
            return
        lm = np.log(m)
        lo, hi = lm.min(), lm.max()
        if hi - lo < math.log(1.8):           # only one kind of element so far (e.g. "EEE" / "TTT")
            return
        # 2-means on log durations
        a, b = lo, hi
        for _ in range(8):
            short = lm[np.abs(lm - a) <= np.abs(lm - b)]
            long_ = lm[np.abs(lm - a) > np.abs(lm - b)]
            if not len(short) or not len(long_):
                return
            a, b = short.mean(), long_.mean()
        dot, dash = math.exp(a), math.exp(b)
        if not 1.8 < dash / dot < 5.0:
            return
        # need a real population of each (noise makes stray short marks)
        n_short = int((np.abs(lm - a) <= np.abs(lm - b)).sum())
        if n_short < 2 or len(lm) - n_short < 2:
            return
        est = 0.5 * (dot + dash / 3)
        est = max(20.0, min(240.0, est))         # 60 .. 5 wpm
        step = max(-0.12, min(0.12, (est - self.dot_ms) / self.dot_ms))   # at most 12% per mark
        self.dot_ms *= 1 + 0.5 * step


def keying_envelope(text: str, wpm: float, rate: int = RATE) -> np.ndarray:
    """0/1 key-down envelope for text (used by tests to make Morse audio)."""
    dot = int(round(1.2 / wpm * rate))
    out = []
    for word in text.upper().split(" "):
        for ch in word:
            code = PROSIGNS.get(ch) or MORSE.get(ch)
            if not code:
                continue
            for i, e in enumerate(code):
                out += [1] * (dot if e == "." else 3 * dot)
                if i < len(code) - 1:
                    out += [0] * dot
            out += [0] * (3 * dot)
        out += [0] * (4 * dot)
    return np.array(out, dtype=np.float64)


# characters the radio's CW keyer (CI-V 17) accepts
RADIO_CW_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/?.,-^ ")


def to_radio_text(text: str) -> str:
    """Upper-case and replace what the radio can't send: prosigns <AR> -> ^AR."""
    t = text.upper()
    for ps in PROSIGNS:
        t = t.replace(ps, "^" + ps[1:-1])
    t = t.replace("=", "^BT").replace("+", "^AR")
    return "".join(ch for ch in t if ch in RADIO_CW_CHARS)
