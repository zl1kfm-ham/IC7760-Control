"""Program the IC-9700's own memory channels from the PC (CI-V 1A 00).

Read a band's 99 channels from the radio, edit them in the table, and write only the changed
ones back; each written channel is read back so the table shows what the radio kept.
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

log = logging.getLogger("icomctl.memories")

MODES = ["FM", "DV", "USB", "LSB", "AM", "CW", "CW-R", "RTTY", "RTTY-R", "DD"]
# column: (title, choices or None for free text)
COLUMNS = [
    ("Ch", None), ("Name", None), ("Frequency (MHz)", None), ("Mode", MODES), ("DATA", ["", "DATA"]),
    ("Filter", ["FIL1", "FIL2", "FIL3"]), ("Duplex", ["", "-", "+"]), ("Offset (MHz)", None),
    ("Tone mode", rm.TONE_MODES), ("Tone (Hz)", [f"{t:.1f}" for t in rm.TONES]),
    ("TSQL (Hz)", [f"{t:.1f}" for t in rm.TONES]), ("DTCS", [f"{c:03d}" for c in rm.DTCS_CODES]),
    ("DTCS pol", list(rm.POLARITY_CODES)), ("Scan", ["", "SEL"]), ("UR", None), ("R1", None),
    ("R2", None),
]
COL = {title: i for i, (title, _) in enumerate(COLUMNS)}
CHANGED = QColor(255, 200, 60, 90)
BAD = QColor(255, 60, 60, 110)


def cells(m: rm.RadioMemory | None) -> list[str]:
    if m is None:
        return ["?"] + [""] * (len(COLUMNS) - 1)
    if m.empty:
        return [rm.channel_label(m.channel), "(empty)"] + [""] * (len(COLUMNS) - 2)
    return [rm.channel_label(m.channel), m.name, f"{m.freq / 1e6:.6f}".rstrip("0").rstrip("."), m.mode,
            "DATA" if m.data else "", f"FIL{m.filter}", m.duplex,
            f"{m.offset / 1e6:.6f}".rstrip("0").rstrip(".") if m.offset else "",
            m.tone_mode, f"{m.tone:.1f}", f"{m.tsql:.1f}", f"{m.dtcs:03d}", m.polarity,
            "" if not m.select else "SEL" if m.select == 1 else f"SEL {m.select}",
            m.ur, m.r1, m.r2]


def apply_cell(m: rm.RadioMemory, col: int, text: str) -> None:
    """Change one field from the text typed or picked in the table (ValueError if unusable)."""
    t = text.strip()
    title = COLUMNS[col][0]
    if title == "Name":
        m.name = t[:16]
    elif title == "Frequency (MHz)":
        m.freq = int(round(float(t.replace(",", ".")) * 1e6))
    elif title == "Mode":
        m.mode = t
    elif title == "DATA":
        m.data = t == "DATA"
    elif title == "Filter":
        m.filter = int(t[-1])
    elif title == "Duplex":
        m.duplex = t
    elif title == "Offset (MHz)":
        m.offset = int(round(float(t.replace(",", ".") or 0) * 1e6))
    elif title == "Tone mode":
        m.tone_mode = t
    elif title == "Tone (Hz)":
        m.tone = float(t)
    elif title == "TSQL (Hz)":
        m.tsql = float(t)
    elif title == "DTCS":
        m.dtcs = int(t)
    elif title == "DTCS pol":
        m.polarity = t
    elif title == "Scan":
        # select-memory scan mark (the channel record's SEL byte; other values kept)
        if not t:
            m.select = 0
        elif t == "SEL" and not m.select:
            m.select = 1
    elif title in ("UR", "R1", "R2"):
        setattr(m, title.lower(), t.upper()[:8])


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
    def __init__(self, radio, parent=None) -> None:
        super().__init__(parent)
        self.radio = radio
        self.setWindowTitle("IC-9700 memory channels")
        self.resize(1250, 640)
        self.orig: dict[int, dict[int, rm.RadioMemory]] = {b: {} for b in rm.BANDS}   # as on the radio
        self.edit: dict[int, dict[int, rm.RadioMemory]] = {b: {} for b in rm.BANDS}   # changed here
        self.bad: dict[tuple[int, int], str] = {}
        self._writing: set[tuple[int, int]] = set()
        self._reading: set[tuple[int, int]] = set()
        self.unreadable: dict[tuple[int, int], str] = {}   # reads the radio refused
        self._filling = False

        self.band = QComboBox()
        for b, (name, lo, hi) in rm.BANDS.items():
            self.band.addItem(f"{name}  ({lo / 1e6:g}-{hi / 1e6:g} MHz)", b)
        self.band.currentIndexChanged.connect(self._fill)
        read_btn = QPushButton("Read band from radio")
        read_btn.clicked.connect(self.read_band)
        read_all = QPushButton("Read all bands")
        read_all.clicked.connect(lambda: [self.read_band(b) for b in rm.BANDS])
        self.status = QLabel("")
        top = QHBoxLayout()
        for w in (QLabel("Band:"), self.band, read_btn, read_all):
            top.addWidget(w)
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
        for title, width in (("Name", 170), ("UR", 95), ("R1", 95), ("R2", 95)):
            hh.setSectionResizeMode(COL[title], QHeaderView.Interactive)
            self.table.setColumnWidth(COL[title], width)
        hh.setStretchLastSection(True)
        self.table.itemChanged.connect(self._cell_edited)
        self.table.itemDoubleClicked.connect(self._start_empty)

        self.write_btn = QPushButton("Write changes to radio")
        self.write_btn.clicked.connect(self.write_changes)
        buttons = [("Tune to channel", self.tune), ("Copy from VFO", self.copy_from_vfo),
                   ("Clear channel", self.clear_selected), ("Undo changes", self.undo),
                   ("Export CSV…", self.export_csv), ("Import CSV…", self.import_csv)]
        bottom = QHBoxLayout()
        for text, fn in buttons:
            b = QPushButton(text)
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
            self.read_band()

    # ------------------------------------------------------------ helpers
    def _connected(self) -> bool:
        return bool(self.radio.transport) and not getattr(self.radio, "halted", False)

    def _bank(self) -> int:
        return self.band.currentData()

    def _current(self, bank: int, ch: int) -> rm.RadioMemory | None:
        return self.edit[bank].get(ch) or self.orig[bank].get(ch)

    def _selected_channels(self) -> list[int]:
        return sorted({rm.ALL_CHANNELS[i.row()] for i in self.table.selectedIndexes()})

    def _changed(self) -> list[tuple[int, int]]:
        return [(b, ch) for b in rm.BANDS for ch, m in self.edit[b].items()
                if not (self.orig[b].get(ch) and m.same_as(self.orig[b][ch]))]

    def _update_status(self) -> None:
        n = len(self._changed())
        self.write_btn.setText(f"Write changes to radio ({n})" if n else "Write changes to radio")
        self.write_btn.setEnabled(n > 0)
        busy = len(self._reading) + len(self._writing)
        if busy:
            self.status.setText(f"Talking to the radio… {busy} channel(s) to go")
        elif not self._connected():
            self.status.setText("Not connected: connect to edit the radio's channels "
                                "(CSV import/export still works)")
        else:
            self.status.setText("")

    # ------------------------------------------------------------ table
    def _fill(self) -> None:
        bank = self._bank()
        # channels the main window already read (Memories panel) count as read
        for (b, ch), m in self.radio.mem_cache.items():
            if b == bank and ch not in self.orig[bank]:
                self.orig[bank][ch] = m
        unread = [c for c in rm.ALL_CHANNELS
                  if c not in self.orig[bank] and (bank, c) not in self.unreadable]
        if self._connected() and unread and not any(k[0] == bank for k in self._reading):
            # a band not read yet: read it now. (Unread rows can't be edited, so before
            # this switching to 70 cm or 23 cm showed rows nothing could be typed into.)
            self.read_band(bank)
        self._filling = True
        for ch in rm.ALL_CHANNELS:
            self._fill_row(bank, ch)
        self._filling = False
        self._update_status()

    def _fill_row(self, bank: int, ch: int) -> None:
        if bank != self._bank():
            return
        was = self._filling
        self._filling = True
        row = rm.ALL_CHANNELS.index(ch)
        m = self._current(bank, ch)
        changed = ch in self.edit[bank] and not (self.orig[bank].get(ch)
                                                 and self.edit[bank][ch].same_as(self.orig[bank][ch]))
        bad = self.bad.get((bank, ch))
        for col, text in enumerate(cells(m)):
            if col == 0 and m is None:
                text = rm.channel_label(ch)
            elif col == 1 and m is None:
                text = ("(reading…)" if (bank, ch) in self._reading else
                        "(radio refused)" if (bank, ch) in self.unreadable else "(not read)")
            item = QTableWidgetItem(text)
            if col == 0 or (m is None):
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
            if m is not None and m.empty:          # a double-click starts it (_start_empty)
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, col, item)
        self._filling = was

    def _start_empty(self, item: QTableWidgetItem) -> None:
        """Double-clicking an empty channel starts it from the VFO (or the band's start)."""
        bank, ch = self._bank(), rm.ALL_CHANNELS[item.row()]
        m = self._current(bank, ch)
        if m is None or not m.empty:
            return
        self._set_edit(self._from_vfo(m.copy()) or self._new(bank, ch))

    def _new(self, bank: int, ch: int) -> rm.RadioMemory:
        lo = rm.BANDS[bank][1]
        return rm.RadioMemory(bank, ch, empty=False, freq=lo + 500_000, mode="FM")

    def _from_vfo(self, m: rm.RadioMemory) -> rm.RadioMemory | None:
        """Frequency, mode, filter and DATA of whichever side is on this band."""
        for rx in (self.radio.selected, 1 - self.radio.selected):
            hz = self.radio.freq[rx]
            if rm.band_of(hz) == m.bank:
                m.empty = False
                m.freq = hz
                m.mode = self.radio.mode[rx] if self.radio.mode[rx] in civ.MODE_CODES else "FM"
                m.filter = self.radio.filter[rx] if self.radio.filter[rx] in rm.FILTERS else 1
                m.data = bool(self.radio.data[rx])
                return m
        return None

    def _set_edit(self, m: rm.RadioMemory) -> None:
        self.edit[m.bank][m.channel] = m
        self.bad[(m.bank, m.channel)] = rm.validate(m) or ""
        if not self.bad[(m.bank, m.channel)]:
            del self.bad[(m.bank, m.channel)]
        self._fill_row(m.bank, m.channel)
        self._update_status()

    def _cell_edited(self, item: QTableWidgetItem) -> None:
        if self._filling:
            return
        bank, ch, col = self._bank(), rm.ALL_CHANNELS[item.row()], item.column()
        cur = self._current(bank, ch)
        if cur is None:
            return
        m = cur.copy()
        if m.empty:
            m = self._from_vfo(m) or self._new(bank, ch)
        try:
            apply_cell(m, col, item.text())
        except (ValueError, IndexError):
            QMessageBox.warning(self, "Memory channels", f"Can't use '{item.text()}' for "
                                f"{COLUMNS[col][0]}.")
            self._fill_row(bank, ch)
            return
        other = rm.band_of(m.freq)
        if COLUMNS[col][0] == "Frequency (MHz)" and other is not None and other != bank:
            self._fill_row(bank, ch)               # this band's row stays as it was
            self._move_to_band(m, other)
            return
        self._set_edit(m)

    def _move_to_band(self, m: rm.RadioMemory, bank: int) -> None:
        """A frequency typed into another band's table: the IC-9700 keeps 99 channels per
        band, so offer the same channel number in the right band (or its first free one)."""
        name = rm.BANDS[bank][0]
        known = self.orig[bank]

        def free(c):
            cur = self.edit[bank].get(c) or known.get(c)
            return cur is not None and cur.empty
        ch = m.channel if (m.channel in rm.CHANNELS and free(m.channel)) else \
            next((c for c in rm.CHANNELS if free(c)), None)
        if ch is None:
            if len(known) < len(rm.ALL_CHANNELS):
                QMessageBox.information(self, "Memory channels",
                                        f"{m.freq / 1e6:g} MHz is a {name} frequency. The {name} "
                                        f"channels are being read from the radio: try again when "
                                        f"they're in.")
                self.band.setCurrentIndex(self.band.findData(bank))
            else:
                QMessageBox.information(self, "Memory channels", f"All {name} channels are in use.")
            return
        if QMessageBox.question(
                self, "Memory channels",
                f"{m.freq / 1e6:g} MHz is a {name} frequency. The IC-9700 keeps separate memory "
                f"channels for each band.\n\nPut it in {name} channel {ch}?") != QMessageBox.Yes:
            return
        m.bank, m.channel = bank, ch
        self.band.setCurrentIndex(self.band.findData(bank))
        self._set_edit(m)
        self.table.selectRow(rm.ALL_CHANNELS.index(ch))
        self.table.scrollToItem(self.table.item(rm.ALL_CHANNELS.index(ch), 0))

    # ------------------------------------------------------------ radio
    def read_band(self, bank: int | None = None) -> None:
        if not self._connected():
            QMessageBox.information(self, "Memory channels", "Connect to the IC-9700 first.")
            return
        bank = bank or self._bank()
        for ch in rm.ALL_CHANNELS:
            self._reading.add((bank, ch))
            self.radio.read_memory_channel(bank, ch)
        self._update_status()

    def _on_failed(self, bank: int, ch: int, why: str) -> None:
        """A channel read or write the radio refused (NG) or didn't answer."""
        key = (bank, ch)
        if key in self._writing:
            self._writing.discard(key)
            self.bad[key] = f"The radio refused this channel ({why})."
        elif key in self._reading:
            self._reading.discard(key)
            self.unreadable[key] = why
        self._fill_row(bank, ch)
        self._update_status()

    def _on_channel(self, m: rm.RadioMemory) -> None:
        if m.bank not in rm.BANDS:
            return
        self.unreadable.pop((m.bank, m.channel), None)
        key = (m.bank, m.channel)
        self._reading.discard(key)
        self.orig[m.bank][m.channel] = m
        e = self.edit[m.bank].get(m.channel)
        if key in self._writing:
            self._writing.discard(key)
            if e is not None and not e.same_as(m):
                self.bad[key] = ("The radio kept something different from what was written "
                                 "(it may have refused the channel).")
                log.warning("memory %s ch %d: radio kept %s", m.band_name, m.channel, m)
            else:
                self.edit[m.bank].pop(m.channel, None)
                self.bad.pop(key, None)
        elif e is not None and e.same_as(m):
            self.edit[m.bank].pop(m.channel, None)
        self._fill_row(m.bank, m.channel)
        self._update_status()

    def write_changes(self) -> None:
        todo = self._changed()
        if not todo:
            return
        if not self._connected():
            QMessageBox.information(self, "Memory channels", "Connect to the IC-9700 first.")
            return
        problems = [(k, rm.validate(self.edit[k[0]][k[1]])) for k in todo]
        problems = [(k, p) for k, p in problems if p]
        if problems:
            lines = "\n".join(f"{rm.BANDS[b][0]} ch {ch}: {p}" for (b, ch), p in problems[:10])
            QMessageBox.warning(self, "Memory channels", f"Fix these first:\n\n{lines}")
            return
        unread = [k for k in todo if k not in {(b, c) for b in rm.BANDS for c in self.orig[b]}]
        text = (f"Write {len(todo)} channel(s) to the IC-9700?\n\nThis replaces what is in those "
                f"channels on the radio.")
        if unread:
            text += f"\n\n{len(unread)} of them haven't been read from the radio yet."
        if QMessageBox.question(self, "Memory channels", text) != QMessageBox.Yes:
            return
        for b, ch in todo:
            self._writing.add((b, ch))
            self.radio.write_memory_channel(self.edit[b][ch])
        self._update_status()

    def clear_selected(self) -> None:
        bank = self._bank()
        chans = [ch for ch in self._selected_channels()
                 if (m := self._current(bank, ch)) is not None and not m.empty]
        if not chans:
            return
        for ch in chans:
            self._set_edit(rm.RadioMemory(bank, ch))
        self.status.setText(f"{len(chans)} channel(s) marked to clear: Write changes to send it")

    def undo(self) -> None:
        bank = self._bank()
        for ch in self._selected_channels() or list(self.edit[bank]):
            self.edit[bank].pop(ch, None)
            self.bad.pop((bank, ch), None)
        self._fill()

    def copy_from_vfo(self) -> None:
        bank = self._bank()
        chans = self._selected_channels()
        if not chans:
            return
        for ch in chans[:1]:
            cur = self._current(bank, ch)
            m = self._from_vfo((cur or rm.RadioMemory(bank, ch)).copy())
            if m is None:
                QMessageBox.information(self, "Memory channels",
                                        f"Neither MAIN nor SUB is on {rm.BANDS[bank][0]}.")
                return
            self._set_edit(m)

    def tune(self) -> None:
        bank = self._bank()
        chans = self._selected_channels()
        m = self._current(bank, chans[0]) if chans else None
        if m is None or m.empty:
            return
        # the side already on this band, else the selected side
        rx = next((r for r in (self.radio.selected, 1 - self.radio.selected)
                   if rm.band_of(self.radio.freq[r]) == bank), self.radio.selected)
        self.radio.set_freq(rx, m.freq)
        self.radio.set_mode(rx, m.mode, m.filter, m.data)

    # ------------------------------------------------------------ CSV
    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export memory channels", "IC-9700 memories.csv",
                                              "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=rm.CSV_FIELDS)
            w.writeheader()
            n = 0
            for b in rm.BANDS:
                for ch in rm.ALL_CHANNELS:
                    m = self._current(b, ch)
                    if m is not None and not m.empty:
                        w.writerow(rm.to_row(m))
                        n += 1
        self.status.setText(f"Exported {n} channel(s)")

    def import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import memory channels", "", "CSV (*.csv)")
        if not path:
            return
        n, skipped = 0, 0
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    m = rm.from_row(row)
                except (KeyError, ValueError):
                    skipped += 1
                    continue
                if m.bank not in rm.BANDS or m.channel not in rm.ALL_CHANNELS:
                    skipped += 1
                    continue
                self._set_edit(m)
                n += 1
        self._fill()
        self.status.setText(f"Imported {n} channel(s)" + (f", skipped {skipped}" if skipped else "")
                            + ": check them, then Write changes to radio")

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
