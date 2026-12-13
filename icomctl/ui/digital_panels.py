# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Built-in digital modes: CW, RTTY and FT8/FT4 panels, programmable memory keys and
station details.

Transmitting always honours the Transmit panel's "TX enable" interlock.
  CW   : text goes to the radio's own keyer (CI-V 17), at the radio's key speed
  RTTY : AFSK audio made here, sent in LSB-D (or USB-D, tones mirrored automatically)
  FT8/FT4 : audio made here, sent in USB-D on the slot boundaries of the synced clock
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
                               QProgressBar, QPushButton, QRadioButton, QSlider, QSpinBox,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import bandplan
from ..digital import cw as cwmod
from ..digital import ftx
from ..digital import rtty as rttymod
from ..digital.ftengine import FtEngine
from ..digital.timesync import CLOCK
from .panels_more import wpm as raw_to_wpm

GRID_RE = re.compile(r"^[A-R]{2}[0-9]{2}([A-X]{2})?$", re.I)
RPT_RE = re.compile(r"^R?[+-][0-9]{1,2}$")


# ---------------------------------------------------------------- station details
# callsign, grid, name and QTH are shared by IC7760 Control and IC-9700 Control, so they are
# entered once (each program's own copy is still read if the shared one is empty)
SHARED_STATION = ("icomctl", "Station")
SHARED_KEYS = ("call", "grid", "name", "qth")


def station() -> dict:
    s = QSettings()
    shared = QSettings(*SHARED_STATION)
    out = {k: str(s.value(f"station/{k}", d) or d) for k, d in
           (("call", ""), ("grid", ""), ("name", ""), ("qth", ""), ("ntp", "pool.ntp.org"))}
    for k in SHARED_KEYS:
        v = str(shared.value(k, "") or "")
        if v:
            out[k] = v
    return out


def save_station(call: str, grid: str, name: str, qth: str) -> None:
    """Store the station details for this program and the other one."""
    s, shared = QSettings(), QSettings(*SHARED_STATION)
    for k, v in (("call", call), ("grid", grid), ("name", name), ("qth", qth)):
        s.setValue(f"station/{k}", v)
        shared.setValue(k, v)
    shared.sync()


class StationDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Station details")
        st = station()
        f = QFormLayout(self)
        self.call = QLineEdit(st["call"]); self.call.setPlaceholderText("e.g. ZL1ABC")
        self.grid = QLineEdit(st["grid"]); self.grid.setPlaceholderText("e.g. RF72 or RF72ab")
        self.name = QLineEdit(st["name"])
        self.qth = QLineEdit(st["qth"])
        self.ntp = QLineEdit(st["ntp"])
        self.ntp.setToolTip("Time server used to correct the clock for FT8/FT4")
        f.addRow("My callsign", self.call)
        f.addRow("My grid locator", self.grid)
        f.addRow("My name", self.name)
        f.addRow("My QTH", self.qth)
        self.region = QComboBox()
        for r, label in bandplan.REGION_NAMES.items():
            self.region.addItem(label, r)
        self.region.setCurrentIndex(self.region.findData(bandplan.region().value))
        f.addRow("Band plan (ITU region)", self.region)
        f.addRow("Time server (NTP)", self.ntp)
        f.addRow(QLabel("Memory keys can use {MYCALL} {MYGRID} {MYNAME} {MYQTH}, and the panel's\n"
                        "{CALL} {NAME} {RST} {DXGRID}, plus {UTC} and {DATE}."))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        f.addRow(bb)

    def accept(self) -> None:
        g = self.grid.text().strip()
        save_station(self.call.text().strip().upper(), g[:4].upper() + g[4:6].lower(),
                     self.name.text().strip(), self.qth.text().strip())
        s = QSettings()
        s.setValue("station/ntp", self.ntp.text().strip() or "pool.ntp.org")
        bandplan.region().set(self.region.currentData())
        super().accept()


def expand(text: str, fields: dict) -> str:
    st = station()
    now = datetime.now(timezone.utc)
    vals = {"MYCALL": st["call"], "MYGRID": st["grid"][:4], "MYNAME": st["name"], "MYQTH": st["qth"],
            "UTC": now.strftime("%H%M"), "DATE": now.strftime("%Y-%m-%d")}
    vals.update({k.upper(): v for k, v in fields.items()})
    return re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1).upper(), m.group(0)), text)


# ---------------------------------------------------------------- transmit helper
class TxHelper(QObject):
    """Keys the radio for the built-in modes, honouring the TX enable interlock."""
    message = Signal(str)

    def __init__(self, radio, audio, tx_enable, parent=None) -> None:
        super().__init__(parent)
        self.radio, self.audio, self.tx_enable = radio, audio, tx_enable

    def allowed(self, what: str) -> bool:
        if not self.radio.is_connected:
            self.message.emit(f"{what}: connect to the radio first")
            return False
        if not self.tx_enable.isChecked():
            self.message.emit(f"{what}: tick 'TX enable' in the Transmit panel first")
            return False
        return True

    def send_audio(self, wave, what: str, done=None) -> bool:
        if not self.allowed(what) or self.audio.generating:
            if done:
                done()
            return False

        def finished():
            self.radio.set_ptt(False)
            if done:
                done()

        self.radio.set_ptt(True)
        QTimer.singleShot(60, lambda: self.audio.play_generated(wave, finished) or finished())
        return True

    def stop_audio(self) -> None:
        if self.audio.generating:
            self.audio.stop_generated()


