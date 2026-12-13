# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Custom-painted widgets: frequency readout, meter bars, spectrum + waterfall."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QInputDialog, QMessageBox, QSizePolicy, QWidget

from .. import models

# shared theme colours: rewritten in place when the light/dark theme changes
from .theme import (ACCENT, BORDER, BRIGHT, GRID, PANEL, RAISED, SCOPE_BG, SUB_ACCENT, TEXT,
                    DIM as TEXT_DIM)


def _alpha(c: QColor, a: int) -> QColor:
    c = QColor(c); c.setAlpha(a); return c


def mono_font(px: int, bold: bool = False) -> QFont:
    f = QFont()
    # Windows, macOS, Linux monospace faces in turn; the style hint covers anything else
    f.setFamilies(["Consolas", "Menlo", "SF Mono", "DejaVu Sans Mono", "Liberation Mono"])
    f.setStyleHint(QFont.Monospace)
    f.setPixelSize(px)
    f.setBold(bold)
    return f


# ------------------------------------------------------------------ frequency
class FrequencyDisplay(QWidget):
    """Large VFO readout. Scroll over a digit to tune by that digit's step,
    double-click to type a frequency, click to make this receiver active."""

    tuneRequested = Signal(int)
    activated = Signal()
    muteClicked = Signal()
    powerClicked = Signal()        # receiver on/off (only shown when has_power)

    def __init__(self, label: str, color: QColor, has_power: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.label = label
        self.color = color
        self.has_power = has_power
        self.hz = 0
        self.mode = "---"
        self.filt = 1
        self.active = False
        self.tx = False
        self.rx_on = True
        self.muted = False
        self._digit_rects: list[tuple[QRectF, int]] = []
        self._buttons: dict[str, QRectF] = {}
        self.setMinimumSize(200, 64)          # digits scale with the panel's size
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMouseTracking(True)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(600, 110)

    def set_freq(self, hz: int) -> None:
        self.hz = hz; self.update()

    def set_mode(self, mode: str, filt: int) -> None:
        self.mode, self.filt = mode, filt; self.update()

    def set_active(self, on: bool) -> None:
        self.active = on; self.update()

    def set_tx(self, on: bool) -> None:
        self.tx = on; self.update()

    def set_rx_on(self, on: bool) -> None:
        self.rx_on = on; self.update()

    def set_muted(self, on: bool) -> None:
        self.muted = on; self.update()

    def _pill(self, p: QPainter, x: float, y: float, key: str, text: str, lit: bool, warn: bool) -> float:
        """Small clickable button drawn in the header; returns the x after it."""
        p.setFont(mono_font(11, True))
        w = QFontMetricsF(p.font()).horizontalAdvance(text) + 16
        rect = QRectF(x, y, w, 20)
        self._buttons[key] = rect
        if warn:
            p.setBrush(QColor(239, 68, 68, 70)); p.setPen(QPen(QColor("#f87171"), 1))
        elif lit:
            c = QColor(self.color); c.setAlpha(60)
            p.setBrush(c); p.setPen(QPen(self.color, 1))
        else:
            p.setBrush(_alpha(RAISED, 160)); p.setPen(QPen(BORDER, 1))
        p.drawRoundedRect(rect, 10, 10)
        warn_text = QColor("#fecaca") if TEXT.lightness() > 128 else QColor("#b91c1c")   # dark / light
        p.setPen(warn_text if warn else (TEXT if lit else TEXT_DIM))
        p.drawText(rect, Qt.AlignCenter, text)
        return x + w + 6

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        frame = QPainterPath()
        frame.addRoundedRect(r, 8, 8)
        # translucent glass panel: the window-wide map shows through
        glass = QColor(PANEL); glass.setAlpha(150)
        p.fillPath(frame, glass)
        p.setPen(QPen(self.color if self.active else BORDER, 2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(frame)

        p.setFont(mono_font(14, True))
        p.setPen(self.color)
        p.drawText(r.adjusted(12, 8, 0, 0), Qt.AlignLeft | Qt.AlignTop, self.label)
        lw = QFontMetricsF(mono_font(14, True)).horizontalAdvance(self.label)
        # header buttons after the label
        self._buttons.clear()
        bx = r.left() + 12 + lw + 12
        if self.has_power:
            bx = self._pill(p, bx, r.top() + 7, "power", "ON" if self.rx_on else "OFF",
                            lit=self.rx_on, warn=not self.rx_on)
        self._pill(p, bx, r.top() + 7, "mute", "MUTED" if self.muted else "MUTE",
                   lit=False, warn=self.muted)

        p.setFont(mono_font(14, True))
        p.setPen(TEXT_DIM)
        p.drawText(r.adjusted(0, 8, -12, 0), Qt.AlignRight | Qt.AlignTop,
                   f"{self.mode}   FIL{self.filt}")
        if self.tx:
            p.setPen(QColor("#ef4444"))
            p.drawText(r.adjusted(0, 8, 0, 0), Qt.AlignHCenter | Qt.AlignTop, "TX")
        elif not self.rx_on:
            p.setPen(QColor("#f87171"))
            p.drawText(r.adjusted(0, 8, 0, 0), Qt.AlignHCenter | Qt.AlignTop, "RX OFF")

        # frequency: centred horizontally and vertically in the panel
        text = f"{self.hz:,}".replace(",", ".")
        size = int(min(r.height() * 0.5, r.width() / max(len(text), 1) * 1.5))
        font = mono_font(size, True)
        fm = QFontMetricsF(font)
        tw = fm.horizontalAdvance(text)
        x = r.center().x() - tw / 2
        y = max(r.center().y() + fm.capHeight() / 2, r.top() + 26 + fm.capHeight())
        p.setFont(font)
        bright = TEXT if self.rx_on else TEXT_DIM
        self._digit_rects.clear()
        power = 0
        for i in range(len(text) - 1, -1, -1):
            ch = text[i]
            cx = x + fm.horizontalAdvance(text[:i])
            w = fm.horizontalAdvance(ch)
            if ch.isdigit():
                self._digit_rects.append((QRectF(cx, y - fm.ascent(), w, fm.ascent()), 10 ** power))
                # dim the Hz digits so the kHz reading stands out
                p.setPen(bright if power >= 3 else TEXT_DIM)
                power += 1
            else:
                p.setPen(TEXT_DIM)
            p.drawText(QPointF(cx, y), ch)

    def _step_at(self, pos) -> int | None:
        for rect, step in self._digit_rects:
            if rect.adjusted(-2, -6, 2, 6).contains(pos):
                return step
        return None

    def wheelEvent(self, e) -> None:
        step = self._step_at(e.position()) or 100
        delta = 1 if e.angleDelta().y() > 0 else -1
        self.tuneRequested.emit(self.hz + delta * step)

    def mousePressEvent(self, e) -> None:
        pos = e.position()
        if "power" in self._buttons and self._buttons["power"].contains(pos):
            self.powerClicked.emit()
        elif "mute" in self._buttons and self._buttons["mute"].contains(pos):
            self.muteClicked.emit()
        else:
            self.activated.emit()

    def mouseDoubleClickEvent(self, e) -> None:
        if any(r.contains(e.position()) for r in self._buttons.values()):
            return self.mousePressEvent(e)     # fast double-click on a button = two clicks
        self._ask_frequency()

    def _ask_frequency(self) -> None:
        """Type a frequency in MHz (146.625, 438.5, 1296.5), starting from the VFO's own.
        (It used to ask in kHz limited to 30-60000, the IC-7760's range: on the IC-9700 it
        showed 60000.000 and refused every VHF/UHF frequency.)"""
        bands = ", ".join(f"{lo / 1e6:g}-{hi / 1e6:g}" for lo, hi in models.current().coverage)
        text = f"{self.hz / 1e6:.6f}".rstrip("0").rstrip(".") if self.hz else ""
        while True:
            s, ok = QInputDialog.getText(self, f"{self.label} frequency",
                                         f"Frequency in MHz ({bands}):", text=text)
            if not ok:
                return
            hz = parse_frequency(s)
            if hz is not None:
                self.tuneRequested.emit(hz)
                return
            text = s
            QMessageBox.warning(self, f"{self.label} frequency",
                                f"'{s}' isn't a frequency the {models.current().key} covers "
                                f"({bands} MHz).")


def parse_frequency(text: str) -> int | None:
    """MHz as typed (146.625, 438,5, 1296.500) -> Hz, or None if it isn't in the radio's
    coverage. A number too big to be MHz is taken as kHz (146625) or Hz (146625000)."""
    t = text.strip().lower().replace(",", ".").replace(" ", "")
    for unit in ("mhz", "khz", "hz"):
        if t.endswith(unit):
            t = t[: -len(unit)]
            break
    try:
        v = float(t)
    except ValueError:
        return None
    if v <= 0:
        return None
    hz = int(round(v * 1e6)) if v < 10_000 else int(round(v * 1e3)) if v < 10_000_000 else int(round(v))
    if any(lo <= hz <= hi for lo, hi in models.current().coverage):
        return hz
    return None


# ------------------------------------------------------------------ meters
class MeterBar(QWidget):
    """Horizontal bar meter for a raw 0-255 CI-V reading, with tick labels."""

    def __init__(self, name: str, ticks: list[tuple[int, str]], fmt, red_from: int = 255,
                 parent=None) -> None:
        super().__init__(parent)
        self.name, self.ticks, self.fmt, self.red_from = name, ticks, fmt, red_from
        self.raw = 0
        self.peak = 0.0
        self.setMinimumSize(160, 38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(310, 40)

    def set_raw(self, raw: int) -> None:
        self.raw = raw
        self.peak = max(raw, self.peak * 0.97)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        title = getattr(self, "title", self.name)
        p.setFont(mono_font(12, True))
        label_w = max(46, QFontMetricsF(p.font()).horizontalAdvance(title) + 10)
        bar = QRectF(label_w, 4, r.width() - label_w - 70, 12)
        p.setPen(TEXT)
        p.drawText(QRectF(0, 0, label_w, 20), Qt.AlignLeft | Qt.AlignVCenter, title)
        p.drawText(QRectF(bar.right() + 6, 0, 64, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   self.fmt(self.raw))
        p.setPen(Qt.NoPen)
        p.setBrush(RAISED)
        p.drawRoundedRect(bar, 3, 3)
        frac = min(self.raw / 255, 1.0)
        g = QLinearGradient(bar.left(), 0, bar.right(), 0)
        g.setColorAt(0, QColor("#22c55e"))
        g.setColorAt(max(0.0, min(1.0, self.red_from / 255 - 0.01)), QColor("#a3e635"))
        g.setColorAt(min(1.0, self.red_from / 255), QColor("#ef4444"))
        g.setColorAt(1, QColor("#ef4444"))
        p.setBrush(g)
        p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * frac, bar.height()), 3, 3)
        px = bar.left() + bar.width() * min(self.peak / 255, 1)
        p.setPen(QPen(BRIGHT, 2))
        p.drawLine(QPointF(px, bar.top()), QPointF(px, bar.bottom()))
        p.setFont(mono_font(10))
        p.setPen(TEXT_DIM)
        for raw, text in self.ticks:
            x = bar.left() + bar.width() * raw / 255
            p.drawLine(QPointF(x, bar.bottom() + 1), QPointF(x, bar.bottom() + 4))
            p.drawText(QRectF(x - 20, bar.bottom() + 4, 40, 14), Qt.AlignHCenter | Qt.AlignTop, text)


def _interp(raw, pts):
    """Piecewise-linear calibration: pts = [(raw, value), ...]."""
    return float(np.interp(raw, [a for a, _ in pts], [b for _, b in pts]))


# Calibration points follow the Icom CI-V reference tables (approximate).
S_TICKS = [(13, "1"), (40, "3"), (67, "5"), (93, "7"), (120, "9"), (161, "+20"), (201, "+40"), (241, "+60")]


def fmt_s(raw):
    if raw <= 120:
        return f"S{min(9, round(raw / 13.33))}"
    return f"S9+{round(_interp(raw, [(120, 0), (241, 60)]))}"


def s_dbm(raw: int, hz: int = 0) -> float:
    """S-meter reading in dBm: S9 = -73 dBm below 30 MHz (-93 dBm above), 6 dB per S-unit."""
    s9 = -93.0 if hz >= 30_000_000 else -73.0
    if raw <= 120:
        return s9 - (9 - raw / 13.33) * 6
    return s9 + _interp(raw, [(120, 0), (241, 60)])


# (name, ticks, value formatter, red zone starts at raw). IC-7760 is a 200 W radio.
METER_SPECS = [
    ("S", S_TICKS, fmt_s, 121),
    ("Po", [(0, "0"), (143, "100"), (213, "200")],
     lambda r: f"{_interp(r, [(0, 0), (143, 100), (213, 200), (255, 240)]):.0f} W", 255),
    ("SWR", [(0, "1"), (48, "1.5"), (80, "2"), (120, "3")],
     lambda r: f"{_interp(r, [(0, 1), (48, 1.5), (80, 2), (120, 3), (255, 9.9)]):.1f}", 80),
    ("ALC", [(0, "0"), (120, "zone")], lambda r: f"{r * 100 // 120}%", 121),
    ("COMP", [(0, "0"), (130, "15"), (241, "30dB")],
     lambda r: f"{_interp(r, [(0, 0), (241, 30)]):.0f} dB", 255),
    ("Vd", [(13, "10"), (241, "16V")],
     lambda r: f"{_interp(r, [(0, 0), (13, 10), (241, 16)]):.1f} V", 255),
    ("Id", [(97, "10"), (241, "25A")],
     lambda r: f"{_interp(r, [(0, 0), (97, 10), (146, 15), (241, 25)]):.1f} A", 255),
]


METER_TITLES = {"S": "Main - S", "S-SUB": "Sub - S"}


def _po_spec() -> tuple:
    """Power meter for the radio model: 200 W scale (IC-7760) or 100 W (IC-9700)."""
    from .. import models
    cal = list(models.current().po_meter)
    top = max(w for r, w in cal if r <= 213)
    ticks = [(0, "0")] + [(r, f"{w:g}") for r, w in cal if w in (top / 2, top)]
    return ("Po", ticks, lambda r: f"{_interp(r, cal):.0f} W", 255)


def show_tx_power(meter, on: bool) -> None:
    """Turn an S-meter into a TX power meter while transmitting, and back afterwards."""
    if on and getattr(meter, "_rx_spec", None) is None:
        meter._rx_spec = (meter.ticks, meter.fmt, meter.red_from, getattr(meter, "title", meter.name))
        _n, meter.ticks, meter.fmt, meter.red_from = _po_spec()
        meter.title = "TX power"
        meter.tx_power = True
    elif not on and getattr(meter, "_rx_spec", None) is not None:
        meter.ticks, meter.fmt, meter.red_from, meter.title = meter._rx_spec
        meter._rx_spec = None
        meter.tx_power = False
    else:
        return
    meter.set_raw(0)


def make_meters(kind: str = "bars") -> dict:
    """All meters, including one S-meter per receiver ('S' = MAIN, 'S-SUB' = SUB)."""
    cls = DialMeter if kind == "dials" else MeterBar
    specs = [_po_spec() if s[0] == "Po" else s for s in METER_SPECS]
    specs.insert(1, ("S-SUB",) + tuple(METER_SPECS[0][1:]))
    meters = {}
    for name, ticks, fmt, red in specs:
        m = cls(name, ticks, fmt, red_from=red)
        m.title = METER_TITLES.get(name, name)
        meters[name] = m
    return meters


class DialMeter(QWidget):
    """Needle gauge: arc scale with ticks and a red zone, a needle with gentle
    ballistics, the reading top-right (the S-meter also shows dBm)."""

    START, SWEEP = 150.0, -120.0          # degrees: arc from upper-left over to upper-right

    def __init__(self, name: str, ticks, fmt, red_from: int = 255, parent=None) -> None:
        super().__init__(parent)
        self.name, self.ticks, self.fmt, self.red_from = name, ticks, fmt, red_from
        self.raw = 0
        self.shown = 0.0                  # needle position (eases toward raw)
        self.freq_hz = 0                  # for the S-meter's dBm reference
        self.setMinimumSize(150, 96)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(152, 98)

    def set_raw(self, raw: int) -> None:
        self.raw = raw
        # fast attack, slower release - like a real meter movement
        k = 0.7 if raw > self.shown else 0.35
        self.shown += (raw - self.shown) * k
        self.update()

    def _pt(self, cx, cy, r, frac):
        a = math.radians(self.START + self.SWEEP * frac)
        return QPointF(cx + r * math.cos(a), cy - r * math.sin(a))

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        card = QRectF(2, 2, w - 4, h - 4)
        glass = QColor(PANEL); glass.setAlpha(170)
        p.setPen(QPen(BORDER, 1))
        p.setBrush(glass)
        p.drawRoundedRect(card, 8, 8)
        # title + value
        is_s = self.name in ("S", "S-SUB") and not getattr(self, "tx_power", False)
        p.setFont(mono_font(12, True))
        p.setPen(SUB_ACCENT if self.name == "S-SUB" else ACCENT)
        p.drawText(QRectF(10, 6, w / 2, 16), Qt.AlignLeft | Qt.AlignVCenter, getattr(self, "title", self.name))
        p.setPen(TEXT)
        val = self.fmt(self.raw)
        if is_s:
            val += f"  {s_dbm(self.raw, self.freq_hz):.0f} dBm"
        p.setFont(mono_font(11, True))
        p.drawText(QRectF(w / 3, 6, w * 2 / 3 - 10, 16), Qt.AlignRight | Qt.AlignVCenter, val)
        # arc: as large as the panel allows (S-meters live in their own resizable panels)
        cx, cy = w / 2, h - 12
        r = max(20.0, min(w * 0.42, h - 34))
        rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        red = min(1.0, self.red_from / 255)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(ACCENT, 3, Qt.SolidLine, Qt.FlatCap))
        p.drawArc(rect, int(self.START * 16), int(self.SWEEP * red * 16))
        if red < 1.0:
            p.setPen(QPen(QColor("#ef4444"), 3, Qt.SolidLine, Qt.FlatCap))
            p.drawArc(rect, int((self.START + self.SWEEP * red) * 16), int(self.SWEEP * (1 - red) * 16))
        # ticks + labels
        p.setFont(mono_font(9))
        for raw, text in self.ticks:
            f = raw / 255
            p.setPen(QPen(TEXT_DIM, 1))
            p.drawLine(self._pt(cx, cy, r - 1, f), self._pt(cx, cy, r - 6, f))
            lp = self._pt(cx, cy, r + 9, f)
            p.setPen(QColor("#f87171") if raw >= self.red_from else TEXT_DIM)
            p.drawText(QRectF(lp.x() - 16, lp.y() - 7, 32, 14), Qt.AlignCenter, text)
        # needle + hub
        tip = self._pt(cx, cy, r - 3, min(1.0, max(0.0, self.shown / 255)))
        p.setPen(QPen(BRIGHT, 2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(cx, cy), tip)
        p.setPen(Qt.NoPen)
        p.setBrush(PANEL)
        p.drawEllipse(QPointF(cx, cy), 7, 7)
        p.setBrush(ACCENT)
        p.drawEllipse(QPointF(cx, cy), 3, 3)


# ------------------------------------------------------------------ spectrum / waterfall
def _make_lut(stops) -> np.ndarray:
    x = np.linspace(0, 1, 256)
    rgb = [np.interp(x, [s[0] for s in stops], [s[1][c] for s in stops]) for c in range(3)]
    r, g, b = (np.asarray(c, dtype=np.uint32) for c in rgb)
    return (0xFF000000 | (r << 16) | (g << 8) | b).astype(np.uint32)


COLORMAPS = {
    "Classic": _make_lut([(0.0, (0, 0, 20)), (0.25, (0, 40, 160)), (0.45, (0, 170, 200)),
                          (0.6, (40, 200, 60)), (0.75, (240, 220, 0)), (0.9, (255, 90, 0)),
                          (1.0, (255, 255, 255))]),
    "Thermal": _make_lut([(0.0, (0, 0, 0)), (0.3, (90, 0, 110)), (0.55, (210, 40, 40)),
                          (0.8, (255, 170, 0)), (1.0, (255, 255, 220))]),
    "Ocean": _make_lut([(0.0, (2, 6, 23)), (0.4, (8, 60, 120)), (0.7, (30, 170, 200)),
                        (1.0, (230, 255, 255))]),
    "Green": _make_lut([(0.0, (0, 8, 0)), (0.5, (0, 140, 40)), (0.85, (140, 255, 120)),
                        (1.0, (240, 255, 230))]),
    "Grey": _make_lut([(0.0, (0, 0, 0)), (1.0, (255, 255, 255))]),
}
LUT = COLORMAPS["Classic"]
AVERAGING = {"Off": 0.0, "Low": 0.5, "Medium": 0.75, "High": 0.9}


class StationClock(QWidget):
    """Large LOCAL and UTC clocks for the top of the window, plus a DEMO badge.
    Uses the NTP-corrected clock (the same one FT8/FT4 timing uses)."""

    UTC_COLOR = SUB_ACCENT

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        self.demo = False
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFixedHeight(46)
        self.setToolTip("Local time and UTC (NTP-corrected when Digital > clock sync has run)")
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._timer.start(250)          # several ticks a second so the seconds never skip
        self._sync_width()

    def set_demo(self, on: bool) -> None:
        self.demo = on
        self._sync_width()
        self.update()

    def _sync_width(self) -> None:
        big = QFontMetricsF(mono_font(26, True)).horizontalAdvance("00:00:00")
        self._block = big + 24
        self._badge = QFontMetricsF(mono_font(15, True)).horizontalAdvance("DEMO") + 22 if self.demo else 0
        self.setFixedWidth(int(self._badge + 2 * self._block + 30))

    @staticmethod
    def times():
        from datetime import datetime, timezone
        from ..digital.timesync import CLOCK
        t = CLOCK.now()
        return datetime.fromtimestamp(t), datetime.fromtimestamp(t, timezone.utc)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        x = 4.0
        if self.demo:
            r = QRectF(x, 9, self._badge - 10, h - 18)
            p.setBrush(QColor("#ea580c")); p.setPen(Qt.NoPen)
            p.drawRoundedRect(r, 5, 5)
            p.setPen(QColor("#ffffff")); p.setFont(mono_font(15, True))
            p.drawText(r, Qt.AlignCenter, "DEMO")
            x += self._badge
        local, utc = self.times()
        for label, t, color in (("LOCAL", local, TEXT), ("UTC", utc, self.UTC_COLOR)):
            r = QRectF(x, 1, self._block, h - 2)
            p.setBrush(_alpha(PANEL, 220)); p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 90), 1))
            p.drawRoundedRect(r, 5, 5)
            p.setFont(mono_font(9, True)); p.setPen(color)
            p.drawText(r.adjusted(8, 2, -8, 0), Qt.AlignLeft | Qt.AlignTop, label)
            p.setPen(TEXT_DIM)
            p.drawText(r.adjusted(8, 2, -8, 0), Qt.AlignRight | Qt.AlignTop, t.strftime("%a %d %b"))
            p.setFont(mono_font(26, True)); p.setPen(color)
            p.drawText(r.adjusted(0, 10, 0, 0), Qt.AlignHCenter | Qt.AlignVCenter, t.strftime("%H:%M:%S"))
            x += self._block + 10


