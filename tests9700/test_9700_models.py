# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""IC-9700 support: the radio controller against the simulator acting as an IC-9700."""
import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from ic9700ctl import bandplan, catserver, civ, models
from ic9700ctl.radio import MAIN, SUB, RadioController
from ic9700ctl.simulator import SimulatorTransport

app = QCoreApplication.instance() or QCoreApplication([])


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture
def ic9700():
    models.set_current(models.IC9700)
    rc = RadioController()
    sim = SimulatorTransport()
    frames = []
    rc.scopeFrame.connect(lambda rx, lo, hi, arr: frames.append((rx, lo, hi, arr)))
    rc.connect_radio(sim, sim.addr)
    _spin(300)
    yield rc, sim, frames
    rc.disconnect_radio()
    models.set_current(models.IC7760)


def _refused(rc, first_bytes: bytes) -> bool:
    """Did the radio NG / ignore a command starting with these bytes (cmd + sub)?"""
    return any(sig.startswith(first_bytes) for sig in rc._problem_counts)


def test_model_lookup_and_command_line():
    assert models.find("9700") is models.IC9700 and models.find("ic-7760") is models.IC7760
    assert models.from_argv(["prog", "--radio", "IC-9700"]) is models.IC9700
    assert models.from_argv(["prog", "--radio=9700", "--demo"]) is models.IC9700
    assert models.from_argv(["prog"]) is None
    prog, args = models.launch_command(models.IC9700, demo=True)
    assert args[-3:] == ["--radio", "IC-9700", "--demo"]
    assert models.IC7760.app_name == "IC-7760 Control"      # existing settings keep their name
    assert models.BY_ADDR[0xA2] is models.IC9700


def test_9700_frequency_limits_and_power():
    m = models.IC9700
    assert m.clamp_freq(14_074_000) == 144_000_000           # HF -> nearest 9700 band edge
    assert m.clamp_freq(200_000_000) == 148_000_000
    assert m.clamp_freq(300_000_000) == 420_000_000
    assert m.clamp_freq(435_000_000) == 435_000_000
    assert (m.max_watts(144_200_000), m.max_watts(432_100_000), m.max_watts(1_296_200_000)) == (100, 75, 10)
    assert models.IC7760.clamp_freq(14_074_000) == 14_074_000


def test_9700_bands_and_cat_ranges():
    models.set_current(models.IC9700)
    try:
        assert bandplan.band_names() == ("2m", "70cm", "23cm")
        assert bandplan.band_of(144_300_000) == "2m" and bandplan.band_of(14_074_000) is None
        ds = catserver.dump_state()
        assert "144000000.000000 148000000.000000" in ds and "1240000000.000000" in ds
    finally:
        models.set_current(models.IC7760)


def test_9700_detected_and_tunes_both_bands(ic9700):
    rc, sim, _ = ic9700
    assert rc.detected_model is models.IC9700
    rc.set_freq(MAIN, 144_174_000)
    rc.set_freq(SUB, 432_100_000)
    rc.set_mode(SUB, "FM")
    _spin(300)
    assert sim.freq == [144_174_000, 432_100_000]
    assert sim.mode[SUB] == civ.MODE_CODES["FM"]


def test_9700_receive_controls_reach_selected_band_only(ic9700):
    rc, sim, _ = ic9700
    sub_before = dict(sim.rxf[SUB])
    rc.set_rx(MAIN, "AF", 50)
    rc.set_rx(MAIN, "ATT", 10)
    rc.set_rx(SUB, "AF", 200)                 # SUB not selected: nothing is sent
    _spin(300)
    assert sim.rxf[MAIN][(civ.CMD_LEVEL, civ.LVL_AF)] == civ.int_to_bcd_be(50)
    assert sim.rxf[MAIN][(civ.CMD_ATT, None)] == b"\x10"
    assert sim.rxf[SUB] == sub_before
    # select SUB: now SUB's controls work, and the poll reads them back for SUB
    rc.select_receiver(SUB)
    rc.set_rx(SUB, "AF", 200)
    _spin(1600)
    assert sim.rxf[SUB][(civ.CMD_LEVEL, civ.LVL_AF)] == civ.int_to_bcd_be(200)
    assert rc.rx_funcs[SUB].get("AF") == 200
    assert not rc.can_set_rx(MAIN) and rc.can_set_rx(SUB)


