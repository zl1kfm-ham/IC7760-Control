"""The IC-9700's own memory channels in the main window.

* VfoMemBar - VFO / MEM switch and channel up/down for one receiver (in its receiver strip).
* RadioMemoriesPanel - the "Memories" panel: the channels of the band the active receiver is
  on, read from the radio; double-click recalls one on that receiver.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import radio_memory as rm
from ..radio import RadioController


def _programmed(radio: RadioController, bank: int) -> list[rm.RadioMemory]:
    return [m for (b, _ch), m in sorted(radio.mem_cache.items()) if b == bank and not m.empty]


def _fmt(m: rm.RadioMemory) -> str:
    return f"{m.freq / 1e6:.4f}".rstrip("0").rstrip(".")


class VfoMemBar(QWidget):
    """VFO | MEM  ◀ ▶  M12 Klondyke - for one receiver."""

    def __init__(self, rx: int, radio: RadioController) -> None:
        super().__init__()
        self.rx, self.radio = rx, radio
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(3)
        self.vfo = QPushButton("VFO")
        self.mem = QPushButton("MEM")
        grp = QButtonGroup(self)
        for b, tip in ((self.vfo, "VFO mode on this receiver's band"),
                       (self.mem, "Memory mode on this receiver's band (the radio's own channels)")):
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setFixedWidth(46)
            grp.addButton(b)
            h.addWidget(b)
        grp.setExclusive(True)
        self.vfo.setChecked(True)
        self.vfo.clicked.connect(lambda: radio.set_vfo_mode(rx))
        self.mem.clicked.connect(lambda: radio.set_memory_channel(rx, radio.mem_channel[rx] or None))
        self.down = QPushButton("◀")
        self.up = QPushButton("▶")
        for b, step in ((self.down, -1), (self.up, 1)):
            b.setFixedWidth(28)
            b.setToolTip("Previous / next programmed memory channel")
            b.clicked.connect(lambda _c=False, s=step: self.step(s))
            h.addWidget(b)
        self.label = QLabel("")
        self.label.setMinimumWidth(130)
        h.addWidget(self.label)
        radio.memModeChanged.connect(self._on_mode)
        radio.memoryChannel.connect(lambda _m: self._show())
        radio.freqChanged.connect(lambda r, _hz: self._show() if r == rx else None)
        self._show()

    def step(self, d: int) -> None:
        bank = self.radio.memory_bank(self.rx)
        if bank is None:
            return
        chans = [m.channel for m in _programmed(self.radio, bank) if m.channel in rm.CHANNELS]
        cur = self.radio.mem_channel[self.rx]
        if chans:
            later = [c for c in chans if (c > cur if d > 0 else c < cur)]
            ch = (min(later) if d > 0 else max(later)) if later else (chans[0] if d > 0 else chans[-1])
        else:
            ch = min(99, max(1, (cur or 0) + d))
        self.radio.set_memory_channel(self.rx, ch)

    def _on_mode(self, rx: int, mem: bool, _ch: int) -> None:
        if rx == self.rx:
            (self.mem if mem else self.vfo).setChecked(True)
            self._show()

    def _show(self) -> None:
        rx = self.rx
        if not self.radio.mem_mode[rx]:
            self.label.setText("")
            return
        ch = self.radio.mem_channel[rx]
        bank = self.radio.memory_bank(rx)
        m = self.radio.mem_cache.get((bank, ch)) if bank else None
        name = (m.name if m and not m.empty else "(empty)") if m else ""
        self.label.setText(f"M{ch:02d}  {name}" if ch else "MEM")


class RadioMemoriesPanel(QWidget):
    COLS = ["Ch", "Name", "MHz", "Mode", "Dup", "Tone"]

    def __init__(self, radio: RadioController, active_rx, open_editor) -> None:
        super().__init__()
        self.radio, self.active_rx = radio, active_rx
        self._asked: set[int] = set()          # banks already read since connecting
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.title = QLabel("")
        top.addWidget(self.title, 1)
        for text, tip, fn in (("Read", "Read this band's channels from the radio", self.read_band),
                              ("Edit…", "Program the radio's memory channels", open_editor),
                              ("VFO", "Back to VFO mode on this receiver",
                               lambda: radio.set_vfo_mode(self.active_rx()))):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            top.addWidget(b)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Interactive)     # Name
        self.table.setColumnWidth(1, 120)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)     # MHz (bold rows are wider)
        self.table.setColumnWidth(2, 90)
        hh.setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(self._recall)
        self.table.setToolTip("Double-click a channel to recall it on the active receiver")
        self.table.setStyleSheet("QTableWidget { background: palette(base); "
                                 "gridline-color: palette(alternate-base); }")
        lay.addWidget(self.table, 1)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        self._bank = None
        radio.memoryChannel.connect(self._on_channel)
        radio.selectedChanged.connect(lambda _rx: self.refresh())
        radio.freqChanged.connect(lambda _rx, _hz: self.refresh(only_if_band_changed=True))
        radio.connected.connect(lambda _s: (self._asked.clear(), self.refresh()))
        radio.disconnected.connect(lambda _s: self.refresh())
        radio.memModeChanged.connect(lambda *_a: self._mark_current())
        self.refresh()

    def _connected(self) -> bool:
        return bool(self.radio.transport) and not getattr(self.radio, "halted", False)

    def set_active(self) -> None:
        self.refresh()

    def read_band(self) -> None:
        bank = self.radio.memory_bank(self.active_rx())
        if bank is None or not self._connected():
            return
        self._asked.add(bank)
        for ch in rm.ALL_CHANNELS:
            self.radio.read_memory_channel(bank, ch)
        self.hint.setText("Reading the channels from the radio…")

    def refresh(self, only_if_band_changed: bool = False) -> None:
        rx = self.active_rx()
        bank = self.radio.memory_bank(rx)
        if only_if_band_changed and bank == self._bank:
            return
        self._bank = bank
        side = "SUB" if rx else "MAIN"
        if bank is None:
            self.title.setText(f"{side}: not on a band with memories")
            self.table.setRowCount(0)
            return
        self.title.setText(f"{rm.BANDS[bank][0]} memory channels ({side})")
        if self._connected() and bank not in self._asked and not _programmed(self.radio, bank):
            self.read_band()                       # first look at this band: read it
        self._fill()

    def _on_channel(self, m: rm.RadioMemory) -> None:
        if m.bank == self._bank:
            self._fill()
            if m.channel == 99:
                self.hint.setText("")

    def _fill(self) -> None:
        mems = _programmed(self.radio, self._bank) if self._bank else []
        t = self.table
        t.setRowCount(len(mems))
        for row, m in enumerate(mems):
            tone = {"Tone": f"T {m.tone:.1f}", "TSQL": f"TSQL {m.tsql:.1f}",
                    "DTCS": f"D{m.dtcs:03d}"}.get(m.tone_mode, m.tone_mode)
            for col, text in enumerate((rm.channel_label(m.channel), m.name, _fmt(m), m.mode + ("-D" if m.data else ""),
                                        m.duplex, tone)):
                it = QTableWidgetItem(text)
                it.setData(Qt.UserRole, m.channel)
                t.setItem(row, col, it)
        if not mems and self._connected() and not self.hint.text():
            self.hint.setText("No channels read yet: press Read.")
        elif not self._connected():
            self.hint.setText("Connect to the radio to see its memory channels.")
        self._mark_current()

    def _mark_current(self) -> None:
        rx = self.active_rx()
        cur = self.radio.mem_channel[rx] if self.radio.mem_mode[rx] else 0
        for row in range(self.table.rowCount()):
            it = self.table.item(row, 0)
            if it is not None:
                f = it.font()
                f.setBold(it.data(Qt.UserRole) == cur)
                for col in range(self.table.columnCount()):
                    c = self.table.item(row, col)
                    if c is not None:
                        c.setFont(f)

    def _recall(self, row: int, _col: int) -> None:
        it = self.table.item(row, 0)
        if it is not None:
            self.radio.set_memory_channel(self.active_rx(), it.data(Qt.UserRole))


class ScanBar(QWidget):
    """SCAN ▾ (programmed / fine / ΔF / memory / select memory, ΔF span, resume) and STOP,
    for one receiver's band."""

    def __init__(self, rx: int, radio: RadioController) -> None:
        super().__init__()
        from PySide6.QtGui import QAction, QActionGroup
        from PySide6.QtWidgets import QMenu, QToolButton
        self.rx, self.radio = rx, radio
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(3)
        self.scan = QToolButton()
        self.scan.setText("SCAN")
        self.scan.setPopupMode(QToolButton.InstantPopup)
        self.scan.setToolTip("Start a scan on this receiver's band")
        menu = QMenu(self.scan)
        vfo_hdr = menu.addAction("VFO mode")
        vfo_hdr.setEnabled(False)
        for kind in ("prog", "fine", "delta"):
            menu.addAction(radio.SCANS[kind][0]).triggered.connect(
                lambda _c=False, k=kind: radio.start_scan(rx, k))
        span = menu.addMenu("ΔF span")
        grp = QActionGroup(span)
        for code, text in radio.DELTA_SPANS.items():
            a = QAction(text, span, checkable=True)
            a.setChecked(code == radio.delta_span)
            a.triggered.connect(lambda _c=False, c=code: radio.set_delta_span(c))
            grp.addAction(a)
            span.addAction(a)
        menu.addSeparator()
        mem_hdr = menu.addAction("Memory mode")
        mem_hdr.setEnabled(False)
        for kind in ("mem", "sel"):
            menu.addAction(radio.SCANS[kind][0]).triggered.connect(
                lambda _c=False, k=kind: radio.start_scan(rx, k))
        menu.addSeparator()
        resume = QAction("Resume after a signal", menu, checkable=True)
        resume.setChecked(radio.scan_resume)
        resume.setToolTip("On: the scan carries on after a signal; off: it stops on the signal")
        resume.triggered.connect(radio.set_scan_resume)
        menu.addAction(resume)
        menu.addSeparator()
        menu.addAction("Scan edges and SEL channels…").triggered.connect(self._edges_help)
        self.scan.setMenu(menu)
        h.addWidget(self.scan)
        self.stop = QPushButton("STOP")
        self.stop.setToolTip("Stop the scan")
        self.stop.setFixedWidth(52)
        self.stop.clicked.connect(lambda: radio.stop_scan(rx))
        h.addWidget(self.stop)
        self.state = QLabel("")
        h.addWidget(self.state)
        radio.scanChanged.connect(self._on_scan)
        self._on_scan(rx, radio.scanning[rx])

    def _on_scan(self, rx: int, name: str) -> None:
        if rx != self.rx:
            return
        self.state.setText(name)
        self.stop.setEnabled(bool(name))
        self.stop.setStyleSheet("QPushButton { background: #c0392b; color: white; }" if name else "")

    def _edges_help(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(
            self, "Scan edges",
            "Programmed scan runs between a band's scan edges: the pairs 1A/1B, 2A/2B and 3A/3B, "
            "kept with the memory channels (after channel 99) in Radio > Memory channels. "
            "Which pair the scan uses is chosen on the radio.\n\n"
            "Select memory scan only visits channels marked SEL in the Scan column there.\n\n"
            "ΔF scan sweeps around the VFO frequency by the ΔF span.")
