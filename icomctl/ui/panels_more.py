# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Phase 4 panels: radio Functions (ATU, VOX, compressor, monitor, break-in, keyer, lock)
and Memories (store / recall / edit / CSV)."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QMessageBox, QPushButton, QSlider,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..memories import Memory, MemoryStore
from ..radio import RadioController
from .flow import FlowLayout
from .panels import _pair, _quiet, _toggle


def wpm(raw: int) -> int:
    """Keyer speed: 0-255 -> 6-48 WPM."""
    return round(6 + raw * 42 / 255)


def pitch_hz(raw: int) -> int:
    """CW pitch: 0-255 -> 300-900 Hz."""
    return round(300 + raw * 600 / 255)


class FunctionsPanel(QWidget):
    def __init__(self, radio: RadioController) -> None:
        super().__init__()
        self.radio = radio
        self.ctl: dict[str, QWidget] = {}
        flow = FlowLayout(self, margin=6, hspacing=10, vspacing=6)

        # ATU: on/off and TUNE (tuning shows until the radio reports it has finished)
        self.atu = _toggle("ATU", "Antenna tuner on/off")
        self.atu.toggled.connect(lambda on: radio.set_func("ATU", 1 if on else 0))
        self.tune = QPushButton("TUNE")
        self.tune.setToolTip("Start an ATU tune (the radio transmits a carrier briefly)")
        self.tune.clicked.connect(self._start_tune)
        self.ctl["ATU"] = self.atu
        box = QWidget(); h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.atu); h.addWidget(self.tune)
        flow.addWidget(box)
        self._tune_timer = QTimer(self)
        self._tune_timer.timeout.connect(lambda: radio.read_func("ATU", prio=2))
        self._tune_started = 0.0

        def toggle_level(name, text, tip, lvl_name, lvl_tip):
            b = _toggle(text, tip)
            b.toggled.connect(lambda on, n=name: radio.set_func(n, 1 if on else 0))
            s = QSlider(Qt.Horizontal); s.setRange(0, 255); s.setFixedWidth(80); s.setToolTip(lvl_tip)
            s.valueChanged.connect(lambda v, n=lvl_name: radio.set_func(n, v))
            self.ctl[name], self.ctl[lvl_name] = b, s
            w = QWidget(); hl = QHBoxLayout(w); hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(b); hl.addWidget(s)
            flow.addWidget(w)

        toggle_level("VOX", "VOX", "Voice-operated transmit", "VOX_GAIN", "VOX gain")
        toggle_level("COMP", "COMP", "Speech compressor", "COMP_LVL", "Compression level")
        toggle_level("MON", "MON", "Transmit monitor", "MON_LVL", "Monitor level")

        self.bkin = QComboBox()
        for v, t in ((0, "Off"), (1, "Semi"), (2, "Full")):
            self.bkin.addItem(t, v)
        self.bkin.currentIndexChanged.connect(lambda _i: radio.set_func("BKIN", self.bkin.currentData()))
        self.ctl["BKIN"] = self.bkin
        flow.addWidget(_pair("BK-IN", self.bkin))

        self.key_lbl, self.pitch_lbl = QLabel("— wpm"), QLabel("— Hz")
        for name, label, lbl, conv in (("KEY_SPEED", "Keyer", self.key_lbl, lambda v: f"{wpm(v)} wpm"),
                                       ("CW_PITCH", "Pitch", self.pitch_lbl, lambda v: f"{pitch_hz(v)} Hz")):
            s = QSlider(Qt.Horizontal); s.setRange(0, 255); s.setFixedWidth(90)
            s.valueChanged.connect(lambda v, n=name, l=lbl, c=conv: (l.setText(c(v)), radio.set_func(n, v)))
            self.ctl[name] = s
            lbl.setMinimumWidth(56)
            w = QWidget(); hl = QHBoxLayout(w); hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(QLabel(label)); hl.addWidget(s); hl.addWidget(lbl)
            flow.addWidget(w)

        self.lock = _toggle("LOCK", "Dial lock")
        self.lock.toggled.connect(lambda on: radio.set_func("LOCK", 1 if on else 0))
        self.ctl["LOCK"] = self.lock
        flow.addWidget(self.lock)
        radio.funcChanged.connect(self._from_radio)

    def _start_tune(self) -> None:
        self.radio.set_func("ATU", 2)
        self.tune.setText("TUNING…")
        self.tune.setEnabled(False)
        self._tune_started = time.monotonic()
        self._tune_timer.start(500)

    def _from_radio(self, name: str, value: int) -> None:
        if name == "ATU":
            if value == 2:
                return                                  # still tuning
            if self._tune_timer.isActive():
                self._tune_timer.stop()
                self.tune.setText("TUNE"); self.tune.setEnabled(True)
        elif self._tune_timer.isActive() and time.monotonic() - self._tune_started > 15:
            self._tune_timer.stop(); self.tune.setText("TUNE"); self.tune.setEnabled(True)
        w = self.ctl.get(name)
        if w is None:
            return
        if isinstance(w, QPushButton):
            _quiet(w, lambda: w.setChecked(bool(value)))
        elif isinstance(w, QSlider):
            if not w.isSliderDown():
                _quiet(w, lambda: w.setValue(value))
                if name == "KEY_SPEED":
                    self.key_lbl.setText(f"{wpm(value)} wpm")
                elif name == "CW_PITCH":
                    self.pitch_lbl.setText(f"{pitch_hz(value)} Hz")
        elif isinstance(w, QComboBox):
            i = w.findData(value)
            if i >= 0:
                _quiet(w, lambda: w.setCurrentIndex(i))


