# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Audio toolbar (RX routing, TX input, levels, processing, recording, audio scope button)
and the audio settings window."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QToolBar,
                               QWidget)

from ..audio import (BOOST_CHOICES, BUFFER_CHOICES, AudioEngine, guess_usb_codec, list_devices,
                     recordings_folder, tx_inputs)
from .audio_fx_dialog import AudioFxDialog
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


INPUT_TIPS = {
    "MIC": "the microphone plugged into the radio",
    "ACC": "the radio's ACC socket (an external interface or TNC)",
    "MIC+ACC": "the radio's microphone and ACC socket mixed",
    "USB": "the radio's USB audio (a program using the radio's USB sound card)",
    "MIC+USB": "the radio's microphone and USB audio mixed",
    "LAN": "network audio from another program (e.g. RS-BA1), not this one",
}


def tx_source_choices() -> list[tuple[str, str, str]]:
    """(value, label, tooltip) for the TX audio list: the radio's inputs, then the PC mic."""
    out = [("radio", "Radio MIC", "Transmit from " + INPUT_TIPS["MIC"] + " (DATA OFF MOD = MIC)")]
    for name in tx_inputs():
        if name != "MIC":
            out.append((name, f"Radio {name}", f"Transmit from {INPUT_TIPS.get(name, name)} "
                                               f"(DATA OFF MOD = {name})"))
    out.append(("pc", "PC mic", "Transmit from the PC microphone, processed by Processing… "
                                "(DATA OFF MOD = LAN, or USB on a USB cable)"))
    return out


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
        self.tx_combo = QComboBox()
        self.tx_combo.setToolTip("Where transmit audio comes from in voice modes (SSB, AM, FM)")
        for value, label, tip in tx_source_choices():
            self.tx_combo.addItem(label, value)
            self.tx_combo.setItemData(self.tx_combo.count() - 1, tip, Qt.ToolTipRole)
        self.tx_combo.setCurrentIndex(max(0, self.tx_combo.findData(engine.tx_source)))
        self.tx_combo.currentIndexChanged.connect(
            lambda _i: engine.set_tx_source(self.tx_combo.currentData()))
        self.addWidget(self.tx_combo)
        self.gain = QSlider(Qt.Horizontal); self.gain.setRange(0, 300); self.gain.setFixedWidth(90)
        self.gain.setValue(int(engine.mic_gain * 100)); self.gain.setToolTip("PC microphone gain")
        self.gain.valueChanged.connect(self._gain)
        self.addWidget(self.gain)
        self.meter = LevelBar(); self.meter.setToolTip("PC microphone level")
        self.addWidget(self.meter)
        engine.micLevel.connect(self.meter.set_level)
        self.addSeparator()

        self.fx_btn = QPushButton("Processing…")
        self.fx_btn.setToolTip("PC-side EQ, noise gate, AGC and compressor for what you hear "
                               "and what the PC microphone sends, each with BYPASS")
        self.fx_btn.clicked.connect(self._fx)
        self.addWidget(self.fx_btn)
        self._fx_dlg = None
        self.rec_btn = QPushButton("● REC")
        self.rec_btn.setCheckable(True)
        self.rec_btn.setToolTip("Record what you hear on receive and what is sent on transmit to a "
                                "WAV file (Documents, recordings folder). Right-click: open the folder")
        self.rec_btn.toggled.connect(self._rec)
        self.rec_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.rec_btn.customContextMenuRequested.connect(lambda _p: self.open_recordings())
        self.addWidget(self.rec_btn)
        self._rec_t0 = 0.0
        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(500)
        self._rec_timer.timeout.connect(self._rec_tick)
        engine.recordingChanged.connect(self._rec_changed)
        self.update_fx_label()
        self.addSeparator()

        self.scope_btn = QPushButton("Audio scope")
        self.scope_btn.setCheckable(True)
        self.scope_btn.setToolTip("Show/hide the audio scope (FFT + oscilloscope)")
        self.scope_btn.toggled.connect(self.audioScopeToggled)
        self.addWidget(self.scope_btn)
        settings = QPushButton("Audio settings…")
        settings.setToolTip("PC and USB audio devices, buffer, boost and the data-mode input")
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
            self.engine.set_buffer(dlg.buffer.currentData())
            self.engine.set_boost(dlg.boost.currentData())
            self.engine.set_data_input(dlg.data_input.currentData())
            self.update_fx_label()

    # -- processing
    def _fx(self) -> None:
        if self._fx_dlg is None:
            self._fx_dlg = AudioFxDialog(self.engine, self)
            self._fx_dlg.changed.connect(self.update_fx_label)
        self._fx_dlg.show()
        self._fx_dlg.raise_()
        self._fx_dlg.activateWindow()

    def update_fx_label(self) -> None:
        """Show on the button whether anything is processing the audio."""
        on = [n for n, c in (("RX", self.engine.rx_fx), ("TX", self.engine.tx_fx)) if c.settings.active]
        if self.engine.rx_fx.boost_db > 0 and "RX" not in on:
            on.insert(0, "RX")
        self.fx_btn.setText("Processing: " + "+".join(on) if on else "Processing…")
        self.fx_btn.setStyleSheet("color: #22c55e;" if on else "")

    # -- recording
    def _rec(self, on: bool) -> None:
        if on and self.engine.recorder is None:
            try:
                self.engine.start_recording()
            except OSError as e:
                self.rec_btn.setChecked(False)
                self.window().statusBar().showMessage(f"Cannot record: {e}", 8000)
        elif not on and self.engine.recorder is not None:
            self.engine.stop_recording()

    def _rec_changed(self, path: str) -> None:
        self.rec_btn.blockSignals(True)
        self.rec_btn.setChecked(bool(path))
        self.rec_btn.blockSignals(False)
        if path:
            self._rec_t0 = time.monotonic()
            self._rec_timer.start()
            self.rec_btn.setStyleSheet("background: #b91c1c; color: white;")
            self._rec_tick()
        else:
            self._rec_timer.stop()
            self.rec_btn.setStyleSheet("")
            self.rec_btn.setText("● REC")
            sb = self.window().statusBar() if hasattr(self.window(), "statusBar") else None
            if sb is not None:
                sb.showMessage(f"Recording saved in {recordings_folder()}", 8000)

    def _rec_tick(self) -> None:
        t = int(time.monotonic() - self._rec_t0)
        self.rec_btn.setText(f"● {t // 60}:{t % 60:02d}")

    def open_recordings(self) -> None:
        folder = recordings_folder()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.fspath(folder)))


