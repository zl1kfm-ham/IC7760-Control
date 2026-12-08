# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Audio scope, like the radio's AUDIO SCOPE: an FFT of the receive audio on the
left and an oscilloscope waveform on the right. Fed with audio blocks via push();
the app gets real radio audio with the audio phase (LAN stream / USB codec)."""
from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QSplitter, QWidget

from .theme import RAISED, SCOPE_BG
from .widgets import ACCENT, GRID, TEXT_DIM, mono_font

FFT_SIZE = 1024
MAX_HZ = 4000          # SSB/CW/data audio lives below ~3 kHz; show to 4 kHz
FLOOR_DB, TOP_DB = -90.0, 0.0


class _View(QWidget):
    """One half of the audio scope (FFT or oscilloscope); drawing lives in AudioScope."""

    def __init__(self, owner: "AudioScope", which: str) -> None:
        super().__init__()
        self.owner, self.which = owner, which
        self.setMinimumSize(120, 70)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAttribute(Qt.WA_OpaquePaintEvent)

    def paintEvent(self, _e) -> None:
        o = self.owner
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, SCOPE_BG)
        from .background import background
        if background().in_spectrum:
            background().paint_window_aligned(p, self, ACCENT)
        p.setFont(mono_font(11, True))
        p.setPen(ACCENT)
        if self.which == "fft":
            p.drawText(QPointF(8, 13), "AUDIO FFT")
            o._draw_fft(p, QRectF(36, 18, w - 44, h - 38))
        else:
            p.drawText(QPointF(8, 13), "OSCILLOSCOPE")
            o._draw_osc(p, QRectF(8, 18, w - 16, h - 38))
        if not o.has_audio:
            p.setFont(mono_font(11))
            p.setPen(TEXT_DIM)
            p.drawText(QRectF(0, 0, w, h), Qt.AlignCenter | Qt.TextWordWrap, "No receive audio")


class AudioScope(QWidget):
    """FFT and oscilloscope side by side; drag the divider between them to resize."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rate = 48_000
        self.buf = np.zeros(FFT_SIZE * 4, dtype=np.float32)
        self.spec_db: np.ndarray | None = None
        self.peak_db: np.ndarray | None = None
        self.last_audio = 0.0
        self.setMinimumSize(250, 80)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._win = np.hanning(FFT_SIZE).astype(np.float32)
        self.views = [_View(self, "fft"), _View(self, "osc")]
        self.split = QSplitter(Qt.Horizontal)
        self.split.setHandleWidth(6)
        self.split.setChildrenCollapsible(False)
        for v in self.views:
            self.split.addWidget(v)
        state = QSettings().value("audio_scope/split")
        if state is None or not self.split.restoreState(state):
            self.split.setSizes([620, 380])
        self.split.splitterMoved.connect(
            lambda *_a: QSettings().setValue("audio_scope/split", self.split.saveState()))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.split)
        t = QTimer(self)            # ~25 fps, independent of how audio arrives
        t.timeout.connect(self._tick)
        t.start(40)

    # ------------------------------------------------------------ data
    def push(self, samples: np.ndarray, rate: int) -> None:
        """samples: float32 mono in -1..1."""
        if rate != self.rate:
            self.rate = rate
            self.spec_db = self.peak_db = None
        s = np.asarray(samples, dtype=np.float32)[-len(self.buf):]
        self.buf = np.roll(self.buf, -len(s))
        self.buf[-len(s):] = s
        self.last_audio = time.monotonic()

    def _tick(self) -> None:
        if not self.isVisible():
            return
        if self.has_audio:
            x = self.buf[-FFT_SIZE:] * self._win
            mag = np.abs(np.fft.rfft(x)) / (FFT_SIZE / 4)
            db = 20 * np.log10(np.maximum(mag, 1e-6))
            self.spec_db = db if self.spec_db is None else self.spec_db * 0.6 + db * 0.4
            self.peak_db = (np.maximum(self.spec_db, self.peak_db - 0.8)
                            if self.peak_db is not None else self.spec_db.copy())
        for v in self.views:
            v.update()

    @property
    def has_audio(self) -> bool:
        return time.monotonic() - self.last_audio < 1.0

    # ------------------------------------------------------------ painting (called by the views)
    def _frame(self, p: QPainter, r: QRectF) -> None:
        p.setPen(QPen(RAISED, 1))
        p.setBrush(QColor(SCOPE_BG.red(), SCOPE_BG.green(), SCOPE_BG.blue(), 150))
        p.drawRect(r)

    def _draw_fft(self, p: QPainter, r: QRectF) -> None:
        self._frame(p, r)
        p.setFont(mono_font(10))
        # grid: every 500 Hz, every 20 dB
        for hz in range(0, MAX_HZ + 1, 500):
            x = r.left() + r.width() * hz / MAX_HZ
            p.setPen(GRID)
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            if hz % 1000 == 0:
                p.setPen(TEXT_DIM)
                p.drawText(QRectF(x - 20, r.bottom() + 2, 40, 14), Qt.AlignHCenter | Qt.AlignTop,
                           f"{hz // 1000}k" if hz else "0")
        for db in range(int(FLOOR_DB), int(TOP_DB) + 1, 20):
            y = self._db_y(r, db)
            p.setPen(GRID)
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(TEXT_DIM)
            p.drawText(QRectF(0, y - 7, r.left() - 4, 14), Qt.AlignRight | Qt.AlignVCenter, str(db))
        if self.spec_db is None or not self.has_audio:
            return
        n = int(len(self.spec_db) * min(1.0, MAX_HZ / (self.rate / 2)))
        spec = self.spec_db[:n]
        xs = r.left() + np.arange(n) * r.width() / max(1, n - 1)
        ys = self._db_y(r, spec)
        path = QPainterPath(QPointF(r.left(), r.bottom()))
        for x, y in zip(xs, ys):
            path.lineTo(float(x), float(y))
        path.lineTo(r.right(), r.bottom())
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        c1 = QColor("#22d3ee"); c1.setAlpha(150); g.setColorAt(0, c1)
        c2 = QColor("#0ea5e9"); c2.setAlpha(25); g.setColorAt(1, c2)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillPath(path, g)
        p.setPen(QPen(QColor("#67e8f9"), 1.2))
        p.drawPath(path)
        if self.peak_db is not None:         # slow-decaying peak line
            pk = QPainterPath()
            pys = self._db_y(r, self.peak_db[:n])
            pk.moveTo(float(xs[0]), float(pys[0]))
            for x, y in zip(xs[1:], pys[1:]):
                pk.lineTo(float(x), float(y))
            p.setPen(QPen(QColor(250, 204, 21, 110), 1))
            p.drawPath(pk)
        p.setRenderHint(QPainter.Antialiasing, False)

    @staticmethod
    def _db_y(r: QRectF, db):
        frac = (np.clip(db, FLOOR_DB, TOP_DB) - FLOOR_DB) / (TOP_DB - FLOOR_DB)
        return r.bottom() - frac * r.height()

    def _draw_osc(self, p: QPainter, r: QRectF) -> None:
        self._frame(p, r)
        p.setPen(GRID)
        p.drawLine(QPointF(r.left(), r.center().y()), QPointF(r.right(), r.center().y()))
        for i in range(1, 4):
            x = r.left() + r.width() * i / 4
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        if not self.has_audio:
            return
        # ~25 ms window, triggered on a rising zero crossing so tones stand still
        n = max(64, int(self.rate * 0.025))
        seg = self.buf[-(n * 2):]
        start = 0
        for i in range(1, n):
            if seg[i - 1] < 0 <= seg[i]:
                start = i
                break
        seg = seg[start:start + n]
        peak = max(0.05, float(np.max(np.abs(seg))) if len(seg) else 1.0)
        xs = r.left() + np.arange(len(seg)) * r.width() / max(1, len(seg) - 1)
        ys = r.center().y() - (seg / peak) * (r.height() * 0.45)
        path = QPainterPath(QPointF(float(xs[0]), float(ys[0])))
        for x, y in zip(xs[1:], ys[1:]):
            path.lineTo(float(x), float(y))
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#4ade80"), 1.4))
        p.drawPath(path)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setFont(mono_font(10))
        p.setPen(TEXT_DIM)
        p.drawText(QRectF(r.left() + 4, r.top() + 2, r.width() - 8, 14), Qt.AlignRight,
                   f"{1000 * n / self.rate:.0f} ms · auto gain")
