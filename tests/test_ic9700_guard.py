# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""IC7760 Control connected to an IC-9700 (CI-V A2) must stop at once and change nothing:
that radio has its own program, IC-9700 Control."""
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from icomctl import other_program
from icomctl.radio import SUB, RadioController
from icomctl.simulator import SimulatorTransport

app = QCoreApplication.instance() or QCoreApplication([])


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_ic9700_answers_nothing_is_changed():
    sim = SimulatorTransport(0xA2)
    rc = RadioController()
    seen = []
    rc.wrongRadio.connect(seen.append)
    before = (list(sim.freq), list(sim.mode))
    rc.connect_radio(sim, 0xB2)
    _spin(600)
    assert seen == ["IC-9700"] and rc.halted
    rc.set_freq(SUB, 7_074_000)                 # dropped
    _spin(300)
    rc.disconnect_radio()
    assert (list(sim.freq), list(sim.mode)) == before


def test_ic7760_still_connects():
    sim = SimulatorTransport()
    rc = RadioController()
    seen = []
    rc.wrongRadio.connect(seen.append)
    rc.connect_radio(sim, 0xB2)
    rc.set_freq(SUB, 7_074_000)
    _spin(500)
    rc.disconnect_radio()
    assert not seen and not rc.halted and sim.freq[SUB] == 7_074_000


def test_other_program_from_source():
    prog, args = other_program.command(demo=True)
    assert args == ["-m", "ic9700ctl", "--demo"]
