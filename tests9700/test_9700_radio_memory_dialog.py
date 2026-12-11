"""The memory-channel editor against the simulated IC-9700: read, edit a cell, write, read back."""
import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from ic9700ctl import models
from ic9700ctl import radio_memory as rm
from ic9700ctl.radio import RadioController
from ic9700ctl.simulator import SimulatorTransport

app = QApplication.instance() or QApplication([])


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture
def dlg(monkeypatch):
    from ic9700ctl.ui.radio_memory_dialog import COL, RadioMemoryDialog
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    models.set_current(models.IC9700)
    rc = RadioController()
    sim = SimulatorTransport()
    rc.connect_radio(sim, sim.addr)
    _spin(300)
    d = RadioMemoryDialog(rc)
    _spin(4000)                       # reads the 2 m band at open
    yield d, sim, COL
    d._changed = lambda: []           # no "unsaved changes" question on close
    d.close()
    rc.disconnect_radio()
    models.set_current(models.IC7760)


def test_reads_edits_and_writes(dlg):
    d, sim, COL = dlg
    assert d.table.item(0, COL["Name"]).text() == "Calling"
    assert d.table.item(2, COL["Name"]).text() == "(empty)"
    d.table.item(0, COL["Name"]).setText("Call 2m")
    d.table.item(0, COL["Frequency (MHz)"]).setText("145.525")
    assert d._changed() == [(1, 1)]
    d.write_changes()
    _spin(1500)
    m = rm.decode(sim.mem_channels[(1, 1)])
    assert (m.name, m.freq) == ("Call 2m", 145_525_000)
    assert d._changed() == [] and not d.bad


def test_frequency_outside_every_band_is_flagged_not_written(dlg):
    d, sim, COL = dlg
    d.table.item(1, COL["Frequency (MHz)"]).setText("150.0")
    assert (1, 2) in d.bad
    before = dict(sim.mem_channels)
    d.write_changes()
    _spin(800)
    assert sim.mem_channels == before


def test_clear_channel(dlg):
    d, sim, COL = dlg
    d.table.selectRow(1)
    d.clear_selected()
    d.write_changes()
    _spin(1500)
    assert (1, 2) not in sim.mem_channels
    assert d.table.item(1, COL["Name"]).text() == "(empty)"


def test_other_band_reads_and_is_editable(dlg):
    """Switching to 70 cm reads that band, and its rows take a 70 cm frequency."""
    d, sim, COL = dlg
    d.band.setCurrentIndex(d.band.findData(2))
    _spin(4000)
    assert d.table.item(0, COL["Name"]).text() == "70cm call"
    d.table.item(0, COL["Frequency (MHz)"]).setText("438.5")
    d.write_changes()
    _spin(1500)
    assert rm.decode(sim.mem_channels[(2, 1)]).freq == 438_500_000


def test_70cm_frequency_typed_in_2m_moves_to_70cm(dlg):
    d, sim, COL = dlg
    d.band.setCurrentIndex(d.band.findData(2))
    _spin(4000)
    d.band.setCurrentIndex(d.band.findData(1))
    d.table.item(1, COL["Frequency (MHz)"]).setText("438.500")   # 2 m channel 2
    assert d._bank() == 2                                         # moved to 70 cm...
    assert d.edit[2][2].freq == 438_500_000                       # ...channel 2 (free there)
    assert 2 not in d.edit[1]                                     # 2 m channel 2 untouched
    d.write_changes()
    _spin(1500)
    assert rm.decode(sim.mem_channels[(2, 2)]).freq == 438_500_000
    assert rm.decode(sim.mem_channels[(1, 2)]).freq == 145_750_000


def test_scan_edges_programmable(dlg):
    d, sim, COL = dlg
    row = rm.ALL_CHANNELS.index(100)
    assert d.table.item(row, 0).text() == "1A"
    d._start_empty(d.table.item(row, 1))
    d.table.item(row, COL["Frequency (MHz)"]).setText("144.0")
    d.table.item(row + 1, COL["Name"])
    d._start_empty(d.table.item(row + 1, 1))
    d.table.item(row + 1, COL["Frequency (MHz)"]).setText("146.0")
    d.write_changes()
    _spin(2000)
    assert rm.decode(sim.mem_channels[(1, 100)]).freq == 144_000_000
    assert rm.decode(sim.mem_channels[(1, 101)]).freq == 146_000_000


def test_sel_mark(dlg):
    d, sim, COL = dlg
    d.table.item(0, COL["Scan"]).setText("SEL")
    d.write_changes()
    _spin(1500)
    assert rm.decode(sim.mem_channels[(1, 1)]).select == 1


def test_70cm_frequency_before_70cm_is_read_reads_it(dlg):
    """Typed before the 70 cm channels are known: switch to 70 cm and read them; no change made."""
    d, sim, COL = dlg
    d.table.item(1, COL["Frequency (MHz)"]).setText("438.5")
    assert d._bank() == 2 and not d._changed()
    _spin(4000)
    d.band.setCurrentIndex(d.band.findData(1))
    d.table.item(1, COL["Frequency (MHz)"]).setText("438.5")
    assert d._bank() == 2 and d.edit[2][2].freq == 438_500_000
