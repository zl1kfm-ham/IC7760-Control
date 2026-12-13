# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Processing window: PC-side EQ, noise gate and AGC (receive) / compressor (transmit),
each side with a BYPASS that turns every stage off at once. Changes apply as you make them."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from ..audiofx import EQ_FREQS, FxSettings

HP_CHOICES = (0, 50, 100, 150, 200, 300, 500)
LP_CHOICES = (0, 2400, 2700, 3000, 3500, 5000, 8000)


def _freq(hz: int) -> str:
    return "Off" if not hz else (f"{hz / 1000:g} kHz" if hz >= 1000 else f"{hz} Hz")


class _Slider(QWidget):
    """Horizontal slider with its value shown beside it."""
    valueChanged = Signal(float)

    def __init__(self, lo: float, hi: float, value: float, unit: str, step: float = 1.0) -> None:
        super().__init__()
        self.step, self.unit = step, unit
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.s = QSlider(Qt.Horizontal)
        self.s.setRange(round(lo / step), round(hi / step))
        self.s.setValue(round(value / step))
        self.lbl = QLabel()
        self.lbl.setMinimumWidth(56)
        lay.addWidget(self.s, 1)
        lay.addWidget(self.lbl)
        self.s.valueChanged.connect(self._changed)
        self._show()

    def value(self) -> float:
        return self.s.value() * self.step

    def _show(self) -> None:
        self.lbl.setText(f"{self.value():g} {self.unit}")

    def _changed(self, _v: int) -> None:
        self._show()
        self.valueChanged.emit(self.value())


