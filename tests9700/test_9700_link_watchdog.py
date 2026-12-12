"""The radio stops answering while the network link still looks alive: the program must
notice, disconnect, and connect again by itself instead of freezing every reading."""
import pytest
from PySide6.QtCore import QEventLoop, QTimer

from ic9700ctl import models, radio as radio_mod
from ic9700ctl.radio import RadioController
from ic9700ctl.simulator import SimulatorTransport


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture(autouse=True)
def ic9700(monkeypatch):
    models.set_current(models.IC9700)
    monkeypatch.setattr(radio_mod, "NO_REPLY_LIMIT", 1.0)
    yield
    models.set_current(models.IC7760)


def test_silent_radio_is_detected():
    rc = RadioController()
    sim = SimulatorTransport()
    gone = []
    rc.disconnected.connect(gone.append)
    rc.connect_radio(sim, sim.addr)
    _spin(600)
    assert rc.is_connected and not gone          # replies keep arriving
    sim.on_data = lambda data: None              # radio goes quiet, link still open
    _spin(1800)
    assert not rc.is_connected and rc.lost
    assert gone and "stopped answering" in gone[0]


def test_user_disconnect_is_not_lost():
    rc = RadioController()
    sim = SimulatorTransport()
    rc.connect_radio(sim, sim.addr)
    _spin(300)
    rc.disconnect_radio()
    assert not rc.lost


def test_window_reconnects_after_lost_link(monkeypatch):
    from ic9700ctl.ui import main_window as mw

    class FakeDialog:
        """Saved settings: a LAN-like connection (here the simulator) with nothing to type."""
        made = []

        def __init__(self, parent):
            from PySide6.QtWidgets import QComboBox, QLineEdit
            self.kind = QComboBox(); self.kind.addItems(["a", "b", "c", "d"]); self.kind.setCurrentIndex(1)
            self.lan_pass = QLineEdit()

        def build_transport(self):
            t = SimulatorTransport()
            FakeDialog.made.append(t)
            return t

        def radio_addr(self):
            return models.IC9700.civ_addr

    monkeypatch.setattr(mw, "ConnectDialog", FakeDialog)
    w = mw.MainWindow()
    first = SimulatorTransport()
    w.radio.connect_radio(first, first.addr)
    w._was_demo = False                          # pretend the first one was the real radio
    _spin(600)
    first.on_data = lambda data: None            # radio stops answering
    _spin(1800)
    assert not w.radio.is_connected and w._reconnect.isActive()
    assert "reconnecting" in w.status_lbl.text()
    w._reconnect.start(10)                       # don't wait the full 10 s
    _spin(800)
    assert w.radio.is_connected and FakeDialog.made
    assert w.radio.transport is FakeDialog.made[-1]
    w.radio.disconnect_radio()
    assert not w._reconnect.isActive()           # a user disconnect doesn't retry
    w.close()