def grid_to_latlon(grid: str) -> tuple[float, float] | None:
    """Centre of a 4- or 6-character Maidenhead locator, as (latitude, longitude)."""
    g = grid.strip().upper()
    if len(g) not in (4, 6) or not (g[0:2].isalpha() and g[2:4].isdigit()) \
            or not ("A" <= g[0] <= "R" and "A" <= g[1] <= "R"):
        return None
    lon = (ord(g[0]) - 65) * 20 - 180 + int(g[2]) * 2
    lat = (ord(g[1]) - 65) * 10 - 90 + int(g[3])
    if len(g) == 6:
        if not ("A" <= g[4] <= "X" and "A" <= g[5] <= "X"):
            return None
        lon += (ord(g[4]) - 65) * 5 / 60 + 2.5 / 60
        lat += (ord(g[5]) - 65) * 2.5 / 60 + 1.25 / 60
    else:
        lon += 1.0
        lat += 0.5
    return lat, lon


def latlon_text(lat: float, lon: float) -> str:
    return f"{abs(lat):.2f}°{'N' if lat >= 0 else 'S'} {abs(lon):.2f}°{'E' if lon >= 0 else 'W'}"


class StationBanner(QWidget):
    """The station's callsign, name, grid locator and QTH across the top of the window.
    get_station() returns the details (see digital_panels.station); clicking opens the
    Station details dialog. Re-reads every few seconds, so details entered in the other
    program appear here too."""

    clicked = Signal()

    def __init__(self, get_station, parent=None) -> None:
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        self.get_station = get_station
        self.st: dict = {}
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(46)                 # the same height as the clocks beside it
        self.setMinimumWidth(160)
        self.setCursor(Qt.PointingHandCursor)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(3000)
        self.refresh()

    def refresh(self) -> None:
        st = {k: (self.get_station().get(k) or "").strip() for k in ("call", "name", "grid", "qth")}
        if st == self.st:
            return
        self.st = st
        tip = ["Click to change the station details (shared by IC7760 Control and IC-9700 Control)"]
        ll = grid_to_latlon(st["grid"]) if st["grid"] else None
        if ll:
            tip.insert(0, f"{st['grid']}: {latlon_text(*ll)} (centre of the square)")
        self.setToolTip("\n".join(tip))
        self.update()

    def parts(self) -> list[tuple[str, str]]:
        """(kind, text) pieces drawn after the callsign."""
        st = self.st
        out = []
        if st.get("name"):
            out.append(("name", st["name"]))
        if st.get("grid"):
            out.append(("grid", st["grid"]))
        if st.get("qth"):
            out.append(("qth", st["qth"]))
        return out

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        r = QRectF(2, 2, self.width() - 4, h - 4)
        p.setBrush(_alpha(PANEL, 220))
        p.setPen(QPen(_alpha(ACCENT, 90), 1))
        p.drawRoundedRect(r, 5, 5)
        x = 14.0
        call = self.st.get("call", "")
        if not call:
            p.setFont(mono_font(13)); p.setPen(TEXT_DIM)
            p.drawText(QRectF(x, 0, self.width() - x - 10, h), Qt.AlignVCenter | Qt.AlignLeft,
                       "Click to enter your callsign, name, grid locator and QTH")
            return
        f = mono_font(24, True)
        p.setFont(f); p.setPen(ACCENT)
        p.drawText(QRectF(x, 0, 1000, h), Qt.AlignVCenter | Qt.AlignLeft, call)
        x += QFontMetricsF(f).horizontalAdvance(call) + 18
        for kind, text in self.parts():
            if x > self.width() - 40:
                break
            p.setPen(TEXT_DIM); p.setFont(mono_font(11, True))
            label = {"name": "", "grid": "GRID", "qth": "QTH"}[kind]
            if label:
                p.drawText(QRectF(x, 0, 60, h), Qt.AlignVCenter | Qt.AlignLeft, label)
                x += QFontMetricsF(mono_font(11, True)).horizontalAdvance(label) + 6
            tf = mono_font(17, kind != "qth")
            p.setFont(tf); p.setPen(SUB_ACCENT if kind == "grid" else TEXT)
            avail = self.width() - x - 12
            shown = QFontMetricsF(tf).elidedText(text, Qt.ElideRight, avail)
            p.drawText(QRectF(x, 0, avail, h), Qt.AlignVCenter | Qt.AlignLeft, shown)
            x += QFontMetricsF(tf).horizontalAdvance(shown) + 22