class AudioDevicesDialog(QDialog):
    def __init__(self, engine: AudioEngine, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Audio settings")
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
        usb = QLabel("<b>Radio USB audio</b> (only used when connected by USB cable; "
                     "the radio appears as \"USB Audio CODEC\")")
        usb.setWordWrap(True)
        f.addRow(usb)
        f.addRow("Receive audio from radio", self.usb_rx)
        f.addRow("Transmit audio to radio", self.usb_tx)
        note = QLabel("Over the network the radio's audio arrives in the LAN stream, so the "
                      "USB devices aren't needed.")
        note.setWordWrap(True)
        f.addRow(note)

        f.addRow(QLabel("<b>Network audio</b>"))
        self.buffer = QComboBox()
        for ms in BUFFER_CHOICES:
            self.buffer.addItem(f"{ms} ms" + ("  (LAN, lowest delay)" if ms == BUFFER_CHOICES[0] else
                                             "  (Wi-Fi / internet)" if ms >= 400 else ""), ms)
        if self.buffer.findData(engine.buffer_ms) < 0:
            self.buffer.addItem(f"{engine.buffer_ms} ms", engine.buffer_ms)
        self.buffer.setCurrentIndex(self.buffer.findData(engine.buffer_ms))
        self.buffer.setToolTip("Audio held before playing: more rides out network dropouts, "
                               "less answers sooner")
        f.addRow("Audio buffer", self.buffer)
        self.boost = QComboBox()
        for db in BOOST_CHOICES:
            self.boost.addItem("Off" if db == 0 else f"+{db} dB", db)
        self.boost.setCurrentIndex(max(0, self.boost.findData(int(engine.rx_fx.boost_db))))
        self.boost.setToolTip("Extra PC speaker gain for quiet receive audio; peaks are rounded "
                              "off instead of clipping")
        f.addRow("Audio boost", self.boost)

        f.addRow(QLabel("<b>Transmit input for data modes</b> (USB-D, LSB-D, FM-D...)"))
        self.data_input = QComboBox()
        self.data_input.addItem("Leave as set on the radio", "")
        for name in tx_inputs():
            self.data_input.addItem(f"Radio {name}", name)
        self.data_input.setCurrentIndex(max(0, self.data_input.findData(engine.data_input)))
        self.data_input.setToolTip("DATA MOD. Set back to the radio's own setting on disconnect. "
                                   "With a digital program set up in Digital / CAT, that decides.")
        f.addRow("Data mode input", self.data_input)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept); b.rejected.connect(self.reject)
        f.addRow(b)

    def values(self) -> tuple[str, str, str, str]:
        return (self.out.currentData(), self.inp.currentData(), self.usb_rx.currentData(),
                self.usb_tx.currentData())