def test_9700_never_sends_commands_it_lacks(ic9700):
    rc, sim, _ = ic9700
    rc.set_sub_rx(False)                      # no SUB off on the 9700: ignored, stays on
    _spin(2500)                               # let every poll group run
    assert rc.sub_rx is True
    for missing in (b"\x29", b"\x27\x13", b"\x07\xc2", b"\x07\xc0", b"\x21\x02", b"\x1c\x01"):
        assert not _refused(rc, missing), missing.hex(" ")


def test_9700_scope_single_and_follows_selected_band(ic9700):
    rc, sim, frames = ic9700
    _spin(400)
    assert frames, "no scope sweeps"
    rx, lo, hi, arr = frames[-1]
    assert rx == MAIN and arr.size == 475 and arr.max() <= 160
    assert lo < sim.freq[MAIN] < hi
    rc.select_receiver(SUB)
    _spin(500)
    frames.clear()
    _spin(400)
    assert frames and all(f[0] == SUB for f in frames)
    assert sim.scope_shows == SUB
    assert frames[-1][1] < sim.freq[SUB] < frames[-1][2]


def test_refused_reads_stop_until_mode_changes(ic9700, monkeypatch):
    """The real IC-9700 in FM refuses filter width (1A 03) and twin PBT (14 07/08):
    after 3 refusals they are no longer polled, and polling resumes on a mode change."""
    rc, sim, _ = ic9700
    orig = SimulatorTransport._missing

    def missing(self, f):
        b = f.body
        return orig(self, f) or (f.cmd == civ.CMD_EXT and b[:1] == b"\x03") or (
            f.cmd == civ.CMD_LEVEL and b[:1] in (b"\x07", b"\x08"))
    monkeypatch.setattr(SimulatorTransport, "_missing", missing)
    msgs = []
    rc.log.connect(msgs.append)
    _spin(5000)
    width = (civ.CMD_EXT, (civ.EXT_FILTER_WIDTH,))
    assert rc._refused.get(width) == 3
    assert not any("rejected" in m for m in msgs)      # background reads: no status spam
    new = "CW" if rc.mode[MAIN] != "CW" else "USB"
    rc._update_mode(MAIN, civ.MODE_CODES[new], 1)     # mode changes: try again
    assert width not in rc._refused


def test_9700_both_bands_read_at_connect(ic9700):
    """The unselected band is read once at connect by selecting it briefly, then put back."""
    rc, sim, _ = ic9700
    sim.freq[SUB] = 433_500_000                # pretend the radio's SUB was elsewhere
    rc.disconnect_radio()
    rc.connect_radio(sim, sim.addr)
    _spin(2500)
    assert rc.freq == sim.freq == [144_174_000, 433_500_000]
    assert sim.selected == MAIN and rc.selected == MAIN    # selection put back


def test_9700_sub_band_tunes_and_stays(ic9700):
    """What failed on the radio on 2026-12-09: tuning SUB must reach the SUB band, and the
    readouts must not swap or jump. The program only ever sends 25/26 00 (selected band):
    the IC-9700's 01 is the selected band's VFO B and is refused here as on the radio."""
    rc, sim, _ = ic9700
    _spin(1500)
    rc.set_freq(SUB, 439_000_200)              # SUB not selected: the program selects it first
    rc.set_mode(SUB, "FM")
    _spin(500)
    assert sim.selected == SUB and rc.selected == SUB
    assert sim.freq == [144_174_000, 439_000_200]
    assert sim.mode[SUB] == civ.MODE_CODES["FM"]
    rc.set_freq(MAIN, 145_500_000)             # and back to MAIN
    _spin(2000)                                # polls run: readouts must not swap
    assert sim.selected == MAIN
    assert sim.freq == rc.freq == [145_500_000, 439_000_200]
    assert rc.mode[SUB] == "FM"
    assert not _refused(rc, b"\x25") and not _refused(rc, b"\x26")