# ---------------------------------------------------------------- memory keys
DEFAULT_MACROS = {
    "cw": [("CQ", "CQ CQ CQ DE {MYCALL} {MYCALL} {MYCALL} K"),
           ("Answer", "{CALL} DE {MYCALL} {MYCALL} K"),
           ("Report", "{CALL} DE {MYCALL} GM TNX FER CALL UR RST {RST} {RST} NAME {MYNAME} QTH {MYQTH} HW? {CALL} DE {MYCALL} K"),
           ("73", "{CALL} DE {MYCALL} TNX FER QSO 73 <SK> E E"),
           ("Contest", "{CALL} 5NN"), ("TU", "TU {MYCALL}"), ("AGN?", "AGN?"), ("My call", "{MYCALL}")],
    "rtty": [("CQ", "CQ CQ CQ DE {MYCALL} {MYCALL} {MYCALL} PSE K\n"),
             ("Answer", "{CALL} {CALL} DE {MYCALL} {MYCALL} {MYCALL} K\n"),
             ("Report", "{CALL} DE {MYCALL} GM TNX FER CALL. UR RST {RST} {RST}. NAME {MYNAME} {MYNAME}. QTH {MYQTH} {MYQTH}. HW? {CALL} DE {MYCALL} K\n"),
             ("73", "{CALL} DE {MYCALL} TNX FER QSO. 73 ES GUD DX. {CALL} DE {MYCALL} SK\n"),
             ("Contest", "{CALL} 599 599 {MYCALL}\n"), ("TU", "TU {MYCALL} QRZ?\n"),
             ("AGN?", "AGN? AGN?\n"), ("My call", "{MYCALL} {MYCALL}\n")],
    "ft": [("CQ POTA", "CQ POTA {MYCALL} {MYGRID}"), ("CQ DX", "CQ DX {MYCALL} {MYGRID}"),
           ("CQ NA", "CQ NA {MYCALL} {MYGRID}"), ("TNX 73", "TNX 73 GL"),
           ("QRZ", "QRZ {MYCALL}"), ("Free 1", "{MYCALL} {MYGRID}"), ("Free 2", "73 GL"),
           ("Free 3", "TU 73")],
}


