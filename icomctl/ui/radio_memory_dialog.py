# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Read and program the IC-7760's own memory channels from the PC (CI-V 1A 00).

Read the 99 channels and the P1/P2 scan edges from the radio, edit them in the table, and write
only the changed ones back; each written channel is read back so the table shows what the
radio kept. Channels can be copied to and from the program's own memory list.
"""
from __future__ import annotations

import csv
import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QPushButton, QStyledItemDelegate,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import civ
from .. import radio_memory as rm
from ..memories import Memory

log = logging.getLogger("icomctl.memories")

MODES = ["USB", "LSB", "CW", "CW-R", "RTTY", "RTTY-R", "AM", "FM"]
# column: (title, choices or None for free text)
COLUMNS = [
    ("Ch", None), ("Name", None), ("Frequency (MHz)", None), ("Mode", MODES),
    ("DATA", rm.DATA_MODES), ("Filter", ["FIL1", "FIL2", "FIL3"]), ("Tone mode", rm.TONE_MODES),
    ("Tone (Hz)", [f"{t:.1f}" for t in rm.TONES]), ("TSQL (Hz)", [f"{t:.1f}" for t in rm.TONES]),
    ("Scan", ["", "SEL"]),
]
COL = {title: i for i, (title, _) in enumerate(COLUMNS)}
CHANGED = QColor(255, 200, 60, 90)
BAD = QColor(255, 60, 60, 110)


def cells(m: rm.RadioMemory | None) -> list[str]:
    if m is None:
        return ["?"] + [""] * (len(COLUMNS) - 1)
    if m.empty:
        return [m.label, "(empty)"] + [""] * (len(COLUMNS) - 2)
    fm = m.mode == "FM"
    return [m.label, m.name, f"{m.freq / 1e6:.6f}".rstrip("0").rstrip("."), m.mode,
            rm.DATA_MODES[m.data] if m.mode in rm.DATA_OK else "", f"FIL{m.filter}",
            m.tone_mode if fm else "", f"{m.tone:.1f}" if fm else "", f"{m.tsql:.1f}" if fm else "",
            "" if not m.select else "SEL" if m.select == 1 else f"SEL {m.select}"]


def apply_cell(m: rm.RadioMemory, col: int, text: str) -> None:
    """Change one field from the text typed or picked in the table (ValueError if unusable)."""
    t = text.strip()
    title = COLUMNS[col][0]
    if title == "Name":
        m.name = t[:rm.NAME_LEN]
    elif title == "Frequency (MHz)":
        m.freq = int(round(float(t.replace(",", ".")) * 1e6))
    elif title == "Mode":
        if t not in rm.MEM_MODE_CODES:
            raise ValueError(t)
        m.mode = t
        if t not in rm.DATA_OK:
            m.data = 0
        if t != "FM":
            m.tone_mode = ""
    elif title == "DATA":
        m.data = rm.DATA_MODES.index(t) if m.mode in rm.DATA_OK else 0
    elif title == "Filter":
        m.filter = int(t[-1])
    elif title == "Tone mode":
        m.tone_mode = rm.TONE_MODES[rm.TONE_MODES.index(t)] if m.mode == "FM" else ""
    elif title == "Tone (Hz)":
        m.tone = float(t)
    elif title == "TSQL (Hz)":
        m.tsql = float(t)
    elif title == "Scan":
        if m.channel in rm.SPECIAL:
            m.select = 0
        elif not t:
            m.select = 0
        elif t == "SEL" and not m.select:
            m.select = 1


class _ChoiceDelegate(QStyledItemDelegate):
    """Drop-down lists for the columns that have fixed choices."""

    def createEditor(self, parent, option, index):
        choices = COLUMNS[index.column()][1]
        if not choices:
            return super().createEditor(parent, option, index)
        box = QComboBox(parent)
        box.addItems(choices)
        box.setMaxVisibleItems(20)
        return box

    def setEditorData(self, editor, index):
        if isinstance(editor, QComboBox):
            i = editor.findText(index.data() or "")
            editor.setCurrentIndex(max(0, i))
            editor.showPopup()
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText())
        else:
            super().setModelData(editor, model, index)


class RadioMemoryDialog(QDialog):
    def __init__(self, radio, store=None, active_rx=None, on_store_changed=None, parent=None) -> None:
        super().__init__(parent)
        self.radio = radio
        self.store = store                      # the program's own memory list (memories.MemoryStore)
        self.active_rx = active_rx or (lambda: radio.selected)
        self.on_store_changed = on_store_changed or (lambda: None)
        self.setWindowTitle("IC-7760 memory channels")
        self.resize(1180, 640)
        self.orig: dict[int, rm.RadioMemory] = {}     # as on the radio
        self.edit: dict[int, rm.RadioMemory] = {}     # changed here
        self.bad: dict[int, str] = {}
        self._writing: set[int] = set()
        self._reading: set[int] = set()
        self.unreadable: dict[int, str] = {}           # reads the radio didn't answer
        self._filling = False

        read_btn = QPushButton("Read from radio")
        read_btn.setToolTip("Read all 99 channels and the P1/P2 scan edges from the IC-7760")
        read_btn.clicked.connect(self.read_all)
        self.status = QLabel("")
        top = QHBoxLayout()
        top.addWidget(read_btn)
        top.addWidget(self.status, 1)

        self.table = QTableWidget(len(rm.ALL_CHANNELS), len(COLUMNS))
        self.table.setHorizontalHeaderLabels([c[0] for c in COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setItemDelegate(_ChoiceDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(COL["Name"], QHeaderView.Stretch)
        self.table.itemChanged.connect(self._cell_edited)
        self.table.itemDoubleClicked.connect(self._start_empty)

        self.write_btn = QPushButton("Write changes to radio")
        self.write_btn.setMinimumWidth(self.write_btn.fontMetrics().horizontalAdvance(
            "Write changes to radio (101)") + 24)
        self.write_btn.clicked.connect(self.write_changes)
        buttons = [("Tune to channel", "Tune the active receiver to the selected channel", self.tune),
                   ("Copy from VFO", "Put the active receiver's frequency and mode in the selected "
                                     "channel", self.copy_from_vfo),
                   ("Clear channel", "Mark the selected channels to be cleared", self.clear_selected),
                   ("Undo changes", "Forget changes not yet written (selected channels, or all)",
                    self.undo)]
        if self.store is not None:
            buttons += [("To program list", "Add the selected channels to the program's own "
                                             "Memories list", self.to_program),
                        ("From program list…", "Put the program's Memories into empty channels, "
                                               "starting at the selected channel", self.from_program)]
        buttons += [("Export CSV…", "Save the channels to a CSV file", self.export_csv),
                    ("Import CSV…", "Load channels from a CSV file (then Write changes)",
                     self.import_csv)]
        bottom = QHBoxLayout()
        for text, tip, fn in buttons:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bottom.addWidget(b)
        bottom.addStretch(1)
        bottom.addWidget(self.write_btn)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bottom.addWidget(close)

        hint = QLabel("Double-click a cell to edit (an empty channel starts from the VFO). Changed "
                      "channels are highlighted and only they are written; each is read back "
                      "afterwards to show what the radio kept.")
        hint.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addWidget(hint)
        lay.addLayout(bottom)

        radio.memoryChannel.connect(self._on_channel)
        radio.memoryFailed.connect(self._on_failed)
        self._fill()
        if self._connected():
            self.read_all()

    # ------------------------------------------------------------ helpers
    def _connected(self) -> bool:
        return bool(self.radio.transport) and not getattr(self.radio, "halted", False)

    def _current(self, ch: int) -> rm.RadioMemory | None:
        return self.edit.get(ch) or self.orig.get(ch)

    def _selected_channels(self) -> list[int]:
        return sorted({rm.ALL_CHANNELS[i.row()] for i in self.table.selectedIndexes()})

    def _changed(self) -> list[int]:
        return [ch for ch, m in self.edit.items()
                if not (self.orig.get(ch) and m.same_as(self.orig[ch]))]

    def _update_status(self) -> None:
        n = len(self._changed())
        self.write_btn.setText(f"Write changes to radio ({n})" if n else "Write changes to radio")
        self.write_btn.setEnabled(n > 0)
        busy = len(self._reading) + len(self._writing)
        if busy:
            self.status.setText(f"Talking to the radio… {busy} channel(s) to go")
        elif not self._connected():
            self.status.setText("Not connected: connect to read or write the radio's channels "
                                "(CSV import/export still works)")
        elif self.unreadable:
            self.status.setText(f"{len(self.unreadable)} channel(s) didn't answer: "
                                f"Read from radio tries again")
        else:
            self.status.setText("")

    # ------------------------------------------------------------ table
    def _fill(self) -> None:
        for ch, m in self.radio.mem_cache.items():
            if ch not in self.orig:
                self.orig[ch] = m
        self._filling = True
        for ch in rm.ALL_CHANNELS:
            self._fill_row(ch)
        self._filling = False
        self._update_status()

    def _fill_row(self, ch: int) -> None:
        was = self._filling
        self._filling = True
        row = rm.ALL_CHANNELS.index(ch)
        m = self._current(ch)
        changed = ch in self.edit and not (self.orig.get(ch) and self.edit[ch].same_as(self.orig[ch]))
        bad = self.bad.get(ch)
        for col, text in enumerate(cells(m)):
            if col == 0 and m is None:
                text = rm.channel_label(ch)
            elif col == 1 and m is None:
                text = ("(reading…)" if ch in self._reading else
                        "(no answer)" if ch in self.unreadable else "(not read)")
            item = QTableWidgetItem(text)
            if col == 0 or m is None or m.empty:     # an empty channel: a double-click starts it
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if bad:
                item.setBackground(QBrush(BAD))
                item.setToolTip(bad)
            elif changed:
                item.setBackground(QBrush(CHANGED))
            if col == 0 and changed:
                f = QFont()
                f.setBold(True)
                item.setFont(f)
            self.table.setItem(row, col, item)
        self._filling = was

    def _start_empty(self, item: QTableWidgetItem) -> None:
        """Double-clicking an empty channel starts it from the active receiver."""
        ch = rm.ALL_CHANNELS[item.row()]
        m = self._current(ch)
        if m is None or not m.empty:
            return
        self._set_edit(self._from_vfo(m.copy()))

    def _from_vfo(self, m: rm.RadioMemory) -> rm.RadioMemory:
        """Frequency, mode, filter and DATA of the active receiver."""
        rx = self.active_rx()
        m.empty = False
        m.freq = self.radio.freq[rx] or 14_074_000
        m.mode = self.radio.mode[rx] if self.radio.mode[rx] in rm.MEM_MODE_CODES else "USB"
        m.filter = self.radio.filter[rx] if self.radio.filter[rx] in rm.FILTERS else 1
        m.data = 1 if self.radio.data[rx] and m.mode in rm.DATA_OK else 0
        if m.mode != "FM":
            m.tone_mode = ""
        return m

    def _set_edit(self, m: rm.RadioMemory) -> None:
        self.edit[m.channel] = m
        why = rm.validate(m)
        if why:
            self.bad[m.channel] = why
        else:
            self.bad.pop(m.channel, None)
        self._fill_row(m.channel)
        self._update_status()

    def _cell_edited(self, item: QTableWidgetItem) -> None:
        if self._filling:
            return
        ch, col = rm.ALL_CHANNELS[item.row()], item.column()
        cur = self._current(ch)
        if cur is None:
            return
        m = cur.copy()
        if m.empty:
            m = self._from_vfo(m)
        try:
            apply_cell(m, col, item.text())
        except (ValueError, IndexError):
            QMessageBox.warning(self, "Memory channels", f"Can't use '{item.text()}' for "
                                f"{COLUMNS[col][0]}.")
            self._fill_row(ch)
            return
        self._set_edit(m)

    # ------------------------------------------------------------ radio
    def read_all(self) -> None:
        if not self._connected():
            QMessageBox.information(self, "Memory channels", "Connect to the IC-7760 first.")
            return
        self.unreadable.clear()
        for ch in rm.ALL_CHANNELS:
            self._reading.add(ch)
            self.radio.read_memory_channel(ch)
        self._fill()

    def _on_failed(self, ch: int, why: str) -> None:
        """A channel read or write the radio refused (NG) or didn't answer."""
        if ch not in rm.ALL_CHANNELS:
            return
        if ch in self._writing:
            self._writing.discard(ch)
            self.bad[ch] = f"The radio refused this channel ({why})."
        elif ch in self._reading:
            self._reading.discard(ch)
            if why.startswith("rejected") and ch not in self.orig:
                # some Icoms answer NG for a blank channel instead of "channel FF"
                self.orig[ch] = rm.RadioMemory(ch)
            elif ch not in self.orig:
                self.unreadable[ch] = why
        self._fill_row(ch)
        self._update_status()

    def _on_channel(self, m: rm.RadioMemory) -> None:
        if m.channel not in rm.ALL_CHANNELS:
            return
        ch = m.channel
        self.unreadable.pop(ch, None)
        self._reading.discard(ch)
        self.orig[ch] = m
        e = self.edit.get(ch)
        if ch in self._writing:
            self._writing.discard(ch)
            if e is not None and not e.same_as(m):
                self.bad[ch] = ("The radio kept something different from what was written "
                                "(it may have refused part of the channel).")
                log.warning("memory ch %s: radio kept %s", m.label, m)
            else:
                self.edit.pop(ch, None)
                self.bad.pop(ch, None)
        elif e is not None and e.same_as(m):
            self.edit.pop(ch, None)
        self._fill_row(ch)
        self._update_status()

    def write_changes(self) -> None:
        todo = self._changed()
        if not todo:
            return
        if not self._connected():
            QMessageBox.information(self, "Memory channels", "Connect to the IC-7760 first.")
            return
        problems = [(ch, rm.validate(self.edit[ch])) for ch in todo]
        problems = [(ch, p) for ch, p in problems if p]
        if problems:
            lines = "\n".join(f"Channel {rm.channel_label(ch)}: {p}" for ch, p in problems[:10])
            QMessageBox.warning(self, "Memory channels", f"Fix these first:\n\n{lines}")
            return
        unread = [ch for ch in todo if ch not in self.orig]
        text = (f"Write {len(todo)} channel(s) to the IC-7760?\n\nThis replaces what is in those "
                f"channels on the radio.")
        if unread:
            text += f"\n\n{len(unread)} of them haven't been read from the radio yet."
        if QMessageBox.question(self, "Memory channels", text) != QMessageBox.Yes:
            return
        for ch in todo:
            self._writing.add(ch)
            self.radio.write_memory_channel(self.edit[ch])
        self._update_status()

    def clear_selected(self) -> None:
        chans = [ch for ch in self._selected_channels()
                 if (m := self._current(ch)) is not None and not m.empty]
        if not chans:
            return
        for ch in chans:
            self._set_edit(rm.RadioMemory(ch))
        self.status.setText(f"{len(chans)} channel(s) marked to clear: Write changes to send it")

    def undo(self) -> None:
        for ch in self._selected_channels() or list(self.edit):
            self.edit.pop(ch, None)
            self.bad.pop(ch, None)
        self._fill()

    def copy_from_vfo(self) -> None:
        chans = self._selected_channels()
        if not chans:
            return
        ch = chans[0]
        cur = self._current(ch) or rm.RadioMemory(ch)
        self._set_edit(self._from_vfo(cur.copy()))

    def tune(self) -> None:
        chans = self._selected_channels()
        m = self._current(chans[0]) if chans else None
        if m is None or m.empty:
            return
        rx = self.active_rx()
        self.radio.set_freq(rx, m.freq)
        if m.mode in civ.MODE_CODES:
            self.radio.set_mode(rx, m.mode, m.filter, bool(m.data))

    # ------------------------------------------------------------ the program's own list
    def to_program(self) -> None:
        """Add the selected (non-empty) channels to the program's Memories list."""
        if self.store is None:
            return
        have = {(x.freq_hz, x.mode, x.name) for x in self.store.items}
        n = 0
        for ch in self._selected_channels():
            m = self._current(ch)
            if m is None or m.empty:
                continue
            f = rm.to_app_fields(m)
            if (f["freq_hz"], f["mode"], f["name"]) in have:
                continue
            self.store.items.append(Memory(**f))
            have.add((f["freq_hz"], f["mode"], f["name"]))
            n += 1
        if n:
            self.store.save()
            self.on_store_changed()
        self.status.setText(f"Added {n} channel(s) to the program's Memories list" if n else
                            "Nothing new to add: select channels that have something in them")

    def from_program(self) -> None:
        """Put the program's memories into empty radio channels (1-99), in order, starting at
        the selected channel. Nothing is written until Write changes."""
        if self.store is None or not self.store.items:
            QMessageBox.information(self, "Memory channels", "The program's Memories list is empty.")
            return
        if any(ch not in self.orig for ch in rm.CHANNELS):
            QMessageBox.information(self, "Memory channels",
                                    "Read the channels from the radio first, so only empty ones "
                                    "are used.")
            return
        sel = [c for c in self._selected_channels() if c in rm.CHANNELS]
        start = sel[0] if sel else 1
        free = [c for c in rm.CHANNELS if c >= start
                and (m := self._current(c)) is not None and m.empty]
        on_radio = {(m.freq, m.mode) for c in rm.CHANNELS
                    if (m := self._current(c)) is not None and not m.empty}
        todo = [x for x in self.store.items if (int(x.freq_hz), x.mode) not in on_radio]
        if not todo:
            QMessageBox.information(self, "Memory channels",
                                    "All the program's memories are already in the radio's channels.")
            return
        if not free:
            QMessageBox.information(self, "Memory channels",
                                    f"No empty channels from {start} up.")
            return
        n = min(len(todo), len(free))
        more = f"\n\nOnly {n} of {len(todo)} fit." if n < len(todo) else ""
        if QMessageBox.question(
                self, "Memory channels",
                f"Put {n} of the program's memories into empty channels {free[0]}-{free[n - 1]}?"
                f"{more}\n\nNames are cut to {rm.NAME_LEN} characters. Nothing is sent until "
                f"Write changes to radio.") != QMessageBox.Yes:
            return
        for x, ch in zip(todo, free):
            self._set_edit(rm.from_app(x, ch))
        self.table.scrollToItem(self.table.item(rm.ALL_CHANNELS.index(free[0]), 0))

    # ------------------------------------------------------------ CSV
    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export memory channels", "IC-7760 memories.csv",
                                              "CSV (*.csv)")
        if not path:
            return
        n = self.write_csv(path)
        self.status.setText(f"Exported {n} channel(s)")

    def write_csv(self, path: str) -> int:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=rm.CSV_FIELDS)
            w.writeheader()
            n = 0
            for ch in rm.ALL_CHANNELS:
                m = self._current(ch)
                if m is not None and not m.empty:
                    w.writerow(rm.to_row(m))
                    n += 1
        return n

    def import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import memory channels", "", "CSV (*.csv)")
        if not path:
            return
        n, skipped = self.read_csv(path)
        self.status.setText(f"Imported {n} channel(s)" + (f", skipped {skipped}" if skipped else "")
                            + ": check them, then Write changes to radio")

    def read_csv(self, path: str) -> tuple[int, int]:
        n, skipped = 0, 0
        with open(path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                try:
                    m = rm.from_row(row)
                except (KeyError, ValueError):
                    skipped += 1
                    continue
                if m.channel not in rm.ALL_CHANNELS:
                    skipped += 1
                    continue
                cur = self.orig.get(m.channel)
                if cur is not None and not cur.empty and not m.empty:
                    m.extra = cur.extra                # keep bytes the program doesn't edit
                self._set_edit(m)
                n += 1
        self._fill()
        return n, skipped

    def closeEvent(self, e) -> None:
        if self._changed() and QMessageBox.question(
                self, "Memory channels", "Some changes haven't been written to the radio. "
                "Close anyway?") != QMessageBox.Yes:
            e.ignore()
            return
        try:
            self.radio.memoryChannel.disconnect(self._on_channel)
            self.radio.memoryFailed.disconnect(self._on_failed)
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(e)
