"""IC-9700: VFO/memory mode per receiver, memory recall, and the scope fixes."""
import numpy as np
import pytest
from PySide6.QtCore import QEventLoop, QTimer

from ic9700ctl import civ, models
from ic9700ctl.radio import MAIN, SUB, RadioController
from ic9700ctl.simulator import SimulatorTransport


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture
def ic9700():
    models.set_current(models.IC9700)
    rc = RadioController()
    sim = SimulatorTransport()
    sent = []
    orig = sim.write
    sim.write = lambda data: (sent.append(bytes(data)), orig(data))[1]
    rc.connect_radio(sim, sim.addr)
    _spin(1500)
    yield rc, sim, sent
    rc.disconnect_radio()
    models.set_current(models.IC7760)


def test_memory_recall_on_sub_selects_sub_then_08(ic9700):
    rc, sim, sent = ic9700
    sent.clear()
    rc.set_memory_channel(SUB, 1)               # SUB is on 70 cm: channel 1 = 433.5 MHz
    _spin(1500)
    cmds = [s[4:-1] for s in sent if len(s) > 5]
    i_sel = cmds.index(bytes([0x07, 0xD1]))
    i_ch = cmds.index(bytes([0x08, 0x00, 0x01]))          # pick the channel...
    i_mem = cmds.index(bytes([0x08]))                      # ...then switch to memory mode
    assert i_sel < i_ch < i_mem
    assert sim.freq[SUB] == 433_500_000 and rc.freq[SUB] == 433_500_000
    assert rc.mem_mode[SUB] and rc.mem_channel[SUB] == 1 and not rc.mem_mode[MAIN]


def test_vfo_mode(ic9700):
    rc, sim, sent = ic9700
    rc.set_memory_channel(MAIN, 2)
    _spin(800)
    sent.clear()
    rc.set_vfo_mode(MAIN)
    _spin(800)
    assert any(s[4:-1] == bytes([0x07]) for s in sent)
    assert not rc.mem_mode[MAIN] and not sim.mem_mode[MAIN]


def test_strong_scope_sweep_is_clipped_not_dropped(ic9700):
    rc, sim, sent = ic9700
    got = []
    rc.scopeFrame.connect(lambda rx, lo, hi, a: got.append(a))
    hdr = bytes([0x00, 0x01, 0x01, 0x00]) + civ.freq_to_bcd(144_200_000) + civ.freq_to_bcd(50_000) + b"\x00"
    rc._scope_packet(hdr + bytes([10, 200, 250, 30]))
    assert got and int(got[-1].max()) == rc.model.scope_amp_max


def test_out_of_range_reported(ic9700):
    rc, sim, sent = ic9700
    st = []
    rc.scopeStatus.connect(lambda rx, t: st.append(t))
    hdr = bytes([0x00, 0x01, 0x01, 0x01]) + civ.freq_to_bcd(144_000_000) + civ.freq_to_bcd(144_500_000) + b"\x01"
    rc._scope_packet(hdr)
    assert st and "OUT OF RANGE" in st[-1]