class MemoriesPanel(QWidget):
    """Store the active receiver's frequency/mode, recall by double-click, rename by
    editing the Name cell, import/export CSV."""

    COLS = ["Name", "MHz", "Mode", "FIL", "Note"]

    def __init__(self, store: MemoryStore, radio: RadioController, active_rx, open_radio=None) -> None:
        super().__init__()
        self.store, self.radio, self.active_rx = store, radio, active_rx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        bar = QWidget()
        flow = FlowLayout(bar, margin=0, hspacing=4, vspacing=4)
        for text, tip, fn in (("Store", "Save the active receiver's frequency and mode", self._store),
                              ("Recall", "Tune the active receiver to the selected memory", self._recall),
                              ("Delete", "Delete the selected memories", self._delete),
                              ("Import…", "Add memories from a CSV file", self._import),
                              ("Export…", "Save all memories to a CSV file", self._export)):
            b = QPushButton(text); b.setToolTip(tip); b.clicked.connect(fn)
            flow.addWidget(b)
        if open_radio is not None:
            b = QPushButton("Radio channels…")
            b.setToolTip("The IC-7760's own memory channels: read them, edit them, write them back, "
                         "and copy them to or from this list")
            b.clicked.connect(open_radio)
            flow.addWidget(b)
        lay.addWidget(bar)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setSortingEnabled(True)
        self.table.cellDoubleClicked.connect(self._double_click)
        self.table.itemChanged.connect(self._edited)
        self.table.setStyleSheet("QTableWidget { background: palette(base); gridline-color: palette(alternate-base); }")
        lay.addWidget(self.table, 1)
        self.refresh()

    def refresh(self) -> None:
        t = self.table
        t.blockSignals(True)
        t.setSortingEnabled(False)
        t.setRowCount(len(self.store.items))
        for row, m in enumerate(self.store.items):
            cells = [m.name, f"{m.freq_hz / 1e6:.6f}".rstrip("0").rstrip("."), m.mode_label, str(m.filter), m.note]
            for col, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setData(Qt.UserRole, row)              # index into the store, survives sorting
                if col in (1, 2, 3):
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                t.setItem(row, col, it)
        t.setSortingEnabled(True)
        t.blockSignals(False)

    def _selected(self) -> list[int]:
        rows = {self.table.item(i.row(), 0).data(Qt.UserRole) for i in self.table.selectedIndexes()}
        return sorted(rows)

    def _store(self) -> None:
        rx = self.active_rx()
        r = self.radio
        if not r.freq[rx]:
            return
        default = f"{r.freq[rx] / 1e6:.3f} {r.mode[rx] or ''}".strip()
        name, ok = QInputDialog.getText(self, "Store memory", "Name:", text=default)
        if not ok:
            return
        self.store.add(Memory(name=name.strip() or default, freq_hz=r.freq[rx], mode=r.mode[rx] or "USB",
                              data=r.data[rx], filter=r.filter[rx]))
        self.refresh()

    def recall(self, index: int) -> None:
        m = self.store.items[index]
        rx = self.active_rx()
        self.radio.set_freq(rx, m.freq_hz)
        if m.mode in ("LSB", "USB", "CW", "CW-R", "RTTY", "RTTY-R", "AM", "FM"):
            self.radio.set_mode(rx, m.mode, m.filter, data=m.data)

    def _recall(self) -> None:
        sel = self._selected()
        if sel:
            self.recall(sel[0])

    def _double_click(self, row: int, col: int) -> None:
        if col in (1, 2, 3):                 # name/note cells edit; the rest recall
            self.recall(self.table.item(row, 0).data(Qt.UserRole))

    def _edited(self, item: QTableWidgetItem) -> None:
        idx = item.data(Qt.UserRole)
        if idx is None or idx >= len(self.store.items):
            return
        m = self.store.items[idx]
        if item.column() == 0:
            m.name = item.text().strip() or m.name
        elif item.column() == 4:
            m.note = item.text().strip()
        self.store.save()

    def _delete(self) -> None:
        sel = self._selected()
        if not sel:
            return
        if QMessageBox.question(self, "Delete memories", f"Delete {len(sel)} memor{'y' if len(sel) == 1 else 'ies'}?") \
                != QMessageBox.Yes:
            return
        for i in reversed(sel):
            self.store.remove(i)
        self.refresh()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import memories", "", "CSV files (*.csv)")
        if path:
            n = self.store.import_csv(path)
            self.refresh()
            QMessageBox.information(self, "Import memories", f"Added {n} memories.")

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export memories", "memories.csv", "CSV files (*.csv)")
        if path:
            self.store.export_csv(path)