def _nice_step(span: float, target: int = 8) -> float:
    """Round label step (1/2/2.5/5 x 10^n Hz) giving at most `target` divisions across span."""
    if span <= 0:
        return 0.0
    mag = 10 ** math.floor(math.log10(span))
    for m in (0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10):
        if span / (m * mag) <= target:
            return m * mag
    return 10 * mag


def _fmt_khz(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".")


def scope_axis(lo: int, hi: int, center: bool):
    """Grid and labels laid out like the IC-7760 scope.

    Returns (grid_hz, labels, left_text, right_text): labels are (hz, text) along the bottom.
    Fixed: absolute MHz (14.05, 14.10 ...) with the band edges (14.000 / 14.350) in the corners.
    Centre: kHz offset from the middle (-40 ... 0 ... +40) with the span edges (-50k / +50k)."""
    span = hi - lo
    if span <= 0:
        return [], [], "", ""
    step = _nice_step(span, 10 if center else 8)
    grid = step / 2 if span / (step / 2) <= 16 else step
    mid = (lo + hi) / 2
    origin = mid if center else 0.0

    def ticks(s: float) -> list[float]:
        k0 = math.ceil((lo - origin) / s - 1e-9)
        k1 = math.floor((hi - origin) / s + 1e-9)
        return [origin + k * s for k in range(k0, k1 + 1)]

    grid_hz = [f for f in ticks(grid) if lo < f < hi]
    labels = []
    if center:
        for f in ticks(step):
            if lo < f < hi:
                off = (f - mid) / 1000
                labels.append((f, "0" if abs(off) < 1e-6 else f"{off:+g}"))
        half = span / 2000
        left, right = f"-{_fmt_khz(half)}k", f"+{_fmt_khz(half)}k"
    else:
        dec = 2
        while dec < 6 and abs(round(step / 10 ** (6 - dec)) * 10 ** (6 - dec) - step) > 1e-6:
            dec += 1
        for f in ticks(step):
            if lo < f < hi:
                labels.append((f, f"{f / 1e6:.{dec}f}"))
        edge_dec = max(3, dec)
        left, right = f"{lo / 1e6:.{edge_dec}f}", f"{hi / 1e6:.{edge_dec}f}"
    return grid_hz, labels, left, right


