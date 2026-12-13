# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""PC-side audio processing, in the spirit of AetherSDR's client audio chain.

Receive (what you hear on the PC):   EQ -> noise gate -> AGC     -> boost/limiter
Transmit (the PC microphone):        EQ -> noise gate -> compressor -> limiter

Each side has its own BYPASS that switches every stage off at once: you then hear the
radio's audio exactly as it arrives. Only the PC speaker and PC microphone paths are
processed; audio for digital programs, decoders and the audio scope is never touched.

Plain numpy, no scipy: the EQ is a linear-phase FIR filter applied by FFT (about 11 ms of
delay), and the gate/AGC/compressor compute their gain once per millisecond.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

RATE = 48_000
EQ_FREQS = (100, 250, 500, 1000, 2000, 4000)       # peaking bands, Hz
EQ_TAPS = 1025                                     # odd: linear phase, delay (N-1)/2 samples
SUB = 48                                           # dynamics gain step: 1 ms
log = logging.getLogger("icomctl.audiofx")


# ---------------------------------------------------------------- settings
@dataclass
class FxSettings:
    """One side's chain (receive or transmit). Saved as JSON."""
    bypass: bool = False
    eq_on: bool = False
    hp: int = 0                                    # high-pass corner, Hz (0 = off)
    lp: int = 0                                    # low-pass corner, Hz (0 = off)
    gains: list = field(default_factory=lambda: [0.0] * len(EQ_FREQS))   # dB per band
    gate_on: bool = False
    gate_db: float = -50.0                         # below this the audio is turned down...
    gate_range: float = 30.0                       # ...by this many dB
    dyn_on: bool = False                           # receive: AGC; transmit: compressor
    agc_target: float = -18.0                      # AGC: level it aims for, dBFS
    agc_max: float = 20.0                          # AGC: most it will amplify, dB
    comp_db: float = -24.0                         # compressor threshold, dBFS
    comp_ratio: float = 3.0
    comp_makeup: float = 6.0

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text) -> "FxSettings":
        s = cls()
        try:
            d = json.loads(text) if text else {}
        except (TypeError, ValueError):
            d = {}
        for k, v in d.items():
            if hasattr(s, k):
                setattr(s, k, v)
        g = [float(x) for x in (s.gains or [])][:len(EQ_FREQS)]
        s.gains = g + [0.0] * (len(EQ_FREQS) - len(g))
        return s

    @property
    def active(self) -> bool:
        return not self.bypass and (self.eq_on or self.gate_on or self.dyn_on)


# ---------------------------------------------------------------- EQ
def _peaking(f: np.ndarray, f0: float, gain_db: float, q: float = 1.2) -> np.ndarray:
    """|H| of an RBJ peaking biquad at frequencies f."""
    a = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / RATE
    alpha = np.sin(w0) / (2 * q)
    b = np.array([1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a])
    den = np.array([1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a])
    z = np.exp(-1j * 2 * np.pi * f / RATE)
    return np.abs((b[0] + b[1] * z + b[2] * z * z) / (den[0] + den[1] * z + den[2] * z * z))


def eq_response(s: FxSettings, f: np.ndarray) -> np.ndarray:
    h = np.ones_like(f, dtype=float)
    ff = np.maximum(f, 1.0)
    if s.hp:
        h /= np.sqrt(1 + (s.hp / ff) ** 8)        # 4th-order Butterworth magnitude
    if s.lp:
        h /= np.sqrt(1 + (ff / s.lp) ** 8)
    for f0, g in zip(EQ_FREQS, s.gains):
        if abs(g) > 0.05:
            h *= _peaking(f, f0, g)
    return h