class MacroEditDialog(QDialog):
    def __init__(self, label: str, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit memory key")
        f = QFormLayout(self)
        self.label = QLineEdit(label)
        self.text = QPlainTextEdit(text)
        self.text.setMinimumSize(380, 90)
        f.addRow("Button label", self.label)
        f.addRow("Text", self.text)
        f.addRow(QLabel("Fields: {MYCALL} {MYGRID} {MYNAME} {MYQTH} {CALL} {NAME} {RST} {DXGRID} {UTC}"))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        f.addRow(bb)


class MacroBar(QWidget):
    """F1-F8 memory keys. Click (or press F1-F8 in the panel) to use; right-click to edit."""
    triggered = Signal(str)

    def __init__(self, key: str, owner: QWidget, count: int = 8) -> None:
        super().__init__()
        self.key = key
        self.buttons: list[QPushButton] = []
        lay = QGridLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        s = QSettings()
        defaults = DEFAULT_MACROS[key]
        self.items = []
        for i in range(count):
            dl, dt = defaults[i] if i < len(defaults) else (f"M{i + 1}", "")
            label = s.value(f"macros/{key}/{i}/label", dl)
            text = s.value(f"macros/{key}/{i}/text", dt)
            self.items.append([label, text])
            b = QPushButton()
            b.setContextMenuPolicy(Qt.CustomContextMenu)
            b.clicked.connect(lambda _=False, i=i: self.fire(i))
            b.customContextMenuRequested.connect(lambda _p, i=i: self.edit(i))
            self.buttons.append(b)
            lay.addWidget(b, i // 4, i % 4)
            sc = QShortcut(QKeySequence(f"F{i + 1}"), owner)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda i=i: self.fire(i))
        self._refresh()

    def _refresh(self) -> None:
        for i, b in enumerate(self.buttons):
            label, text = self.items[i]
            b.setText(f"F{i + 1} {label}")
            b.setToolTip(f"{text}\n\nRight-click to edit")

    def fire(self, i: int) -> None:
        text = self.items[i][1]
        if text:
            self.triggered.emit(text)

    def edit(self, i: int) -> None:
        dlg = MacroEditDialog(*self.items[i], parent=self)
        if dlg.exec() == QDialog.Accepted:
            self.items[i] = [dlg.label.text().strip() or f"M{i + 1}", dlg.text.toPlainText()]
            s = QSettings()
            s.setValue(f"macros/{self.key}/{i}/label", self.items[i][0])
            s.setValue(f"macros/{self.key}/{i}/text", self.items[i][1])
            self._refresh()


def _level_bar() -> QProgressBar:
    b = QProgressBar()
    b.setRange(0, 100)
    b.setTextVisible(False)
    b.setFixedSize(90, 10)
    return b


class _RxText(QPlainTextEdit):
    """Receive window: decoded text in the normal colour, our own sent text in orange."""

    def __init__(self) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setMaximumBlockCount(2000)
        self.setStyleSheet("QPlainTextEdit { font-family: Consolas, Menlo, 'DejaVu Sans Mono', 'Courier New', monospace; font-size: 11pt; }")
        self._rx = QTextCharFormat()
        self._tx = QTextCharFormat()
        self._tx.setForeground(QBrush(QColor("#ffa040")))

    def add(self, text: str, sent: bool = False) -> None:
        if not text:
            return
        bar = self.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        c = self.textCursor()
        c.movePosition(QTextCursor.End)
        c.insertText(text, self._tx if sent else self._rx)
        if at_end:
            bar.setValue(bar.maximum())


class _DxFields(QWidget):
    def __init__(self, rst: str) -> None:
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        self.call = QLineEdit(); self.call.setPlaceholderText("DX call"); self.call.setMaximumWidth(110)
        self.name = QLineEdit(); self.name.setPlaceholderText("Name"); self.name.setMaximumWidth(100)
        self.rst = QLineEdit(rst); self.rst.setMaximumWidth(50)
        for lbl, w in (("Call", self.call), ("Name", self.name), ("RST", self.rst)):
            h.addWidget(QLabel(lbl)); h.addWidget(w)
        h.addStretch(1)

    def fields(self) -> dict:
        return {"CALL": self.call.text().strip().upper(), "NAME": self.name.text().strip(),
                "RST": self.rst.text().strip()}


# ---------------------------------------------------------------- CW
class CwPanel(QWidget):
    def __init__(self, radio, audio, tx: TxHelper, get_rx) -> None:
        super().__init__()
        self.radio, self.audio, self.tx, self.get_rx = radio, audio, tx, get_rx
        self.dec = cwmod.CwDecoder()
        self.active = False
        self.queue = ""
        self.busy_until = 0.0
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        top = QHBoxLayout()
        self.on = QCheckBox("Decode")
        self.on.setToolTip("Turn the CW decoder on or off")
        self.on.setChecked(QSettings().value("cw/on", True) in (True, "true"))
        self.on.toggled.connect(self._on_toggled)
        self.afc = QCheckBox("Auto tone"); self.afc.setChecked(True)
        self.afc.setToolTip("Find and follow the strongest CW signal in the passband")
        self.afc.toggled.connect(lambda on: setattr(self.dec, "afc", on))
        self.tone = QSpinBox(); self.tone.setRange(200, 2500); self.tone.setSuffix(" Hz"); self.tone.setValue(700)
        self.tone.setToolTip("Tone being decoded (set it by hand with Auto tone off)")
        self.tone.valueChanged.connect(self._tone_set)
        self.wpm_lbl = QLabel("— wpm")
        self.wpm_lbl.setToolTip("Speed of the station being copied (measured automatically)")
        self.level = _level_bar()
        self.sq = QSlider(Qt.Horizontal); self.sq.setRange(0, 100); self.sq.setValue(35); self.sq.setMaximumWidth(90)
        self.sq.setToolTip("Squelch: higher needs a stronger signal before anything is printed")
        self.sq.valueChanged.connect(lambda val: setattr(self.dec, "squelch", val / 100))
        clr = QPushButton("Clear")
        for w in (self.on, self.afc, self.tone, self.wpm_lbl, QLabel("Signal"), self.level, QLabel("Squelch"), self.sq):
            top.addWidget(w)
        top.addStretch(1)
        top.addWidget(clr)
        v.addLayout(top)
        self.rx = _RxText()
        clr.clicked.connect(self.rx.clear)
        v.addWidget(self.rx, 1)
        self.dx = _DxFields("599")
        v.addWidget(self.dx)
        # sender
        trow = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Type here: Enter sends (or tick 'As I type'). Esc stops.")
        self.input.returnPressed.connect(self._send_line)
        self.input.textEdited.connect(self._typed)
        self.live = QCheckBox("As I type")
        self.live.setToolTip("Send each word as soon as you type the space after it")
        self.speed = QSpinBox(); self.speed.setRange(6, 48); self.speed.setSuffix(" wpm")
        self.speed.setToolTip("Sending speed (the radio's keyer speed)")
        self.speed.setValue(22)
        self.speed.valueChanged.connect(self._speed_set)
        send = QPushButton("Send"); send.clicked.connect(self._send_line)
        stop = QPushButton("Stop"); stop.clicked.connect(self.stop)
        stop.setToolTip("Stop sending now (Esc)")
        for w in (self.input,):
            trow.addWidget(w, 1)
        for w in (self.live, self.speed, send, stop):
            trow.addWidget(w)
        v.addLayout(trow)
        self.macros = MacroBar("cw", self)
        self.macros.triggered.connect(lambda t: self.send(expand(t, self.dx.fields())))
        v.addWidget(self.macros)
        sc = QShortcut(QKeySequence("Esc"), self)
        sc.setContext(Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(self.stop)
        self.timer = QTimer(self); self.timer.timeout.connect(self._tick); self.timer.start(100)
        audio.rxAudio.connect(self._audio)
        radio.funcChanged.connect(self._func)

    def set_shown(self, shown: bool) -> None:
        self.active = shown

    def _on_toggled(self, on: bool) -> None:
        QSettings().setValue("cw/on", on)
        self.dec.reset()

    def _audio(self, samples, _rate) -> None:
        if self.active and self.on.isChecked():
            text = self.dec.process(samples)
            if text:
                self.rx.add(text)

    def _tone_set(self, hz: int) -> None:
        if abs(hz - self.dec.tone) > 2:
            self.dec.tone = float(hz)
            self.dec.reset()

    def _func(self, name: str, value: int) -> None:
        if name == "KEY_SPEED":
            w = raw_to_wpm(value)
            if w != self.speed.value():
                self.speed.blockSignals(True); self.speed.setValue(w); self.speed.blockSignals(False)

    def _speed_set(self, w: int) -> None:
        raw = round((w - 6) * 255 / 42)
        self.radio.set_func("KEY_SPEED", max(0, min(255, raw)))

    # -- sending: the radio keys the text itself; we feed it about a second ahead
    def _typed(self, text: str) -> None:
        if self.live.isChecked() and text.endswith(" ") and text.strip():
            self.send(text)
            self.input.clear()

    def _send_line(self) -> None:
        t = self.input.text()
        if t.strip():
            self.send(t + " ")
        self.input.clear()

    def send(self, text: str) -> None:
        if not self.tx.allowed("CW"):
            return
        mode = self.radio.mode[self.get_rx()]
        if mode not in ("CW", "CW-R"):
            self.tx.message.emit("CW: switch the radio to CW first")
            return
        if self.radio.func_values.get("BKIN", 1) == 0:
            self.radio.set_func("BKIN", 1)
            self.tx.message.emit("CW: break-in was off - set to semi break-in so the keyer transmits")
        t = cwmod.to_radio_text(text)
        if t.strip():
            self.queue += t if t.endswith(" ") else t + " "

    def stop(self) -> None:
        self.queue = ""
        self.busy_until = 0.0
        self.radio.stop_cw()

    def _tick(self) -> None:
        if self.active and self.on.isChecked():
            self.wpm_lbl.setText(f"{self.dec.wpm:.0f} wpm")
            self.level.setValue(int(self.dec.level * 100) if self.dec.snr_db > 6 + 24 * self.dec.squelch else 0)
            if self.afc.isChecked() and abs(self.tone.value() - self.dec.tone) > 2:
                self.tone.blockSignals(True); self.tone.setValue(int(self.dec.tone)); self.tone.blockSignals(False)
        now = time.monotonic()
        if self.queue and now > self.busy_until - 0.8:
            # up to 30 characters, broken at a word if possible
            chunk = self.queue[:30]
            if len(self.queue) > 30 and " " in chunk:
                chunk = chunk[:chunk.rfind(" ") + 1]
            self.queue = self.queue[len(chunk):]
            self.radio.send_cw(chunk)
            self.rx.add(chunk.replace("^", ""), sent=True)
            self.busy_until = max(now, self.busy_until) + cwmod.seconds(chunk, self.speed.value())


# ---------------------------------------------------------------- RTTY
class RttyPanel(QWidget):
    def __init__(self, radio, audio, tx: TxHelper, get_rx) -> None:
        super().__init__()
        self.radio, self.audio, self.tx, self.get_rx = radio, audio, tx, get_rx
        self.dec = rttymod.RttyDecoder()
        self.active = False
        self._last_char = 0.0
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        top = QHBoxLayout()
        self.on = QCheckBox("Decode")
        self.on.setChecked(QSettings().value("rtty/on", True) in (True, "true"))
        self.on.toggled.connect(lambda on: QSettings().setValue("rtty/on", on))
        self.mark = QSpinBox(); self.mark.setRange(300, 2800); self.mark.setValue(2125); self.mark.setSuffix(" Hz")
        self.mark.setToolTip("Lower tone (the mark tone in LSB / the radio's RTTY mode)")
        self.mark.valueChanged.connect(lambda hz: setattr(self.dec, "mark", float(hz)))
        self.shift = QComboBox()
        for s in rttymod.SHIFTS:
            self.shift.addItem(f"{s} Hz", s)
        self.shift.currentIndexChanged.connect(lambda _i: setattr(self.dec, "shift", float(self.shift.currentData())))
        self.baud = QComboBox()
        for b in rttymod.BAUDS:
            self.baud.addItem(f"{b:g} Bd", b)
        self.baud.currentIndexChanged.connect(lambda _i: setattr(self.dec, "baud", float(self.baud.currentData())))
        self.rev = QCheckBox("Rev")
        self.rev.setToolTip("Swap mark and space (USB is handled automatically)")
        self.rev.toggled.connect(lambda on: setattr(self.dec, "reverse", on))
        self.auto = QCheckBox("Auto tune"); self.auto.setChecked(True)
        self.auto.setToolTip("Find the RTTY signal's two tones automatically when nothing is being copied")
        find = QPushButton("Find"); find.clicked.connect(self._find)
        self.level = _level_bar()
        self.sq = QSlider(Qt.Horizontal); self.sq.setRange(0, 100); self.sq.setValue(30); self.sq.setMaximumWidth(90)
        self.sq.setToolTip("Squelch")
        self.sq.valueChanged.connect(lambda val: setattr(self.dec, "squelch", val / 100))
        clr = QPushButton("Clear")
        for w in (self.on, self.mark, self.shift, self.baud, self.rev, self.auto, find,
                  QLabel("Signal"), self.level, QLabel("Squelch"), self.sq):
            top.addWidget(w)
        top.addStretch(1)
        top.addWidget(clr)
        v.addLayout(top)
        self.rx = _RxText()
        clr.clicked.connect(self.rx.clear)
        v.addWidget(self.rx, 1)
        self.dx = _DxFields("599")
        v.addWidget(self.dx)
        trow = QHBoxLayout()
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Type the text to send, then Send (Ctrl+Enter)")
        self.input.setMaximumHeight(60)
        self.level_tx = QSlider(Qt.Horizontal); self.level_tx.setRange(5, 100)
        self.level_tx.setValue(int(QSettings().value("rtty/tx_level", 30)))
        self.level_tx.setToolTip("Transmit audio level - set it so the ALC meter barely moves")
        self.level_tx.setMaximumWidth(90)
        self.level_tx.valueChanged.connect(lambda val: QSettings().setValue("rtty/tx_level", val))
        send = QPushButton("Send"); send.clicked.connect(self._send_box)
        stop = QPushButton("Stop"); stop.clicked.connect(self.tx.stop_audio)
        lsbd = QPushButton("LSB-D")
        lsbd.setToolTip("Put the radio in LSB-D, the usual mode for sending RTTY from a PC (AFSK)")
        lsbd.clicked.connect(lambda: self.radio.set_mode(self.get_rx(), "LSB", data=True))
        trow.addWidget(self.input, 1)
        col = QVBoxLayout()
        h1 = QHBoxLayout(); h1.addWidget(send); h1.addWidget(stop)
        h2 = QHBoxLayout(); h2.addWidget(QLabel("TX level")); h2.addWidget(self.level_tx); h2.addWidget(lsbd)
        col.addLayout(h1); col.addLayout(h2)
        trow.addLayout(col)
        v.addLayout(trow)
        sc = QShortcut(QKeySequence("Ctrl+Return"), self.input)
        sc.activated.connect(self._send_box)
        self.macros = MacroBar("rtty", self)
        self.macros.triggered.connect(lambda t: self.send(expand(t, self.dx.fields())))
        v.addWidget(self.macros)
        self.timer = QTimer(self); self.timer.timeout.connect(self._tick); self.timer.start(200)
        self._last_find = 0.0
        audio.rxAudio.connect(self._audio)

    def set_shown(self, shown: bool) -> None:
        self.active = shown

    def _usb(self) -> bool:
        m = self.radio.mode[self.get_rx()]
        return m in ("USB", "RTTY-R")

    def _audio(self, samples, _rate) -> None:
        if self.active and self.on.isChecked() and not self.audio.generating:
            self.dec.usb = self._usb()
            text = self.dec.process(samples)
            if text:
                self._last_char = time.monotonic()
                self.rx.add(text.replace("\n", "\n"))

    def _find(self) -> None:
        hz = self.dec.find_tones()
        if hz:
            self.mark.blockSignals(True); self.mark.setValue(int(hz)); self.mark.blockSignals(False)

    def _tick(self) -> None:
        if not (self.active and self.on.isChecked()):
            return
        ok = self.dec.snr_db > 6 + 24 * self.dec.squelch
        self.level.setValue(int(self.dec.level * 100) if ok else 0)
        now = time.monotonic()
        if self.auto.isChecked() and now - self._last_char > 4 and now - self._last_find > 3:
            self._last_find = now
            self._find()

    def _send_box(self) -> None:
        t = self.input.toPlainText()
        if t.strip():
            self.send(t if t.endswith("\n") else t + "\n")
            self.input.clear()

    def send(self, text: str) -> None:
        mode = self.radio.mode[self.get_rx()]
        if mode in ("RTTY", "RTTY-R") or not self.radio.data[self.get_rx()] or mode not in ("LSB", "USB"):
            self.tx.message.emit("RTTY transmit uses AFSK: put the radio in LSB-D (button beside TX level)")
            return
        wave = rttymod.modulate("\n" + text, mark=float(self.mark.value()), shift=float(self.shift.currentData()),
                                baud=float(self.baud.currentData()), usb=(mode == "USB"),
                                reverse=self.rev.isChecked(), amplitude=self.level_tx.value() / 100)
        if self.tx.send_audio(wave, "RTTY"):
            self.rx.add("\n" + text, sent=True)


# ---------------------------------------------------------------- FT8 / FT4
class FtPanel(QWidget):
    TX_LABELS = ("Tx1", "Tx2", "Tx3", "Tx4", "Tx5", "Tx6", "Free")
    WATCHDOG_S = 6 * 60
    _ntp_done = Signal()

    def __init__(self, radio, audio, tx: TxHelper, get_rx, engine: FtEngine) -> None:
        super().__init__()
        self._ntp_done.connect(self._synced)
        self.radio, self.audio, self.tx, self.get_rx, self.eng = radio, audio, tx, get_rx, engine
        self.active = False
        self.rows = 0
        self._last_msg_change = time.monotonic()
        self._sent_73 = False
        self._next_ntp = 0.0
        s = QSettings()
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        # -- top row: mode, decode, clock
        top = QHBoxLayout()
        self.mode = QComboBox(); self.mode.addItems(["FT8", "FT4"])
        self.mode.setCurrentText(str(s.value("ft/mode", "FT8")))
        self.mode.currentTextChanged.connect(self._mode_changed)
        self.on = QCheckBox("Decode")
        self.on.setChecked(s.value("ft/on", True) in (True, "true"))
        self.on.toggled.connect(self._apply_enabled)
        self.clock_lbl = QLabel("--:--:--")
        self.clock_lbl.setStyleSheet("font-family: Consolas, Menlo, 'DejaVu Sans Mono', monospace; font-size: 12pt;")
        self.sync_lbl = QLabel("")
        sync = QPushButton("Sync clock")
        sync.setToolTip("Ask the time server (Radio > Station details) how far the PC clock is off "
                        "and correct for it. Windows' own clock is not changed.")
        sync.clicked.connect(self.sync_clock)
        self.dt_trim = QDoubleSpinBox(); self.dt_trim.setRange(-2.0, 2.0); self.dt_trim.setSingleStep(0.05)
        self.dt_trim.setSuffix(" s"); self.dt_trim.setValue(float(s.value("ft/dt_trim", 0.0)))
        self.dt_trim.setToolTip("Receive delay correction. 'Auto' sets it from the average DT of the stations heard.")
        self.dt_trim.valueChanged.connect(self._dt_trim_set)
        auto_dt = QPushButton("Auto")
        auto_dt.setToolTip("Set the receive delay so the typical station shows DT 0.0")
        auto_dt.clicked.connect(self._auto_dt)
        self.slot_bar = QProgressBar(); self.slot_bar.setTextVisible(False); self.slot_bar.setFixedSize(120, 10)
        for w in (self.mode, self.on, self.clock_lbl, self.slot_bar, sync, self.sync_lbl,
                  QLabel("RX delay"), self.dt_trim, auto_dt):
            top.addWidget(w)
        top.addStretch(1)
        clr = QPushButton("Clear"); top.addWidget(clr)
        v.addLayout(top)
        # -- band activity
        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["UTC", "dB", "DT", "Freq", "Message"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        for i in range(4):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setStyleSheet("QTableWidget { font-family: Consolas, Menlo, 'DejaVu Sans Mono', 'Courier New', monospace; }")
        self.table.cellDoubleClicked.connect(self._row_clicked)
        self.table.setToolTip("Double-click a CQ or a station's message to answer it")
        clr.clicked.connect(lambda: (self.table.setRowCount(0)))
        split.addWidget(self.table)
        # -- QSO controls
        ctl = QWidget()
        g = QGridLayout(ctl)
        g.setContentsMargins(0, 0, 0, 0)
        self.dx_call = QLineEdit(); self.dx_call.setPlaceholderText("DX call"); self.dx_call.setMaximumWidth(110)
        self.dx_grid = QLineEdit(); self.dx_grid.setPlaceholderText("Grid"); self.dx_grid.setMaximumWidth(70)
        self.rpt = QSpinBox(); self.rpt.setRange(-30, 30); self.rpt.setValue(-10); self.rpt.setSuffix(" dB")
        gen = QPushButton("Generate"); gen.clicked.connect(self.generate)
        gen.setToolTip("Fill Tx1-Tx6 with the standard messages for this DX call")
        dxrow = QHBoxLayout()
        for w in (QLabel("DX"), self.dx_call, self.dx_grid, QLabel("Report"), self.rpt, gen):
            dxrow.addWidget(w)
        dxrow.addStretch(1)
        g.addLayout(dxrow, 0, 0, 1, 2)
        self.msg_group = QButtonGroup(self)
        self.msgs: list[QLineEdit] = []
        for i, lbl in enumerate(self.TX_LABELS):
            rb = QRadioButton(lbl)
            self.msg_group.addButton(rb, i)
            e = QLineEdit()
            e.setMaxLength(37)
            e.textChanged.connect(lambda _t, i=i: self._msg_edited(i))
            self.msgs.append(e)
            row, col = 1 + i % 4, (i // 4) * 2
            g.addWidget(rb, row, col)
            g.addWidget(e, row, col + 1)
        self.msg_group.button(5).setChecked(True)
        self.msg_group.idToggled.connect(lambda _i, on: on and self._update_tx_message())
        # tx controls
        txrow = QHBoxLayout()
        self.tx_btn = QPushButton("Enable TX"); self.tx_btn.setCheckable(True)
        self.tx_btn.setToolTip("Transmit the selected message in your T/R period")
        self.tx_btn.toggled.connect(self._tx_toggled)
        halt = QPushButton("Halt TX"); halt.clicked.connect(self.halt)
        halt.setToolTip("Stop transmitting now")
        self.even = QRadioButton("1st/even"); self.odd = QRadioButton("2nd/odd")
        self.even.setChecked(True)
        self.even.toggled.connect(lambda on: setattr(self.eng, "tx_even", on))
        self.tx_hz = QSpinBox(); self.tx_hz.setRange(200, 3000); self.tx_hz.setSuffix(" Hz")
        self.tx_hz.setValue(int(s.value("ft/tx_hz", 1500)))
        self.tx_hz.valueChanged.connect(self._tx_hz_set)
        self.hold = QCheckBox("Hold TX freq"); self.hold.setChecked(True)
        self.hold.setToolTip("Keep your transmit audio frequency when answering a station")
        self.autoseq = QCheckBox("Auto seq"); self.autoseq.setChecked(True)
        self.autoseq.setToolTip("Move to the next message automatically as the QSO progresses")
        self.tx_level = QSlider(Qt.Horizontal); self.tx_level.setRange(5, 100); self.tx_level.setMaximumWidth(90)
        self.tx_level.setValue(int(s.value("ft/tx_level", 30)))
        self.tx_level.setToolTip("Transmit audio level - set it so the ALC meter barely moves")
        self.tx_level.valueChanged.connect(self._tx_level_set)
        self.tx_state = QLabel("")
        for w in (self.tx_btn, halt, self.even, self.odd, QLabel("TX"), self.tx_hz, self.hold, self.autoseq,
                  QLabel("Level"), self.tx_level, self.tx_state):
            txrow.addWidget(w)
        txrow.addStretch(1)
        g.addLayout(txrow, 5, 0, 1, 4)
        self.macros = MacroBar("ft", self)
        self.macros.triggered.connect(self._macro)
        g.addWidget(self.macros, 6, 0, 1, 4)
        split.addWidget(ctl)
        split.setStretchFactor(0, 3)
        v.addWidget(split, 1)
        # engine
        self.eng.set_mode(self.mode.currentText())
        self.eng.tx_freq = float(self.tx_hz.value())
        self.eng.tx_level = self.tx_level.value() / 100
        CLOCK.dt_trim = self.dt_trim.value()
        self.eng.decoded.connect(self._decoded)
        self.eng.txStart.connect(self._tx_start)
        self.eng.status.connect(self.tx.message)
        audio.rxAudio.connect(lambda smp, _r: self.eng.feed(smp) if not self.audio.generating else None)
        self.timer = QTimer(self); self.timer.timeout.connect(self._tick); self.timer.start(200)
        self._recent_dt: list[float] = []
        self.generate()

    # -- on/off
    def set_shown(self, shown: bool) -> None:
        self.active = shown
        self._apply_enabled()
        if shown and time.time() > self._next_ntp:
            self.sync_clock()

    def _apply_enabled(self, *_a) -> None:
        QSettings().setValue("ft/on", self.on.isChecked())
        self.eng.enabled = self.active and self.on.isChecked()

    def _mode_changed(self, name: str) -> None:
        QSettings().setValue("ft/mode", name)
        self.eng.set_mode(name)
        self._add_separator(f"—— {name} ——")

    def sync_clock(self) -> None:
        self._next_ntp = time.time() + 1800
        self.sync_lbl.setText("syncing…")
        CLOCK.sync(station()["ntp"], done=lambda ok: self._ntp_done.emit())   # (from a thread)

    def _synced(self) -> None:
        if CLOCK.error:
            self.sync_lbl.setText("NTP failed")
            self.sync_lbl.setToolTip(CLOCK.error)
        else:
            self.sync_lbl.setText(f"PC clock {-CLOCK.offset:+.2f} s")
            self.sync_lbl.setToolTip(f"Corrected by {CLOCK.offset:+.3f} s from {CLOCK.source}")

    def _dt_trim_set(self, v: float) -> None:
        CLOCK.dt_trim = v
        QSettings().setValue("ft/dt_trim", v)

    def _auto_dt(self) -> None:
        if len(self._recent_dt) < 3:
            self.tx.message.emit("FT: need a few decodes first to measure the receive delay")
            return
        med = sorted(self._recent_dt)[len(self._recent_dt) // 2]
        self.dt_trim.setValue(round(self.dt_trim.value() + med, 2))
        self._recent_dt.clear()

    def _tx_hz_set(self, hz: int) -> None:
        self.eng.tx_freq = float(hz)
        QSettings().setValue("ft/tx_hz", hz)

    def _tx_level_set(self, v: int) -> None:
        self.eng.tx_level = v / 100
        QSettings().setValue("ft/tx_level", v)

    def _tick(self) -> None:
        now = CLOCK.now()
        self.clock_lbl.setText(time.strftime("%H:%M:%S", time.gmtime(now)))
        slot = self.eng.mode.slot
        self.slot_bar.setValue(int(100 * (now % slot) / slot))
        if self.eng.transmitting:
            self.tx_state.setText("● TX")
            self.tx_state.setStyleSheet("color: #ff5050; font-weight: bold;")
        elif self.tx_btn.isChecked():
            self.tx_state.setText("TX armed")
            self.tx_state.setStyleSheet("color: #ffb040;")
        else:
            self.tx_state.setText("")
        if self.tx_btn.isChecked() and time.monotonic() - self._last_msg_change > self.WATCHDOG_S:
            self.tx_btn.setChecked(False)
            self.tx.message.emit("FT: TX watchdog - same message for 6 minutes, transmit stopped")

    # -- band activity
    def _add_row(self, cells, color: str | None = None) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, text in enumerate(cells):
            it = QTableWidgetItem(text)
            if c in (1, 2, 3):
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if color:
                it.setBackground(QBrush(QColor(color)))
            self.table.setItem(r, c, it)
        while self.table.rowCount() > 600:
            self.table.removeRow(0)
        bar = self.table.verticalScrollBar()
        if bar.value() >= bar.maximum() - 3:
            self.table.scrollToBottom()

    def _add_separator(self, text: str) -> None:
        self._add_row(["", "", "", "", text], "#1e2a3a")

    def _decoded(self, results, s0: float, name: str) -> None:
        if name != self.eng.mode.name:
            return
        utc = time.strftime("%H%M%S", time.gmtime(s0))
        mycall = station()["call"].upper()
        self._add_separator(f"—— {time.strftime('%H:%M:%S', time.gmtime(s0))} ——")
        dx = self.dx_call.text().strip().upper()
        for d in results:
            words = d.text.split()
            color = None
            if mycall and words and words[0] == mycall:
                color = "#5a1e1e"                       # addressed to me
            elif words and words[0] == "CQ":
                color = "#1e4a2a"
            elif dx and dx in words:
                color = "#4a4a1e"
            self._add_row([utc, f"{d.snr:+d}", f"{d.dt:.1f}", f"{d.freq:.0f}", d.text], color)
            self.table.item(self.table.rowCount() - 1, 0).setData(Qt.UserRole, (s0, d.snr, d.freq))
            self._recent_dt = (self._recent_dt + [d.dt])[-60:]
            if self.autoseq.isChecked() and mycall and words and words[0] == mycall:
                self._auto_sequence(words, d, s0)

    # -- QSO logic
    def generate(self) -> None:
        st = station()
        my, grid = st["call"].upper() or "MYCALL", st["grid"][:4].upper()
        dx = self.dx_call.text().strip().upper() or "DXCALL"
        r = self.rpt.value()
        texts = [f"{dx} {my} {grid}".strip(), f"{dx} {my} {r:+03d}", f"{dx} {my} R{r:+03d}",
                 f"{dx} {my} RR73", f"{dx} {my} 73", f"CQ {my} {grid}".strip()]
        for e, t in zip(self.msgs, texts):
            e.blockSignals(True); e.setText(t); e.blockSignals(False)
        self._update_tx_message()

    def _select(self, i: int) -> None:
        self.msg_group.button(i).setChecked(True)
        self._update_tx_message()

    def _msg_edited(self, i: int) -> None:
        if self.msg_group.checkedId() == i:
            self._update_tx_message()

    def _update_tx_message(self) -> None:
        i = self.msg_group.checkedId()
        text = self.msgs[i].text().strip().upper() if i >= 0 else ""
        if text != self.eng.tx_message:
            self._last_msg_change = time.monotonic()
        self.eng.tx_message = text
        if i != 4:
            self._sent_73 = False

    def _macro(self, text: str) -> None:
        t = expand(text, {"CALL": self.dx_call.text().strip().upper(), "DXGRID": self.dx_grid.text().strip()})
        self.msgs[6].setText(t.upper())
        self._select(6)

    def _row_clicked(self, row: int, _col: int) -> None:
        msg_item, t_item = self.table.item(row, 4), self.table.item(row, 0)
        info = t_item.data(Qt.UserRole) if t_item else None
        if not msg_item or not info:
            return
        s0, snr, freq = info
        words = msg_item.text().split()
        mycall = station()["call"].upper()
        if not words:
            return
        if words[0] == "CQ":
            rest = words[1:]
            # "CQ DX K1ABC FN42" / "CQ 123 K1ABC": a modifier has no digit (or is all digits);
            # a callsign always mixes letters and digits
            if len(rest) > 1 and (rest[0].isdigit() or not any(ch.isdigit() for ch in rest[0])):
                rest = rest[1:]
            call = rest[0] if rest else ""
            grid = rest[1] if len(rest) > 1 and GRID_RE.match(rest[1]) else ""
            nxt = 0
        else:
            call = words[1] if len(words) > 1 else ""
            grid = words[2] if len(words) > 2 and GRID_RE.match(words[2]) else ""
            nxt = 0
            if words[0] == mycall and len(words) > 2:
                nxt = self._reply_for(words[2])
        if not call or call.startswith("<"):
            call = call.strip("<>")
        self.dx_call.setText(call)
        self.dx_grid.setText(grid)
        self.rpt.setValue(snr)
        self.generate()
        # answer in the other period
        even_slot = self.eng.slot_is_even(s0)
        (self.odd if even_slot else self.even).setChecked(True)
        if not self.hold.isChecked():
            self.tx_hz.setValue(int(freq))
        self._select(nxt)
        self.tx_btn.setChecked(True)

    @staticmethod
    def _reply_for(extra: str) -> int:
        """What to send next after they sent us 'extra'."""
        e = extra.upper()
        if e in ("RRR", "RR73"):
            return 4                    # 73
        if e == "73":
            return -1                   # QSO complete
        if RPT_RE.match(e):
            return 3 if e.startswith("R") else 2     # R-report -> RR73; report -> R+report
        return 1                        # grid (they answered our CQ) -> report

    def _auto_sequence(self, words, d, s0) -> None:
        dx = self.dx_call.text().strip().upper()
        their = words[1] if len(words) > 1 else ""
        extra = words[2] if len(words) > 2 else ""
        cur = self.msg_group.checkedId()
        if not dx or cur == 5:           # calling CQ: whoever answers becomes the DX
            if not their or their.startswith("<"):
                return
            self.dx_call.setText(their)
            self.dx_grid.setText(extra if GRID_RE.match(extra) else "")
            dx = their
        if their != dx:
            return
        self.rpt.setValue(d.snr)
        self.generate()
        nxt = self._reply_for(extra)
        if nxt == -1:
            if cur in (3, 4):
                self.tx_btn.setChecked(False)
                self.tx.message.emit(f"FT: QSO with {dx} complete")
            return
        (self.odd if self.eng.slot_is_even(s0) else self.even).setChecked(True)
        self._select(nxt)
        if not self.tx_btn.isChecked() and cur != 5:
            return
        self.tx_btn.setChecked(True)

    # -- transmit
    def _tx_toggled(self, on: bool) -> None:
        if on:
            if not self.tx.allowed("FT"):
                self.tx_btn.blockSignals(True); self.tx_btn.setChecked(False); self.tx_btn.blockSignals(False)
                return
            rx = self.get_rx()
            if self.radio.mode[rx] != "USB" or not self.radio.data[rx]:
                self.radio.set_mode(rx, "USB", data=True)
                self.tx.message.emit("FT: radio set to USB-D for transmitting")
            self._last_msg_change = time.monotonic()
        self.eng.tx_enabled = on
        self.tx_btn.setStyleSheet("background: #8a2020; color: white;" if on else "")

    def halt(self) -> None:
        self.tx_btn.setChecked(False)
        self.eng.halt()
        self.tx.stop_audio()

    def _tx_start(self, wave, message: str) -> None:
        def done():
            self.eng.tx_finished()
            if self.msg_group.checkedId() == 4 and not self._sent_73:
                self._sent_73 = True
                self.tx_btn.setChecked(False)       # 73 sent once: QSO done
        if not self.tx.send_audio(wave, "FT", done):
            self.eng.tx_finished()
            self.tx_btn.setChecked(False)
            return
        self._add_row([time.strftime("%H%M%S", time.gmtime(CLOCK.now())), "TX", "", f"{self.eng.tx_freq:.0f}",
                       message], "#5a3a10")