class SidePanel(QGroupBox):
    """Controls for one side ("rx" or "tx")."""
    changed = Signal()

    def __init__(self, side: str, settings: FxSettings) -> None:
        super().__init__("Receive - what you hear on the PC" if side == "rx"
                         else "Transmit - the PC microphone")
        self.side = side
        self.s = replace(settings, gains=list(settings.gains))
        v = QVBoxLayout(self)

        self.bypass = QCheckBox("BYPASS - all processing off (the radio's audio exactly as sent)"
                                if side == "rx" else "BYPASS - all processing off (the microphone as it is)")
        self.bypass.setChecked(self.s.bypass)
        self.bypass.toggled.connect(self._update)
        v.addWidget(self.bypass)

        # EQ
        self.eq_on = QCheckBox("Equaliser")
        self.eq_on.setChecked(self.s.eq_on)
        self.eq_on.toggled.connect(self._update)
        v.addWidget(self.eq_on)
        eq = QWidget()
        g = QGridLayout(eq)
        g.setContentsMargins(18, 0, 0, 0)
        self.hp, self.lp = QComboBox(), QComboBox()
        for c, choices, cur in ((self.hp, HP_CHOICES, self.s.hp), (self.lp, LP_CHOICES, self.s.lp)):
            for hz in choices:
                c.addItem(_freq(hz), hz)
            if c.findData(cur) < 0:
                c.addItem(_freq(cur), cur)
            c.setCurrentIndex(c.findData(cur))
            c.currentIndexChanged.connect(self._update)
        row = QHBoxLayout()
        row.addWidget(QLabel("Low cut"))
        row.addWidget(self.hp)
        row.addSpacing(12)
        row.addWidget(QLabel("High cut"))
        row.addWidget(self.lp)
        row.addStretch(1)
        flat = QPushButton("Flat")
        flat.setToolTip("All bands to 0 dB, cuts off")
        flat.clicked.connect(self._flat)
        row.addWidget(flat)
        g.addLayout(row, 0, 0, 1, len(EQ_FREQS))
        self.bands: list[QSlider] = []
        self.band_lbls: list[QLabel] = []
        for i, f in enumerate(EQ_FREQS):
            sl = QSlider(Qt.Vertical)
            sl.setRange(-12, 12)
            sl.setValue(round(self.s.gains[i]))
            sl.setMinimumHeight(90)
            sl.setTickPosition(QSlider.TicksBothSides)
            sl.setTickInterval(6)
            sl.valueChanged.connect(self._update)
            val = QLabel()
            val.setAlignment(Qt.AlignCenter)
            name = QLabel(_freq(f).replace(" ", ""))
            name.setAlignment(Qt.AlignCenter)
            g.addWidget(val, 1, i)
            g.addWidget(sl, 2, i, Qt.AlignHCenter)
            g.addWidget(name, 3, i)
            self.bands.append(sl)
            self.band_lbls.append(val)
        v.addWidget(eq)
        self.eq_box = eq

        # gate
        self.gate_on = QCheckBox("Noise gate - turns the audio down between words"
                                 if side == "tx" else "Noise gate - quietens the band noise between signals")
        self.gate_on.setChecked(self.s.gate_on)
        self.gate_on.toggled.connect(self._update)
        v.addWidget(self.gate_on)
        gf = QFormLayout()
        gf.setContentsMargins(18, 0, 0, 0)
        self.gate_db = _Slider(-80, -20, self.s.gate_db, "dB")
        self.gate_range = _Slider(6, 60, self.s.gate_range, "dB")
        self.gate_db.valueChanged.connect(self._update)
        self.gate_range.valueChanged.connect(self._update)
        gf.addRow("Opens above", self.gate_db)
        gf.addRow("Turns down by", self.gate_range)
        gw = QWidget(); gw.setLayout(gf)
        v.addWidget(gw)
        self.gate_box = gw

        # AGC / compressor
        df = QFormLayout()
        df.setContentsMargins(18, 0, 0, 0)
        if side == "rx":
            self.dyn_on = QCheckBox("AGC - evens out loud and weak stations")
            self.agc_target = _Slider(-30, -6, self.s.agc_target, "dBFS")
            self.agc_max = _Slider(0, 30, self.s.agc_max, "dB")
            self.agc_target.valueChanged.connect(self._update)
            self.agc_max.valueChanged.connect(self._update)
            df.addRow("Level", self.agc_target)
            df.addRow("Most gain", self.agc_max)
        else:
            self.dyn_on = QCheckBox("Compressor - more talk power, steadier level")
            self.comp_db = _Slider(-40, -6, self.s.comp_db, "dBFS")
            self.comp_ratio = _Slider(1.5, 10, self.s.comp_ratio, ": 1", 0.5)
            self.comp_makeup = _Slider(0, 18, self.s.comp_makeup, "dB")
            for w in (self.comp_db, self.comp_ratio, self.comp_makeup):
                w.valueChanged.connect(self._update)
            df.addRow("Threshold", self.comp_db)
            df.addRow("Ratio", self.comp_ratio)
            df.addRow("Make-up gain", self.comp_makeup)
        self.dyn_on.setChecked(self.s.dyn_on)
        self.dyn_on.toggled.connect(self._update)
        v.addWidget(self.dyn_on)
        dw = QWidget(); dw.setLayout(df)
        v.addWidget(dw)
        self.dyn_box = dw
        v.addStretch(1)
        self._update(emit=False)

    def _flat(self) -> None:
        for sl in self.bands:
            sl.blockSignals(True); sl.setValue(0); sl.blockSignals(False)
        for c in (self.hp, self.lp):
            c.blockSignals(True); c.setCurrentIndex(0); c.blockSignals(False)
        self._update()

    def settings(self) -> FxSettings:
        s = self.s
        s.bypass = self.bypass.isChecked()
        s.eq_on, s.gate_on, s.dyn_on = self.eq_on.isChecked(), self.gate_on.isChecked(), self.dyn_on.isChecked()
        s.hp, s.lp = int(self.hp.currentData()), int(self.lp.currentData())
        s.gains = [float(sl.value()) for sl in self.bands]
        s.gate_db, s.gate_range = self.gate_db.value(), self.gate_range.value()
        if self.side == "rx":
            s.agc_target, s.agc_max = self.agc_target.value(), self.agc_max.value()
        else:
            s.comp_db, s.comp_ratio, s.comp_makeup = (self.comp_db.value(), self.comp_ratio.value(),
                                                      self.comp_makeup.value())
        return replace(s, gains=list(s.gains))

    def _update(self, *_a, emit: bool = True) -> None:
        on = not self.bypass.isChecked()
        for w in (self.eq_on, self.gate_on, self.dyn_on):
            w.setEnabled(on)
        self.eq_box.setEnabled(on and self.eq_on.isChecked())
        self.gate_box.setEnabled(on and self.gate_on.isChecked())
        self.dyn_box.setEnabled(on and self.dyn_on.isChecked())
        for sl, lbl in zip(self.bands, self.band_lbls):
            lbl.setText(f"{sl.value():+d}" if sl.value() else "0")
        if emit:
            self.changed.emit()


class AudioFxDialog(QDialog):
    changed = Signal()

    def __init__(self, engine, parent=None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.setWindowTitle("Audio processing")
        lay = QVBoxLayout(self)
        intro = QLabel("Processing on the PC, applied as you change it. Only the PC speakers and the "
                       "PC microphone are processed. Audio for digital programs, decoders and the "
                       "audio scope stays exactly as the radio sends it.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        row = QHBoxLayout()
        self.rx = SidePanel("rx", engine.rx_fx.settings)
        self.tx = SidePanel("tx", engine.tx_fx.settings)
        row.addWidget(self.rx)
        row.addWidget(self.tx)
        lay.addLayout(row)
        self.rx.changed.connect(lambda: self._apply("rx"))
        self.tx.changed.connect(lambda: self._apply("tx"))
        b = QDialogButtonBox(QDialogButtonBox.Close)
        b.rejected.connect(self.close)
        lay.addWidget(b)

    def _apply(self, side: str) -> None:
        panel = self.rx if side == "rx" else self.tx
        self.engine.set_fx(side, panel.settings())
        self.changed.emit()
