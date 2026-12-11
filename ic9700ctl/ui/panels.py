# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Dockable panels: scope with toolbar, per-receiver control strip, network diagnostics."""
from __future__ import annotations

import time

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QSlider, QVBoxLayout, QWidget)

from .. import bandplan, civ, models
from ..radio import RadioController
from .flow import FlowLayout
from .widgets import AVERAGING, COLORMAPS, SpectrumWaterfall


def _quiet(widget, fn):
    """Update a control from the radio without echoing the change back to the radio."""
    widget.blockSignals(True)
    try:
        fn()
    finally:
        widget.blockSignals(False)


def _combo(items: dict) -> QComboBox:
    c = QComboBox()
    for value, label in items.items():
        c.addItem(label, value)
    return c


def _slider(lo: int, hi: int, width: int = 90, tip: str = "") -> QSlider:
    s = QSlider(Qt.Horizontal)
    s.setRange(lo, hi)
    s.setMinimumWidth(width)
    if tip:
        s.setToolTip(tip)
    return s


def _pair(label: str, widget: QWidget) -> QWidget:
    """Label + control kept together when a toolbar wraps."""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(4)
    h.addWidget(QLabel(label))
    h.addWidget(widget)
    return w


def _toggle(text: str, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setCheckable(True)
    if tip:
        b.setToolTip(tip)
    return b


# ===================================================================== scope
class ScopePanel(QWidget):
    """Spectrum/waterfall plus its own toolbar. Radio-side settings (mode, span,
    ref, speed, hold) are sent to the radio; display settings (averaging, colours,
    floor, range) are local and remembered per receiver."""

    def __init__(self, rx: int, title: str, color: QColor, radio: RadioController) -> None:
        super().__init__()
        self.rx, self.radio = rx, radio
        self._settings_rx = rx      # display settings stay with the panel, whichever band it shows
        self.settings = QSettings()
        self.view = SpectrumWaterfall(title, color)

        self.mode = _combo(models.current().scope_modes)
        self.mode.setToolTip("Center: follows the dial. Fixed: fixed band edges. Scroll-C: scrolls at the edges.")
        self.span = QComboBox()
        for s in civ.SCOPE_SPANS_HZ:
            self.span.addItem(f"±{s / 1000:g}k", s)
        self.span.setCurrentIndex(4)
        self.edge = _combo({i: f"Edge {i}" for i in range(1, 5)})
        self.edge.setToolTip("Fixed-mode edge set (edges are configured on the radio)")
        self.ref = QDoubleSpinBox()
        self.ref.setRange(-20, 20); self.ref.setSingleStep(0.5); self.ref.setDecimals(1)
        self.ref.setSuffix(" dB"); self.ref.setToolTip("Scope reference level on the radio")
        self.ref.setKeyboardTracking(False)
        self.speed = _combo(civ.SCOPE_SPEEDS)
        self.hold = _toggle("Hold", "Freeze the radio's scope sweep")
        self.avg = _combo({k: k for k in AVERAGING})
        self.avg.setToolTip("Spectrum trace averaging (display only)")
        self.colors = _combo({k: k for k in COLORMAPS})
        self.floor = _slider(0, 150, 70, "Waterfall floor: raise until background noise goes dark")
        self.range = _slider(20, 200, 70, "Waterfall range: lower for more contrast on weak signals")

        # toolbar wraps onto more rows as the panel narrows (radio settings first, then display)
        bar = QWidget()
        flow = FlowLayout(bar, margin=3, hspacing=4, vspacing=3)
        for w in (self.mode, self.span, self.edge, _pair("Ref", self.ref), self.speed, self.hold,
                  _pair("Avg", self.avg), self.colors, _pair("Floor", self.floor),
                  _pair("Range", self.range)):
            flow.addWidget(w)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(bar)
        lay.addWidget(self.view, 1)

        # local display settings
        k = f"scope{rx}/"
        self.avg.setCurrentText(self.settings.value(k + "avg", "Low"))
        self.colors.setCurrentText(self.settings.value(k + "colors", "Classic"))
        self.floor.setValue(int(self.settings.value(k + "floor", 0)))
        self.range.setValue(int(self.settings.value(k + "range", models.current().scope_amp_max)))
        for w in (self.avg, self.colors):
            w.currentIndexChanged.connect(self._apply_display)
        for w in (self.floor, self.range):
            w.valueChanged.connect(self._apply_display)
        self._apply_display()

        # radio settings
        self.mode.currentIndexChanged.connect(self._mode_changed)
        # self.rx, not rx: on a one-scope radio (IC-9700) the panel follows the selected band
        self.span.currentIndexChanged.connect(lambda _i: radio.set_scope(self.rx, "span", self.span.currentData()))
        self.edge.currentIndexChanged.connect(lambda _i: radio.set_scope(self.rx, "edge", self.edge.currentData()))
        self.ref.valueChanged.connect(lambda v: radio.set_scope(self.rx, "ref", v))
        self.speed.currentIndexChanged.connect(lambda _i: radio.set_scope(self.rx, "speed", self.speed.currentData()))
        self.hold.toggled.connect(lambda on: radio.set_scope(self.rx, "hold", on))
        radio.scopeSettingChanged.connect(self._from_radio)
        self._update_mode_widgets()

    def set_receiver(self, rx: int, title: str, color: QColor) -> None:
        """One-scope radios: point this panel at the other band (its sweep starts afresh)."""
        if rx == self.rx:
            return
        self.rx = rx
        self.view.title, self.view.color = title, color
        self.view.clear()
        self.radio.read_scope_settings()   # that band's span, ref, speed... into the toolbar

    def _apply_display(self, *_a) -> None:
        v = self.view
        v.smoothing = AVERAGING[self.avg.currentText()]
        v.lut = COLORMAPS[self.colors.currentText()]
        v.floor = self.floor.value()
        v.ref = v.floor + self.range.value()
        v.update()
        k = f"scope{self._settings_rx}/"
        for name, val in (("avg", self.avg.currentText()), ("colors", self.colors.currentText()),
                          ("floor", self.floor.value()), ("range", self.range.value())):
            self.settings.setValue(k + name, val)

    def _mode_changed(self, _i) -> None:
        self.radio.set_scope(self.rx, "mode", self.mode.currentData())
        self._update_mode_widgets()

    def _update_mode_widgets(self) -> None:
        fixed = self.mode.currentData() == 1
        self.span.setVisible(not fixed)
        self.edge.setVisible(fixed)

    def _from_radio(self, rx: int, name: str, value) -> None:
        if rx != self.rx:
            return
        if name == "mode" and self.mode.findData(value) >= 0:
            _quiet(self.mode, lambda: self.mode.setCurrentIndex(self.mode.findData(value)))
            self._update_mode_widgets()
        elif name == "span" and self.span.findData(value) >= 0:
            _quiet(self.span, lambda: self.span.setCurrentIndex(self.span.findData(value)))
        elif name == "ref":
            _quiet(self.ref, lambda: self.ref.setValue(value))
        elif name == "speed" and self.speed.findData(value) >= 0:
            _quiet(self.speed, lambda: self.speed.setCurrentIndex(self.speed.findData(value)))
        elif name == "hold":
            _quiet(self.hold, lambda: self.hold.setChecked(bool(value)))


# ===================================================================== VFO + own mode buttons
_MODEBAR_STYLE = """
QPushButton { padding: 2px 6px; font-size: 11px; min-height: 18px; }
"""


class BandBar(QWidget):
    """Band buttons (wrapping). The button for the band the receiver is in stays lit."""
    bandClicked = Signal(str)

    def __init__(self, compact: bool = False, tip_suffix: str = "") -> None:
        super().__init__()
        if compact:
            self.setStyleSheet(_MODEBAR_STYLE)
        flow = FlowLayout(self, margin=2 if compact else 6, hspacing=3 if compact else 6,
                          vspacing=3 if compact else 6)
        self.buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for name in bandplan.band_names():
            b = QPushButton(name)
            b.setCheckable(True)
            if not compact:
                b.setMinimumWidth(44)            # "70cm" / "23cm" need a little more
            label = name if name.endswith("m") else f"{name} m"      # "20 m", "2m", "70cm"
            b.setToolTip(f"{label}{tip_suffix} - returns to the last frequency used on that band")
            b.clicked.connect(lambda _=False, n=name: self.bandClicked.emit(n))
            group.addButton(b)
            flow.addWidget(b)
            self.buttons[name] = b
        self._group = group

    def show_freq(self, hz: int) -> None:
        band = bandplan.band_of(hz)
        if band in self.buttons:
            b = self.buttons[band]
            _quiet(b, lambda: b.setChecked(True))
        else:                                    # outside the amateur bands: none lit
            self._group.setExclusive(False)
            for b in self.buttons.values():
                _quiet(b, lambda b=b: b.setChecked(False))
            self._group.setExclusive(True)


class VfoPanel(QWidget):
    """A frequency display with that receiver's own band buttons and mode / DATA /
    filter buttons underneath, like each receiver on the radio. Either row can be
    hidden (View > Band buttons, View > Mode buttons)."""
    bandClicked = Signal(int, str)        # receiver, band

    def __init__(self, rx: int, display: QWidget, radio: RadioController) -> None:
        super().__init__()
        self.rx, self.display, self.radio = rx, display, radio
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        lay.addWidget(display, 1)
        self.bands = BandBar(compact=True, tip_suffix=f" on {'SUB' if rx else 'MAIN'}")
        self.bands.bandClicked.connect(lambda name: self.bandClicked.emit(rx, name))
        lay.addWidget(self.bands)
        radio.freqChanged.connect(lambda r, hz: self.bands.show_freq(hz) if r == rx else None)
        bandplan.region().changed.connect(lambda _r: self.bands.show_freq(radio.freq[rx]))
        self.bar = QWidget()
        self.bar.setStyleSheet(_MODEBAR_STYLE)
        flow = FlowLayout(self.bar, margin=2, hspacing=3, vspacing=3)
        self.mode_btns: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for m in models.current().modes:
            b = QPushButton(m); b.setCheckable(True)
            b.setToolTip(f"{m} on {'SUB' if rx else 'MAIN'}")
            b.clicked.connect(lambda _=False, m=m: radio.set_mode(rx, m))
            group.addButton(b); flow.addWidget(b); self.mode_btns[m] = b
        self.data_btn = QPushButton("DATA"); self.data_btn.setCheckable(True)
        self.data_btn.clicked.connect(lambda on: radio.set_mode(rx, radio.mode[rx] or "USB", data=on))
        flow.addWidget(self.data_btn)
        fgroup = QButtonGroup(self)
        self.fil_btns = []
        for i in (1, 2, 3):
            b = QPushButton(f"FIL{i}"); b.setCheckable(True)
            b.clicked.connect(lambda _=False, i=i: radio.set_mode(rx, radio.mode[rx] or "USB", i))
            fgroup.addButton(b); flow.addWidget(b); self.fil_btns.append(b)
        lay.addWidget(self.bar)
        radio.modeChanged.connect(self._from_radio)

    def set_bar_visible(self, on: bool) -> None:
        self.bar.setVisible(on)

    def set_bands_visible(self, on: bool) -> None:
        self.bands.setVisible(on)

    def _from_radio(self, rx: int, mode: str, filt: int, data: bool) -> None:
        if rx != self.rx:
            return
        if mode in self.mode_btns:
            _quiet(self.mode_btns[mode], lambda: self.mode_btns[mode].setChecked(True))
        if 1 <= filt <= 3:
            b = self.fil_btns[filt - 1]
            _quiet(b, lambda: b.setChecked(True))
        _quiet(self.data_btn, lambda: self.data_btn.setChecked(data))
        self.data_btn.setEnabled(mode in ("LSB", "USB", "AM", "FM"))


# ===================================================================== receiver strip
class ReceiverStrip(QWidget):
    """Receive controls for one receiver (MAIN or SUB), addressed with the 29 prefix."""

    def __init__(self, rx: int, radio: RadioController) -> None:
        super().__init__()
        self.rx, self.radio = rx, radio
        self.ctl: dict[str, QWidget] = {}
        # controls flow left-to-right and wrap, so the strip fits a wide bottom row or a
        # narrow side column; each label stays with its control
        flow = FlowLayout(self, margin=6, hspacing=10, vspacing=6)
        from .radio_mem_panel import VfoMemBar
        self.vfo_mem = VfoMemBar(rx, radio)        # VFO / memory mode for this receiver's band
        flow.addWidget(self.vfo_mem)
        from .radio_mem_panel import ScanBar
        self.scan_bar = ScanBar(rx, radio)         # scans on this receiver's band
        flow.addWidget(self.scan_bar)

        def add_combo(name, items, label):
            c = _combo(items)
            c.currentIndexChanged.connect(lambda _i, n=name, c=c: radio.set_rx(rx, n, c.currentData()))
            self.ctl[name] = c
            flow.addWidget(_pair(label, c))

        def add_slider(name, label, tip="", center=False, toggle=None):
            s = _slider(0, 255, 80, tip)
            s.valueChanged.connect(lambda v, n=name: radio.set_rx(rx, n, v))
            if center:
                s.setValue(128)
            self.ctl[name] = s
            if toggle is not None:               # on/off button + its level slider together
                tname, text, ttip = toggle
                b = _toggle(text, ttip)
                b.toggled.connect(lambda on, n=tname: radio.set_rx(rx, n, 1 if on else 0))
                self.ctl[tname] = b
                box = QWidget(); h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(b); h.addWidget(s)
                flow.addWidget(box)
            else:
                flow.addWidget(_pair(label, s))

        add_slider("AF", "AF")
        add_slider("RF", "RF")
        add_slider("SQL", "SQL")
        add_combo("AGC", {1: "Fast", 2: "Mid", 3: "Slow"}, "AGC")
        add_combo("PREAMP", models.current().preamp, "Preamp")
        add_combo("ATT", models.current().att, "ATT")
        self.width = _slider(0, 40, 110, "IF filter width")
        self.width_lbl = QLabel("—")
        self.width_lbl.setMinimumWidth(56)
        self.width.valueChanged.connect(self._width_moved)
        wbox = QWidget(); h = QHBoxLayout(wbox); h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(QLabel("Width")); h.addWidget(self.width); h.addWidget(self.width_lbl)
        flow.addWidget(wbox)
        add_slider("PBT_IN", "PBT in", "Twin PBT inner (centre = 128)", center=True)
        add_slider("PBT_OUT", "PBT out", "Twin PBT outer (centre = 128)", center=True)
        clr = QPushButton("PBT clear")
        clr.clicked.connect(self._pbt_clear)
        flow.addWidget(clr)
        add_slider("NB_LVL", "", "Noise blanker level", toggle=("NB", "NB", "Noise blanker"))
        add_slider("NR_LVL", "", "Noise reduction level", toggle=("NR", "NR", "Noise reduction"))
        anf = _toggle("ANF", "Auto notch")
        anf.toggled.connect(lambda on: radio.set_rx(rx, "ANF", 1 if on else 0))
        self.ctl["ANF"] = anf
        flow.addWidget(anf)
        add_slider("NOTCH_POS", "", "Manual notch position", toggle=("MNF", "MNF", "Manual notch"))

        radio.rxFuncChanged.connect(self._from_radio)
        radio.filterWidthChanged.connect(self._width_from_radio)
        radio.modeChanged.connect(self._mode_from_radio)

    def _pbt_clear(self) -> None:
        for n in ("PBT_IN", "PBT_OUT"):
            self.ctl[n].setValue(128)

    def _width_moved(self, idx: int) -> None:
        hz = civ.filter_width_hz(self.radio.mode[self.rx], idx)
        self.width_lbl.setText(f"{hz} Hz" if hz else "—")
        self.radio.set_rx(self.rx, "WIDTH", idx)

    def _width_from_radio(self, rx: int, hz: int) -> None:
        if rx == self.rx:
            idx = civ.filter_width_index(self.radio.mode[rx], hz)
            _quiet(self.width, lambda: self.width.setValue(idx))
            self.width_lbl.setText(f"{hz} Hz")

    def _mode_from_radio(self, rx: int, mode: str, _filt: int, _data: bool) -> None:
        if rx == self.rx:
            fm = mode == "FM"
            self.width.setEnabled(not fm)
            _quiet(self.width, lambda: self.width.setMaximum(49 if mode == "AM" else 40))
            if fm:
                self.width_lbl.setText("fixed")

    def _from_radio(self, rx: int, name: str, value: int) -> None:
        if rx != self.rx or name not in self.ctl:
            return
        w = self.ctl[name]
        if isinstance(w, QSlider):
            if not w.isSliderDown():
                _quiet(w, lambda: w.setValue(value))
        elif isinstance(w, QComboBox):
            i = w.findData(value)
            if i >= 0:
                _quiet(w, lambda: w.setCurrentIndex(i))
        elif isinstance(w, QPushButton):
            _quiet(w, lambda: w.setChecked(bool(value)))


# ===================================================================== diagnostics
class DiagnosticsPanel(QWidget):
    """Live link health: command round-trip, timeouts, LAN packet loss, scope sweeps."""

    ROWS = [("link", "Connection"), ("rtt", "Command round-trip"), ("cmds", "Commands / s"),
            ("queue", "Queue depth"), ("timeouts", "Timeouts"), ("stale", "Stale replies dropped"),
            ("ng", "Rejected by radio (NG)"), ("coalesced", "Merged commands"),
            ("sweeps", "Scope sweeps / s"), ("sweep_bad", "Sweeps dropped / bad"),
            ("lan", "LAN packets"), ("lan_loss", "LAN lost / dup / late")]

    def __init__(self, radio: RadioController) -> None:
        super().__init__()
        self.radio = radio
        g = QGridLayout(self)
        self.vals: dict[str, QLabel] = {}
        for i, (k, label) in enumerate(self.ROWS):
            g.addWidget(QLabel(label), i, 0)
            v = QLabel("—")
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            g.addWidget(v, i, 1)
            self.vals[k] = v
        g.setRowStretch(len(self.ROWS), 1)
        self._last = (time.monotonic(), 0, 0)
        t = QTimer(self)
        t.timeout.connect(self.refresh)
        t.start(1000)

    def refresh(self) -> None:
        r = self.radio
        s = r.sched.stats
        now = time.monotonic()
        t0, sent0, ok0 = self._last
        dt = max(1e-3, now - t0)
        self._last = (now, s["sent"], r.scope_stats["ok"])
        v = self.vals
        v["link"].setText(r.transport.name if r.transport else "not connected")
        v["rtt"].setText(f"{r.sched.rtt_ms:.1f} ms" if r.sched.rtt_ms is not None else "—")
        v["cmds"].setText(f"{(s['sent'] - sent0) / dt:.0f}")
        v["queue"].setText(str(r.sched.depth))
        for k in ("timeouts", "stale", "ng", "coalesced"):
            v[k].setText(str(s[k]))
        v["sweeps"].setText(f"{(r.scope_stats['ok'] - ok0) / dt:.1f}")
        v["sweep_bad"].setText(f"{r.scope_stats['dropped']} / {r.scope_stats['bad']}")
        lan = getattr(r.transport, "stats", None)
        if lan:
            v["lan"].setText(str(lan["packets"]))
            v["lan_loss"].setText(f"{lan['lost']} / {lan['duplicates']} / {lan['late']}")
        else:
            v["lan"].setText("—"); v["lan_loss"].setText("—")