def test_9700_band_taken_by_other_side_is_refused(ic9700):
    """MAIN to 70 cm while SUB is on 70 cm: the IC-9700 can't; say so and change nothing
    (the automatic band exchange made the displays jump on the radio, 2026-12-09)."""
    rc, sim, _ = ic9700
    _spin(1500)
    msgs = []
    rc.log.connect(msgs.append)
    rc.set_freq(MAIN, 435_000_000)
    _spin(1500)
    assert sim.freq == rc.freq == [144_174_000, 432_174_000]
    assert any("same band" in m for m in msgs)
    rc.swap_main_sub()                         # M<>S does exchange them
    _spin(1500)
    assert sim.freq == rc.freq == [432_174_000, 144_174_000]


def test_9700_uses_selected_band_commands_only(ic9700):
    """25/26 00 stayed on MAIN on the real radio after selecting SUB: never use 25/26."""
    rc, sim, _ = ic9700
    sent = []
    orig = sim.write
    sim.write = lambda data: (sent.append(bytes(data)), orig(data))[1]
    rc.set_freq(SUB, 433_000_000)
    rc.set_mode(SUB, "USB", data=True)
    _spin(2500)
    assert any(len(s) > 4 and s[4] == 0x05 for s in sent)          # 05 set frequency went out
    assert not any(len(s) > 4 and s[4] in (0x25, 0x26) for s in sent)
    assert sim.freq[SUB] == 433_000_000 and sim.data[SUB] == 1
    assert rc.freq[SUB] == 433_000_000 and rc.mode[SUB] == "USB" and rc.data[SUB]


def test_9700_follows_band_selected_on_the_radio(ic9700):
    rc, sim, _ = ic9700
    _spin(1500)
    sim.selected = SUB                         # MAIN/SUB key pressed on the radio
    sim.freq[SUB] = 432_300_000                # and SUB tuned there
    _spin(2000)
    assert rc.selected == SUB and rc.freq == [144_174_000, 432_300_000]

def test_9700_transmit_audio_menu(ic9700):
    rc, sim, _ = ic9700
    seen = []
    rc.dataOffModChanged.connect(seen.append)
    rc.set_data_off_mod(models.IC9700.mod_values["LAN"])
    rc.read_data_off_mod()
    _spin(300)
    assert sim.data_off_mod == 0x05 and seen[-1] == 0x05


def test_wrong_window_stops_without_changing_the_radio():
    """An IC-7760 window connected to an IC-9700 (what happened on 2026-12-09) must stop
    sending at once: its MAIN/SUB frequency and DATA OFF MOD menu mean other things there."""
    models.set_current(models.IC9700)
    sim = SimulatorTransport()                 # the radio: an IC-9700
    models.set_current(models.IC7760)
    rc = RadioController()                     # the window: set up for an IC-7760
    seen = []
    rc.addressDetected.connect(seen.append)
    before = (list(sim.freq), sim.data_off_mod, list(sim.mode))
    rc.connect_radio(sim, models.IC7760.civ_addr)
    rc.set_freq(SUB, 7_074_000)
    rc.set_data_off_mod(0x00)
    _spin(800)
    assert seen and rc.detected_model is models.IC9700 and rc.halted
    rc.set_freq(SUB, 7_074_000)                # after detection: dropped
    rc.set_data_off_mod(0x00)
    _spin(800)
    rc.disconnect_radio()
    assert (list(sim.freq), sim.data_off_mod, list(sim.mode)) == before


def test_7760_unchanged_dual_scope():
    models.set_current(models.IC7760)
    rc = RadioController()
    sim = SimulatorTransport()
    frames = []
    rc.scopeFrame.connect(lambda rx, lo, hi, arr: frames.append(rx))
    rc.connect_radio(sim, sim.addr)
    _spin(600)
    rc.disconnect_radio()
    assert rc.detected_model is models.IC7760
    assert sim.scope_dual and {MAIN, SUB} <= set(frames)
