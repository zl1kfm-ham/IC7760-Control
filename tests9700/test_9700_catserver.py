# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""rigctld-compatible CAT server, against the simulator."""
import socket
import threading

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from ic9700ctl import models


@pytest.fixture(autouse=True)
def _hf_radio():
    """These check the rigctld protocol with HF frequencies: run them as the IC-7760 model
    (IC-9700 Control defaults to the IC-9700, which clamps HF to 2 m)."""
    models.set_current(models.IC7760)
    yield
    models.set_current(models.IC9700)

from ic9700ctl.catserver import CatServer
from ic9700ctl.radio import RadioController
from ic9700ctl.simulator import SimulatorTransport

app = QCoreApplication.instance() or QCoreApplication([])


def _setup():
    rc = RadioController()
    sim = SimulatorTransport()
    rc.connect_radio(sim, 0xB2)
    _spin(300)
    return rc, sim, CatServer(rc)


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_commands():
    rc, sim, cat = _setup()
    assert cat.handle("\\chk_vfo", 0) == "0\n"
    ds = cat.handle("\\dump_state", 0)
    assert ds.startswith("1\n") and ds.endswith("done\n")
    assert cat.handle("F 7074000", 0) == "RPRT 0\n"
    _spin(200)
    assert cat.handle("f", 0) == "7074000\n" and sim.freq[0] == 7_074_000
    assert cat.handle("M PKTUSB 2400", 0) == "RPRT 0\n"
    _spin(200)
    assert sim.mode[0] == 0x01 and sim.data[0] == 1          # USB + DATA = USB-D
    assert cat.handle("m", 0).startswith("PKTUSB\n")
    assert cat.handle("\\get_freq", 1) == f"{rc.freq[1]}\n"   # port+1 = SUB
    assert cat.handle("M BOGUS 0", 0) == "RPRT -1\n"
    assert cat.handle("zz", 0) == "RPRT -11\n"
    seen = []
    cat.pttRequested.connect(seen.append)
    assert cat.handle("T 1", 0) == "RPRT 0\n" and seen == [True]
    rc.disconnect_radio()


def test_tcp_session_like_wsjtx():
    rc, sim, cat = _setup()
    assert cat.start(45432) is None
    replies = {}

    def client():
        s = socket.create_connection(("127.0.0.1", 45433), timeout=3)     # SUB port
        f = s.makefile("rwb")
        for cmd in ("\\chk_vfo", "f", "F 14076000", "f", "q"):
            f.write((cmd + "\n").encode()); f.flush()
            if cmd == "q":
                break
            replies[cmd if cmd not in replies else cmd + "2"] = f.readline().decode()
        s.close()

    t = threading.Thread(target=client)
    t.start()
    for _ in range(40):
        _spin(50)
        if not t.is_alive():
            break
    t.join(1)
    cat.stop()
    rc.disconnect_radio()
    assert replies["\\chk_vfo"] == "0\n"
    assert replies["F 14076000"] == "RPRT 0\n"
    assert replies["f2"] == "14076000\n" and sim.freq[1] == 14_076_000
