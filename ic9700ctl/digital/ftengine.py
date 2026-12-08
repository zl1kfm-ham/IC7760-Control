# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""FT8/FT4 station engine: buffers receive audio against the corrected clock, decodes
each slot in the background, and starts transmissions on the slot boundaries."""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal

from . import ftx
from .timesync import CLOCK

log = logging.getLogger("icomctl.ft")
RATE = 48_000
DECODE_AT = {"FT8": 14.3, "FT4": 7.1}     # seconds into the slot when decoding starts
EARLY = 1.0                               # audio kept from before the slot (negative DT)


class FtEngine(QObject):
    decoded = Signal(object, float, str)       # list[Decode], slot start (UTC), mode name
    txStart = Signal(object, str)              # audio (48 kHz), message
    status = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.mode = ftx.FT8
        self.decoders = {name: ftx.Decoder(m) for name, m in ftx.MODES.items()}
        self.enabled = False
        self.buf = np.zeros(RATE * 40, dtype=np.float32)
        self.total = 0                     # samples received since start
        self._arrivals: deque[tuple[float, int]] = deque(maxlen=400)
        self._last_slot_decoded = None
        self._busy = False
        # transmit
        self.tx_enabled = False
        self.tx_message = ""
        self.tx_freq = 1500.0
        self.tx_even = True                # transmit in the first/even slot (00, 30 s for FT8)
        self.tx_level = 0.3
        self.late_start = 2.0              # FT8: start up to this late into the slot
        self.transmitting = False
        self._tx_slot = None
        self._pending_wave = None
        self._go_timer = QTimer(self)
        self._go_timer.setSingleShot(True)
        self._go_timer.setTimerType(Qt.PreciseTimer)
        self._go_timer.timeout.connect(self._go)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.timer.start(50)

    # ------------------------------------------------------------ receive
    def set_mode(self, name: str) -> None:
        self.mode = ftx.MODES[name]
        self._last_slot_decoded = None
        self.late_start = 2.0 if name == "FT8" else 0.8

    def feed(self, samples: np.ndarray) -> None:
        if not self.enabled:
            return
        size = len(self.buf)
        samples = np.asarray(samples, dtype=np.float32)[-size:]
        n = len(samples)
        p = self.total % size                       # ring buffer
        first = min(n, size - p)
        self.buf[p:p + first] = samples[:first]
        self.buf[:n - first] = samples[first:]
        self.total += n
        self._arrivals.append((CLOCK.now(), self.total))

    def last_samples(self, n: int) -> np.ndarray:
        size = len(self.buf)
        n = min(n, size, self.total)
        end = self.total % size
        idx = (np.arange(end - n, end)) % size
        return self.buf[idx].copy()

    def sample_time_of_last(self) -> float | None:
        """Corrected UTC time of the newest sample. Audio can only arrive late, never early,
        so the earliest-looking arrival in the last few seconds is the best estimate."""
        if not self._arrivals:
            return None
        t_now, n_now = self._arrivals[-1]
        recent = list(self._arrivals)[-100:]          # ~2 s: limits drift if rates differ a little
        best = min(t + (n_now - n) / RATE for t, n in recent)
        return min(t_now, best) - CLOCK.dt_trim

    def slot_start(self, t: float) -> float:
        return math.floor(t / self.mode.slot) * self.mode.slot

    def slot_is_even(self, slot_start: float) -> bool:
        return int(round(slot_start / self.mode.slot)) % 2 == 0

    def _tick(self) -> None:
        now = CLOCK.now()
        self._tx_check(now)
        if not self.enabled or self._busy:
            return
        name = self.mode.name
        s0 = self.slot_start(now)
        if now - s0 < DECODE_AT[name] or self._last_slot_decoded == s0:
            return
        t_last = self.sample_time_of_last()
        if t_last is None or t_last < s0 + DECODE_AT[name] - 0.5:
            return                                     # audio not flowing (or far behind)
        self._last_slot_decoded = s0
        t_first = s0 - EARLY
        n_want = int((t_last - t_first) * RATE)
        n_want = min(n_want, len(self.buf), self.total)
        audio = self.last_samples(n_want)
        t_first = t_last - n_want / RATE
        self._busy = True
        dec = self.decoders[name]
        threading.Thread(target=self._decode, args=(dec, audio, t_first - s0, s0, name),
                         name="ft-decode", daemon=True).start()

    def _decode(self, dec, audio, t_first_rel, s0, name) -> None:
        try:
            t = time.perf_counter()
            x = ftx.resample_48k_to_12k(audio)
            res = dec.decode(x, t_first_rel)
            log.info("%s slot %s: %d decodes in %.1f s", name, time.strftime("%H%M%S", time.gmtime(s0)),
                     len(res), time.perf_counter() - t)
            self.decoded.emit(res, s0, name)
        except Exception:
            log.exception("decode failed")
        finally:
            self._busy = False

    # ------------------------------------------------------------ transmit
    def _tx_check(self, now: float) -> None:
        if not self.tx_enabled or not self.tx_message or self.transmitting:
            return
        s0 = self.slot_start(now)
        if self.slot_is_even(s0) != self.tx_even or self._tx_slot == s0:
            return
        into = now - s0
        if into > self.mode.start + self.late_start:
            return
        self._tx_slot = s0
        try:
            tones = ftx.encode(self.tx_message, self.mode)
        except Exception as e:
            self.status.emit(f"Can't send '{self.tx_message}': {e}")
            self.tx_enabled = False
            return
        wave = ftx.synth(tones, self.mode, self.tx_freq, fs=RATE, amplitude=self.tx_level)
        delay = s0 + self.mode.start - CLOCK.now()
        self._pending_wave = wave
        if delay > 0:
            self._go_timer.start(int(delay * 1000))
        else:
            # late start: send the whole message, late (decoders accept DT up to ~+2.5 s)
            self._go()

    def _go(self) -> None:
        wave, self._pending_wave = self._pending_wave, None
        if not self.tx_enabled or wave is None:
            return
        self.transmitting = True
        self.txStart.emit(wave, self.tx_message)

    def tx_finished(self) -> None:
        self.transmitting = False

    def halt(self) -> None:
        self.tx_enabled = False
        self.transmitting = False
        self._go_timer.stop()
        self._pending_wave = None
