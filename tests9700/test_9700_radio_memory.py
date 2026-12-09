"""IC-9700 memory channels (1A 00): record encoding and reading/writing through the radio."""
import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from ic9700ctl import civ, models
from ic9700ctl import radio_memory as rm
from ic9700ctl.radio import RadioController
from ic9700ctl.simulator import SimulatorTransport

app = QCoreApplication.instance() or QCoreApplication([])


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_record_layout_matches_chirp():
    m = rm.RadioMemory(2, 1, empty=False, freq=438_725_000, mode="FM", filter=1, duplex="-",
                       offset=7_600_000, tone_mode="Tone", tone=88.5, tsql=123.0, dtcs=23,
                       polarity="NR", name="Repeater", ur="CQCQCQ")
    data = rm.encode(m)
    assert len(data) == rm.RECORD_LEN == 67
    assert data[0:3] == b"\x02\x00\x01"                       # band 2, channel 0001
    assert data[4:9] == civ.freq_to_bcd(438_725_000)          # little-endian BCD
    assert data[9] == 0x05 and data[10] == 1 and data[11] == 0
    assert data[12] == 0x11                                   # duplex '-' (1) | Tone (1)
    assert data[14:17] == b"\x00\x08\x85" and data[17:20] == b"\x00\x12\x30"
    assert data[20] == 0x01 and data[21:23] == b"\x00\x23"
    assert data[24:27] == civ.freq_to_bcd(76_000, 3)          # 7.6 MHz in 100 Hz units
    assert data[51:67] == b"Repeater        "
    back = rm.decode(data)
    assert back.same_as(m)


def test_empty_channel():
    m = rm.decode(b"\x01\x00\x42\xff")
    assert m.empty and (m.bank, m.channel) == (1, 42)
    assert rm.encode(m) == b"\x01\x00\x42\xff"


def test_validate():
    m = rm.RadioMemory(1, 5, empty=False, freq=435_000_000)
    assert "144" in rm.validate(m)
    m.freq = 145_000_000
    assert rm.validate(m) is None
    m.mode = "DD"
    assert "23 cm" in rm.validate(m)


def test_csv_row_round_trip():
    m = rm.RadioMemory(3, 99, empty=False, freq=1_297_500_000, mode="DV", name="DV rpt",
                       ur="CQCQCQ", r1="ZL1ABC B", r2="ZL1ABC G")
    assert rm.from_row({k: str(v) for k, v in rm.to_row(m).items()}).same_as(m)


@pytest.fixture
def ic9700():
    models.set_current(models.IC9700)
    rc = RadioController()
    sim = SimulatorTransport()
    got = {}
    rc.memoryChannel.connect(lambda m: got.__setitem__((m.bank, m.channel), m))
    rc.connect_radio(sim, sim.addr)
    _spin(300)
    yield rc, sim, got
    rc.disconnect_radio()
    models.set_current(models.IC7760)


def test_read_write_clear_through_radio(ic9700):
    rc, sim, got = ic9700
    for ch in (1, 2, 3):
        rc.read_memory_channel(1, ch)
    _spin(1500)
    assert got[(1, 1)].name == "Calling" and got[(1, 1)].freq == 145_500_000
    assert got[(1, 2)].duplex == "-" and got[(1, 2)].offset == 600_000
    assert got[(1, 3)].empty

    new = rm.RadioMemory(1, 3, empty=False, freq=146_520_000, mode="FM", name="Simplex")
    rc.write_memory_channel(new)
    _spin(1500)
    assert rm.decode(sim.mem_channels[(1, 3)]).same_as(new)
    assert got[(1, 3)].same_as(new)                    # read back after the write

    rc.write_memory_channel(rm.RadioMemory(1, 3))      # empty = clear
    _spin(1500)
    assert (1, 3) not in sim.mem_channels and got[(1, 3)].empty


def test_memory_reads_dont_disturb_tuning(ic9700):
    """Reading a whole band while the poll runs: the frequency display still updates."""
    rc, sim, got = ic9700
    for ch in rm.CHANNELS:
        rc.read_memory_channel(2, ch)
    sim.freq[0] = 144_300_000
    _spin(5000)
    assert len([k for k in got if k[0] == 2]) == 99
    assert rc.freq[0] == 144_300_000