class SpectrumWaterfall(QWidget):
    """Spectrum trace on top, scrolling waterfall below. Click/scroll to tune."""

    tuneRequested = Signal(int)

    def __init__(self, title: str, color: QColor, history: int = 300, parent=None) -> None:
        super().__init__(parent)
        self.title, self.color, self.history = title, color, history
        self.lo = self.hi = 0
        self.center = False   # scope in centre mode: axis shows kHz offsets, not absolute MHz
        self.rx_freq = 0
        self.trace: np.ndarray | None = None
        self.avg: np.ndarray | None = None
        self.wf: np.ndarray | None = None
        from .. import models
        self.ref = models.current().scope_amp_max   # full scale: IC-7760 sends 0-200, IC-9700 0-160
        self.floor = 0      # amplitude shown as black / bottom of the trace
        self.idle_text = ""   # shown while there is no sweep (see clear())
        self.lut = COLORMAPS["Classic"]
        self.smoothing = AVERAGING["Low"]   # spectrum trace averaging (waterfall stays raw)
        self.tune_step = 100
        self.passband: tuple[int, int] | None = None
        self.setMinimumSize(200, 110)
        self.setMouseTracking(True)
        # paints every pixel itself: lets Qt skip repainting the window map behind it
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        from .background import background
        background().changed.connect(self.update)
        self._hover_x: float | None = None

    def set_rx_freq(self, hz: int) -> None:
        self.rx_freq = hz; self.update()

    def clear(self, text: str = "") -> None:
        """Forget the sweep and show a message instead (e.g. a radio with one scope)."""
        self.avg = self.wf = self.trace = None
        self.idle_text = text
        self.update()

    def set_passband(self, lo_off: int, hi_off: int) -> None:
        """Receive passband relative to the dial frequency, in Hz (e.g. USB 2.4k: 100..2500)."""
        self.passband = (lo_off, hi_off); self.update()

    def push(self, lo: int, hi: int, data: np.ndarray, center: bool = False) -> None:
        self.lo, self.hi, self.center = lo, hi, center
        d = data.astype(np.float32)
        if self.avg is None or self.avg.shape != d.shape:
            self.avg = d
            self.wf = np.zeros((self.history, d.size), dtype=np.uint8)
        else:
            a = self.smoothing
            self.avg = self.avg * a + d * (1 - a)
        self.trace = d
        scaled = np.clip((d - self.floor) / max(1, self.ref - self.floor) * 255, 0, 255).astype(np.uint8)
        self.wf = np.roll(self.wf, 1, axis=0)
        self.wf[0] = scaled
        self.update()

    def _x_to_hz(self, x: float) -> int:
        if self.hi <= self.lo:
            return 0
        return int(self.lo + (self.hi - self.lo) * x / max(1, self.width()))

    def _hz_to_x(self, hz: int) -> float:
        if self.hi <= self.lo:
            return -1
        return (hz - self.lo) / (self.hi - self.lo) * self.width()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        sh = int(h * 0.42)
        p.fillRect(0, 0, w, h, SCOPE_BG)
        # spectrum area: continue the window's map behind the trace (waterfall stays plain)
        from .background import background
        bg = background()
        if bg.in_spectrum:
            p.save()
            p.setClipRect(0, 0, w, sh)
            bg.paint_window_aligned(p, self, ACCENT)
            p.restore()
        if self.avg is None and self.idle_text:
            p.setPen(TEXT_DIM)
            p.setFont(mono_font(11))
            p.drawText(QRectF(self.rect()).adjusted(20, 0, -20, 0), Qt.AlignCenter | Qt.TextWordWrap,
                       self.idle_text)
            return

        # grid + frequency axis, laid out like the radio's own scope
        p.setFont(mono_font(10))
        grid_hz, labels, left_txt, right_txt = scope_axis(self.lo, self.hi, self.center)
        for f in grid_hz:
            x = self._hz_to_x(f)
            p.setPen(GRID)
            p.drawLine(QPointF(x, 0), QPointF(x, sh))
        if self.center and self.hi > self.lo:      # brighter centre line, as on the radio
            p.setPen(QPen(_alpha(TEXT_DIM, 120), 1))
            p.drawLine(QPointF(w / 2, 0), QPointF(w / 2, sh))
        fm = QFontMetricsF(p.font())
        p.setPen(TEXT_DIM)
        for f, text in labels:
            x = self._hz_to_x(f)
            tw = fm.horizontalAdvance(text)
            if x - tw / 2 < 2 or x + tw / 2 > w - 2:
                continue
            p.drawText(QRectF(x - tw / 2 - 2, sh - 14, tw + 4, 12), Qt.AlignCenter, text)
        if left_txt:
            p.setPen(TEXT)
            p.drawText(QRectF(8, 18, w / 2 - 8, 14), Qt.AlignLeft | Qt.AlignVCenter, left_txt)
            p.drawText(QRectF(w / 2, 18, w / 2 - 8, 14), Qt.AlignRight | Qt.AlignVCenter, right_txt)
        for j in range(1, 4):
            p.setPen(GRID)
            p.drawLine(QPointF(0, sh * j / 4), QPointF(w, sh * j / 4))

        # trace
        if self.avg is not None and self.avg.size > 1:
            xs = np.linspace(0, w, self.avg.size)
            ys = sh - np.clip((self.avg - self.floor) / max(1, self.ref - self.floor), 0, 1) * (sh - 16)
            path = QPainterPath(QPointF(0, sh))
            for x, y in zip(xs, ys):
                path.lineTo(float(x), float(y))
            path.lineTo(w, sh)
            fill = QLinearGradient(0, 0, 0, sh)
            c = QColor(self.color); c.setAlpha(140); fill.setColorAt(0, c)
            c2 = QColor(self.color); c2.setAlpha(20); fill.setColorAt(1, c2)
            p.setRenderHint(QPainter.Antialiasing)
            p.fillPath(path, fill)
            p.setPen(QPen(self.color.lighter(140), 1.2))
            p.drawPath(path)
            p.setRenderHint(QPainter.Antialiasing, False)

        # waterfall
        if self.wf is not None:
            rgb = self.lut[self.wf]
            img = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.shape[1] * 4, QImage.Format_RGB32).copy()
            p.drawImage(QRectF(0, sh, w, h - sh), img)
        p.setPen(QPen(BORDER, 1))
        p.drawLine(0, sh, w, sh)

        # receive passband: shaded on the spectrum, edge lines through the waterfall
        if self.passband and self.hi > self.lo and self.rx_freq:
            x1 = self._hz_to_x(self.rx_freq + self.passband[0])
            x2 = self._hz_to_x(self.rx_freq + self.passband[1])
            if x2 - x1 < 2:                       # keep narrow CW filters visible at wide spans
                mid = (x1 + x2) / 2; x1, x2 = mid - 1, mid + 1
            band = QColor(self.color); band.setAlpha(45)
            p.fillRect(QRectF(x1, 0, x2 - x1, sh), band)
            edge = QColor(self.color); edge.setAlpha(110)
            p.setPen(QPen(edge, 1, Qt.DashLine))
            p.drawLine(QPointF(x1, 0), QPointF(x1, h))
            p.drawLine(QPointF(x2, 0), QPointF(x2, h))

        # receive marker
        x = self._hz_to_x(self.rx_freq)
        if 0 <= x <= w:
            p.setPen(QPen(QColor(239, 68, 68, 200), 1))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
        if self._hover_x is not None and self.hi > self.lo:
            p.setPen(QPen(_alpha(TEXT, 110), 1, Qt.DashLine))
            p.drawLine(QPointF(self._hover_x, 0), QPointF(self._hover_x, h))
            p.setPen(BRIGHT)
            hz = self._x_to_hz(self._hover_x)
            txt = f"{hz / 1000:.2f}"
            if self.center:
                txt += f"  ({(hz - (self.lo + self.hi) / 2) / 1000:+.1f}k)"
            tw = QFontMetricsF(p.font()).horizontalAdvance(txt)
            p.drawText(QPointF(min(self._hover_x + 4, w - tw - 4), 44), txt)

        p.setFont(mono_font(12, True))
        p.setPen(self.color)
        span = (self.hi - self.lo) / 1000 if self.hi > self.lo else 0
        p.drawText(QPointF(8, 14), f"{self.title}   span {span:g} kHz")
        if self.hi > self.lo:
            tag = "CENTER" if self.center else "FIX"
            p.setFont(mono_font(10, True))
            tw = QFontMetricsF(p.font()).horizontalAdvance(tag) + 10
            r = QRectF(w - tw - 8, 3, tw, 14)
            p.fillRect(r, QColor(37, 99, 235, 200))
            p.setPen(QColor("#f8fafc"))
            p.drawText(r, Qt.AlignCenter, tag)

    def mouseMoveEvent(self, e) -> None:
        self._hover_x = e.position().x(); self.update()

    def leaveEvent(self, _e) -> None:
        self._hover_x = None; self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.hi > self.lo:
            hz = self._x_to_hz(e.position().x())
            self.tuneRequested.emit(int(round(hz / self.tune_step) * self.tune_step))

    def wheelEvent(self, e) -> None:
        if self.rx_freq:
            delta = 1 if e.angleDelta().y() > 0 else -1
            self.tuneRequested.emit(self.rx_freq + delta * self.tune_step)
