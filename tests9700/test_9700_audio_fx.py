"""Audio processing (EQ, gate, AGC, compressor, BYPASS), the transmit and data-mode inputs,
the audio buffer/boost and recording."""
import wave

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QSettings, QTimer

from ic9700ctl import audiofx as fx
from ic9700ctl import models
from ic9700ctl.audio import AudioEngine, tx_inputs
from ic9700ctl.radio import RadioController
from ic9700ctl.simulator import SimulatorTransport

PKG_MODEL = "IC9700"
TX_PICK, TX_VALUE = "ACC", 0x01          # a radio input other than MIC
DATA_PICK, DATA_VALUE = "LAN", 0x05

t = np.arange(48_000 * 2) / 48_000


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _run(chain, x, block=960):
    return np.concatenate([chain.process(x[i:i + block]) for i in range(0, len(x), block)])


def _db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.asarray(x, dtype=float) ** 2)) + 1e-12)


@pytest.fixture(autouse=True)
def isolated_settings():
    org = QCoreApplication.organizationName()
    QCoreApplication.setOrganizationName("ic-test-audio-fx")
    QSettings().clear()
    if PKG_MODEL:
        models.set_current(getattr(models, PKG_MODEL))
    yield
    QSettings().clear()
    QCoreApplication.setOrganizationName(org)
    if PKG_MODEL:
        models.set_current(models.IC7760)


# ---------------------------------------------------------------- the processing itself
def test_eq_band_matches_setting_any_block_size():
    c = fx.Chain("rx", fx.FxSettings(eq_on=True, gains=[0, 0, 0, 0, -6, 0]))
    x = np.sin(2 * np.pi * 2000 * t).astype(np.float32)
    y = _run(c, x, block=333)
    assert abs((_db(y[24_000:]) - _db(x)) + 6) < 0.3


def test_low_and_high_cut():
    s = fx.FxSettings(eq_on=True, hp=300, lp=3000)
    r = 20 * np.log10(fx.eq_response(s, np.array([60.0, 1000.0, 8000.0])))
    assert r[0] < -40 and abs(r[1]) < 0.5 and r[2] < -30


def test_compressor_follows_threshold_and_ratio():
    c = fx.Chain("tx", fx.FxSettings(dyn_on=True, comp_db=-24, comp_ratio=4, comp_makeup=0))
    x = (0.5 * np.sin(2 * np.pi * 500 * t)).astype(np.float32)        # -9 dBFS
    assert abs(_db(_run(c, x)[48_000:]) - (-24 + 15 / 4)) < 1.0


def test_gate_turns_quiet_audio_down_not_loud():
    s = fx.FxSettings(gate_on=True, gate_db=-50, gate_range=30)
    quiet = (0.001 * np.sin(2 * np.pi * 700 * t)).astype(np.float32)   # about -63 dBFS
    loud = (0.3 * np.sin(2 * np.pi * 700 * t)).astype(np.float32)
    assert _db(_run(fx.Chain("rx", s), quiet)[24_000:]) < _db(quiet) - 25
    assert abs(_db(_run(fx.Chain("rx", s), loud)[24_000:]) - _db(loud)) < 0.5


def test_agc_lifts_weak_audio_to_target():
    c = fx.Chain("rx", fx.FxSettings(dyn_on=True, agc_target=-18, agc_max=20))
    t4 = np.arange(48_000 * 4) / 48_000
    weak = (0.02 * np.sin(2 * np.pi * 800 * t4)).astype(np.float32)   # about -37 dBFS
    assert abs(_db(_run(c, weak)[168_000:]) - (-18)) < 1.0          # settles in ~3 s


def test_bypass_passes_audio_untouched():
    s = fx.FxSettings(bypass=True, eq_on=True, gains=[6] * 6, gate_on=True, dyn_on=True)
    c = fx.Chain("rx", s)
    x = (0.1 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
    assert not c.active and np.array_equal(_run(c, x), x)


def test_boost_and_limiter_never_clip():
    c = fx.Chain("rx")
    c.boost_db = 18
    y = _run(c, (0.9 * np.sin(2 * np.pi * 300 * t)).astype(np.float32))
    assert np.max(np.abs(y)) <= 0.951


def test_settings_round_trip_and_bad_json():
    s = fx.FxSettings(eq_on=True, hp=200, gains=[1, 2, 3, 4, 5, 6], comp_ratio=6)
    assert fx.FxSettings.from_json(s.to_json()) == s
    assert fx.FxSettings.from_json("not json") == fx.FxSettings()
    assert fx.FxSettings.from_json('{"gains": [3]}').gains == [3.0, 0, 0, 0, 0, 0]


def test_recorder_writes_a_wav(tmp_path):
    r = fx.Recorder(tmp_path / "a.wav")
    r.write(np.zeros(4800, np.float32))
    r.write(np.full(4800, 0.5, np.float32))
    assert abs(r.close() - 0.2) < 1e-6
    with wave.open(str(tmp_path / "a.wav")) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (48_000, 1, 9600)


# ---------------------------------------------------------------- in the program
@pytest.fixture
def engine():
    rc = RadioController()
    eng = AudioEngine(rc)
    yield rc, eng
    if rc.is_connected:
        rc.disconnect_radio()


def test_radio_transmit_input_is_set_and_put_back(engine):
    rc, eng = engine
    assert TX_PICK in tx_inputs()
    eng.tx_source = TX_PICK
    sim = SimulatorTransport()
    rc.connect_radio(sim, sim.addr)
    _spin(2800)
    assert sim.data_off_mod == TX_VALUE
    rc.disconnect_radio()
    _spin(200)
    assert sim.data_off_mod == 0x00                     # the radio's own setting (MIC)


def test_data_mode_input_is_set_and_put_back(engine):
    rc, eng = engine
    eng.data_input = DATA_PICK
    sim = SimulatorTransport()
    before = sim.data_mod
    rc.connect_radio(sim, sim.addr)
    _spin(2800)
    assert sim.data_mod == DATA_VALUE
    rc.disconnect_radio()
    _spin(200)
    assert sim.data_mod == before


def test_processing_only_on_pc_speakers(engine, tmp_path):
    rc, eng = engine
    eng.mode = "network"
    eng._out, eng._dig_out = object(), object()        # stand-ins: PC speakers and digital app
    eng.set_fx("rx", fx.FxSettings(eq_on=True, gains=[0, 0, 0, -12, 0, 0]))
    eng.set_boost(0)
    x = (0.1 * np.sin(2 * np.pi * 1000 * t[:9600])).astype(np.float32)
    path = eng.start_recording(tmp_path)
    for i in range(0, len(x), 960):
        eng._feed(x[i:i + 960], 48_000)
    pc = eng.fifo.pull(9600, 0)
    dig = eng.dig_fifo.pull(9600, 0)
    assert np.array_equal(dig, x)                       # digital programs: untouched
    assert _db(pc[2000:]) < _db(x) - 9                  # PC speakers: 1 kHz cut
    assert eng.stop_recording() == pytest.approx(0.2)
    assert path.exists()
    eng._out = eng._dig_out = None


def test_buffer_and_boost_saved(engine):
    _rc, eng = engine
    eng.set_buffer(400)
    eng.set_boost(12)
    eng.set_fx("tx", fx.FxSettings(dyn_on=True))
    again = AudioEngine(RadioController())
    assert again.buffer_ms == 400 and again.prefill == 48_000 * 400 // 1000
    assert again.rx_fx.boost_db == 12 and again.tx_fx.settings.dyn_on