def eq_taps(s: FxSettings) -> np.ndarray:
    """Linear-phase FIR with the EQ's magnitude response."""
    n_fft = 8192
    f = np.fft.rfftfreq(n_fft, 1 / RATE)
    h = np.fft.irfft(eq_response(s, f), n_fft)
    h = np.roll(h, EQ_TAPS // 2)[:EQ_TAPS] * np.hanning(EQ_TAPS)
    return h.astype(np.float64)


class StreamFIR:
    """FIR filter for a stream of blocks of any length (FFT convolution, overlap-save)."""

    def __init__(self, taps: np.ndarray) -> None:
        self.taps = taps
        self.hist = np.zeros(len(taps) - 1)
        self._spec: dict[int, np.ndarray] = {}

    def process(self, x: np.ndarray) -> np.ndarray:
        if not len(x):
            return x
        buf = np.concatenate([self.hist, x])
        n = 1 << int(np.ceil(np.log2(len(buf))))
        spec = self._spec.get(n)
        if spec is None:
            spec = self._spec[n] = np.fft.rfft(self.taps, n)
        y = np.fft.irfft(np.fft.rfft(buf, n) * spec, n)[len(self.taps) - 1:len(buf)]
        self.hist = buf[-(len(self.taps) - 1):]
        return y.astype(np.float32)


# ---------------------------------------------------------------- dynamics
class Dynamics:
    """Gate, AGC or compressor: a gain worked out from the level of each 1 ms slice,
    smoothed (fast attack, slower release) and ramped sample by sample."""

    def __init__(self, kind: str, s: FxSettings) -> None:
        self.kind, self.s = kind, s
        self.g_db = 0.0
        self.level = -120.0          # smoothed level, dBFS (AGC)
        rel = {"gate": 0.15, "agc": 0.8, "comp": 0.2}[kind]
        att = {"gate": 0.002, "agc": 0.01, "comp": 0.005}[kind]
        self.a_att = np.exp(-SUB / RATE / att)
        self.a_rel = np.exp(-SUB / RATE / rel)
        self._last_lin = 1.0

    def _target(self, lvl: float) -> float:
        s = self.s
        if self.kind == "gate":
            return -s.gate_range if lvl < s.gate_db else 0.0
        if self.kind == "comp":
            over = lvl - s.comp_db
            return (-over * (1 - 1 / max(1.0, s.comp_ratio)) if over > 0 else 0.0) + s.comp_makeup
        # AGC: bring the smoothed level to the target, but never lift silence/noise floor
        self.level = lvl if lvl > self.level else self.level * 0.995 + lvl * 0.005
        if self.level < -70:
            return self.g_db
        return float(np.clip(s.agc_target - self.level, -30.0, s.agc_max))

    def process(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        if not n:
            return x
        k = -(-n // SUB)
        pad = np.zeros(k * SUB, dtype=np.float32)
        pad[:n] = x
        rms = np.sqrt(np.mean(pad.reshape(k, SUB) ** 2, axis=1) + 1e-12)
        lvl = 20 * np.log10(rms)
        gains = np.empty(k)
        g = self.g_db
        for i in range(k):
            t = self._target(float(lvl[i]))
            a = self.a_att if t < g else self.a_rel
            g = t + (g - t) * a
            gains[i] = g
        self.g_db = g
        lin = 10 ** (gains / 20)
        ramp = np.interp(np.arange(k * SUB), np.arange(k) * SUB + SUB - 1,
                         lin, left=self._last_lin)[:n]
        self._last_lin = float(lin[-1])
        return (x * ramp).astype(np.float32)


def soft_limit(x: np.ndarray, ceiling: float = 0.95) -> np.ndarray:
    """Leave quiet audio alone; round off peaks above about the ceiling instead of clipping."""
    knee = ceiling * 0.8
    y = x.copy()
    over = np.abs(x) > knee
    if np.any(over):
        a = np.abs(x[over])
        y[over] = np.sign(x[over]) * (knee + (ceiling - knee) * np.tanh((a - knee) / (ceiling - knee)))
    return y


# ---------------------------------------------------------------- chain
class Chain:
    """One side's stages. update() builds new stages and swaps them in one step, so the
    audio thread can keep calling process() while settings change."""

    def __init__(self, side: str, settings: FxSettings | None = None) -> None:
        self.side = side                 # "rx" or "tx"
        self.boost_db = 0.0              # receive only: extra gain after the chain
        self._stages: list = []
        self.settings = FxSettings()
        self.update(settings or FxSettings())

    def update(self, s: FxSettings) -> None:
        stages: list = []
        if not s.bypass:
            if s.eq_on and (s.hp or s.lp or any(abs(g) > 0.05 for g in s.gains)):
                stages.append(StreamFIR(eq_taps(s)))
            if s.gate_on:
                stages.append(Dynamics("gate", s))
            if s.dyn_on:
                stages.append(Dynamics("agc" if self.side == "rx" else "comp", s))
        self.settings = s
        self._stages = stages

    @property
    def active(self) -> bool:
        return bool(self._stages) or self.boost_db > 0

    def process(self, x: np.ndarray) -> np.ndarray:
        stages, boost = self._stages, self.boost_db
        if not stages and boost <= 0:
            return x
        y = np.asarray(x, dtype=np.float32)
        for st in stages:
            y = st.process(y)
        if boost > 0:
            y = y * (10 ** (boost / 20))
        return soft_limit(y)


# ---------------------------------------------------------------- recording
class Recorder:
    """Writes audio to a 16-bit mono 48 kHz WAV file on its own thread (never from the
    audio callback itself, so a slow disk can't cause dropouts)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._q: queue.Queue = queue.Queue()
        self.samples = 0
        self._wav = wave.open(str(self.path), "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(RATE)
        self._t = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._t.start()
        log.info("recording to %s", self.path)

    def write(self, x: np.ndarray) -> None:
        if len(x):
            self._q.put(np.asarray(x, dtype=np.float32).copy())

    def _run(self) -> None:
        while True:
            x = self._q.get()
            if x is None:
                break
            pcm = (np.clip(x, -1.0, 1.0) * 32767).astype("<i2")
            self._wav.writeframes(pcm.tobytes())
            self.samples += len(x)

    def close(self) -> float:
        """Finish the file; returns its length in seconds."""
        self._q.put(None)
        self._t.join(timeout=5)
        self._wav.close()
        log.info("recording stopped: %s (%.1f s)", self.path, self.samples / RATE)
        return self.samples / RATE
