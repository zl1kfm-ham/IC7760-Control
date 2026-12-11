"""Typing a frequency into a VFO (double-click): MHz, starting from the VFO's frequency."""
import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QInputDialog, QMessageBox

from ic9700ctl import models
from ic9700ctl.radio import MAIN, SUB, RadioController
from ic9700ctl.simulator import SimulatorTransport
from ic9700ctl.ui.widgets import FrequencyDisplay, parse_frequency


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture(autouse=True)
def _ic9700():
    models.set_current(models.IC9700)
    yield
    models.set_current(models.IC7760)


@pytest.mark.parametrize("text,hz", [
    ("146.625", 146_625_000), ("438.500", 438_500_000), ("1296.5", 1_296_500_000),
    ("438,5", 438_500_000), ("145.5 MHz", 145_500_000), ("146625", 146_625_000),
    ("146625000", 146_625_000), ("1296500 kHz", 1_296_500_000),
])
def test_parse_mhz(text, hz):
    assert parse_frequency(text) == hz


@pytest.mark.parametrize("text", ["60000", "14.074", "500", "abc", "", "-145"])
def test_outside_ic9700_coverage_refused(text):
    assert parse_frequency(text) is None


def test_dialog_starts_from_vfo_and_tunes(monkeypatch):
    rc = RadioController()
    sim = SimulatorTransport()
    rc.connect_radio(sim, sim.addr)
    _spin(1500)
    d = FrequencyDisplay("SUB", QColor("orange"))
    d.label = "SUB"
    d.hz = rc.freq[SUB]
    asked = []

    def fake_get_text(parent, title, label, text=""):
        asked.append(text)
        return "433.25", True

    monkeypatch.setattr(QInputDialog, "getText", fake_get_text)
    d.tuneRequested.connect(lambda hz: rc.set_freq(SUB, hz))
    d._ask_frequency()
    _spin(1500)
    assert asked == ["432.174"]                       # the VFO's own frequency, in MHz
    assert rc.freq[SUB] == sim.freq[SUB] == 433_250_000
    rc.disconnect_radio()


def test_bad_entry_asks_again(monkeypatch):
    d = FrequencyDisplay("MAIN", QColor("cyan"))
    d.label, d.hz = "MAIN", 144_174_000
    answers = iter([("60000", True), ("146.625", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(answers))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    got = []
    d.tuneRequested.connect(got.append)
    d._ask_frequency()
    assert got == [146_625_000]

