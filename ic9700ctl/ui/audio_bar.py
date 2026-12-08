# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Audio toolbar (RX routing, TX source, levels, audio scope button) and device settings."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QToolBar,
                               QWidget)

from ..audio import AudioEngine, guess_usb_codec, list_devices
from .theme import RAISED


class LevelBar(QWidget):
    """Tiny horizontal level meter for the PC microphone."""

    def __init__(self) -> None:
        super().__init__()
        self.level = 0.0
        self.setFixedSize(70, 10)

    def set_level(self, v: float) -> None:
        self.level = max(v, self.level * 0.85)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        r = QRectF(self.rect())
        p.fillRect(r, RAISED)
        w = r.width() * min(1.0, self.level)
        col = QColor("#22c55e") if self.level < 0.7 else (QColor("#eab308") if self.level < 0.95 else QColor("#ef4444"))
        p.fillRect(QRectF(0, 0, w, r.height()), col)


def _segmented(options: list[tuple[str, str, str]], current: str, on_pick) -> tuple[QWidget, dict]:
    """Row of exclusive buttons: options = [(value, label, tooltip)]."""
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(2)
    group = QButtonGroup(box)
    buttons = {}
    for value, label, tip in options:
        b = QPushButton(label)
        b.setCheckable(True)
        b.setToolTip(tip)
        b.setChecked(value == current)
        b.clicked.connect(lambda _=False, v=value: on_pick(v))
        group.addButton(b)
        lay.addWidget(b)
        buttons[value] = b
    return box, buttons


class AudioToolBar(QToolBar):
    audioScopeToggled = Signal(bool)
    digitalClicked = Signal()

    def __init__(self, engine: AudioEngine, parent=None) -> None:
        super().__init__("Audio", parent)
        self.setObjectName("toolbar_audio")
        self.engine = engine
        self.setMovable(True)

        self.addWidget(self._label("RX audio"))
        rx, self.rx_buttons = _segmented([
            ("radio", "Radio", "Listen on the radio's speaker only"),
            ("pc", "PC", "Listen on the PC only (the radio's speaker is muted)"),
            ("both", "Both", "Radio speaker and PC together")], engine.route, engine.set_route)
        self.addWidget(rx)
        self.vol = QSlider(Qt.Horizontal); self.vol.setRange(0, 100); self.vol.setFixedWidth(90)
        self.vol.setValue(int(engine.volume * 100)); self.vol.setToolTip("PC speaker volume")
        self.vol.valueChanged.connect(self._vol)
        self.addWidget(self.vol)
        self.addSeparator()

        self.addWidget(self._label("TX audio"))
        tx, self.tx_buttons = _segmented([
            ("radio", "Radio mic", "Transmit from the microphone plugged into the radio (DATA OFF MOD = MIC)"),
            ("pc", "PC mic", "Transmit from the PC microphone (DATA OFF MOD = LAN, or USB on a USB cable)")],
            engine.tx_source, engine.set_tx_source)
        self.addWidget(tx)
        self.gain = QSlider(Qt.Horizontal); self.gain.setRange(0, 300); self.gain.setFixedWidth(90)
        self.gain.setValue(int(engine.mic_gain * 100)); self.gain.setToolTip("PC microphone gain")
        self.gain.valueChanged.connect(self._gain)
        self.addWidget(self.gain)
        self.meter = LevelBar(); self.meter.setToolTip("PC microphone level")
        self.addWidget(self.meter)
        engine.micLevel.connect(self.meter.set_level)
        self.addSeparator()

        self.scope_btn = QPushButton("Audio scope")
        self.scope_btn.setCheckable(True)
        self.scope_btn.setToolTip("Show/hide the audio scope (FFT + oscilloscope)")
        self.scope_btn.toggled.connect(self.audioScopeToggled)
        self.addWidget(self.scope_btn)
        settings = QPushButton("Audio devices…")
        settings.clicked.connect(self._devices)
        self.addWidget(settings)
        self.addSeparator()
        self.digital_btn = QPushButton("Digital / CAT…")
        self.digital_btn.setToolTip("CAT server and audio for WSJT-X, JS8Call, fldigi and loggers")
        self.digital_btn.clicked.connect(self.digitalClicked)
        self.addWidget(self.digital_btn)
        self.cat_lbl = self._label("CAT off")
        self.addWidget(self.cat_lbl)
        spacer = QWidget(); spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.addWidget(spacer)

    @staticmethod
    def _label(text: str) -> QLabel:
        l = QLabel(text)
        l.setStyleSheet("color: palette(placeholder-text); padding: 0 6px;")
        return l

    def _vol(self, v: int) -> None:
        self.engine.volume = v / 100
        self.engine.save()

    def _gain(self, v: int) -> None:
        self.engine.mic_gain = v / 100
        self.engine.save()

    def _devices(self) -> None:
        dlg = AudioDevicesDialog(self.engine, self)
        if dlg.exec() == QDialog.Accepted:
            self.engine.set_devices(*dlg.values())


class AudioDevicesDialog(QDialog):
    def __init__(self, engine: AudioEngine, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Audio devices")
        self.setMinimumWidth(480)
        outs, ins = list_devices("output"), list_devices("input")

        def combo(names, current, default_label):
            c = QComboBox()
            c.addItem(default_label, "")
            for n in names:
                c.addItem(n, n)
            i = c.findData(current)
            c.setCurrentIndex(max(0, i))
            return c

        self.out = combo(outs, engine.out_name, "System default")
        self.inp = combo(ins, engine.in_name, "System default")
        self.usb_rx = combo(ins, engine.usb_rx_name or guess_usb_codec("input"), "(none)")
        self.usb_tx = combo(outs, engine.usb_tx_name or guess_usb_codec("output"), "(none)")
        f = QFormLayout(self)
        f.addRow(QLabel("<b>PC</b>"))
        f.addRow("Speakers / headphones", self.out)
        f.addRow("Microphone", self.inp)
        f.addRow(QLabel("<b>Radio USB audio</b> (only used when connected by USB cable; "
                        "the IC-7760 appears as \"USB Audio CODEC\")"))
        f.addRow("Receive audio from radio", self.usb_rx)
        f.addRow("Transmit audio to radio", self.usb_tx)
        note = QLabel("Over the network the radio's audio arrives in the LAN stream, so the "
                      "USB devices aren't needed.")
        note.setWordWrap(True)
        f.addRow(note)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept); b.rejected.connect(self.reject)
        f.addRow(b)

    def values(self) -> tuple[str, str, str, str]:
        return (self.out.currentData(), self.inp.currentData(), self.usb_rx.currentData(),
                self.usb_tx.currentData())
