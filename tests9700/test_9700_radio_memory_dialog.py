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


def test_wrong_band_frequency_is_flagged_not_written(dlg):
    d, sim, COL = dlg
    d.table.item(1, COL["Frequency (MHz)"]).setText("435.0")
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
