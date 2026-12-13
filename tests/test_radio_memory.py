"""IC-7760 memory channels (1A 00): record layout, reading/writing through the (simulated) radio,
and the editor window, including copying to and from the program's own memory list."""
import csv

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from icomctl import civ
from icomctl import radio_memory as rm
from icomctl.memories import Memory, MemoryStore
from icomctl.radio import RadioController
from icomctl.simulator import SimulatorTransport

app = QApplication.instance() or QApplication([])


def _spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


# ---------------------------------------------------------------- the record
def test_record_layout_matches_the_ci_v_reference():
    m = rm.RadioMemory(5, empty=False, freq=14_074_000, mode="USB", filter=2, data=1, name="20m FT8")
    data = rm.encode(m)
    assert len(data) == rm.RECORD_LEN == 27
    assert data[0:2] == b"\x00\x05"                       # channel 0005
    assert data[2] == 0x00                                # select
    assert data[3:8] == civ.freq_to_bcd(14_074_000)       # little-endian BCD (00 40 07 14 00)
    assert data[3:8] == b"\x00\x40\x07\x14\x00"
    assert data[8] == 0x01 and data[9] == 0x02            # USB, FIL2
    assert data[10] == 0x10                               # DATA1 (high half), no tone
    assert data[11:14] == b"\x00\x08\x85" and data[14:17] == b"\x00\x08\x85"
    assert data[17:27] == b"20m FT8   "
    assert rm.decode(data).same_as(m)


def test_fm_tone_and_scan_edges():
    m = rm.RadioMemory(101, empty=False, freq=29_620_000, mode="FM", tone_mode="Tone", tone=88.5,
                       tsql=123.0, name="10m rpt", select=1)
    data = rm.encode(m)
    assert data[0:2] == b"\x01\x01"                       # P2
    assert data[2] == 0                                   # "set 0 for P1 and P2"
    assert data[10] == 0x01 and data[14:17] == b"\x00\x12\x30"
    back = rm.decode(data)
    assert (back.label, back.tone_mode, back.tsql) == ("P2", "Tone", 123.0)


def test_empty_channel_and_clear():
    m = rm.decode(b"\x00\x42\xff")
    assert m.empty and m.channel == 42
    assert rm.encode(m) == b"\x00\x42\xff"                # clear = channel + FF


def test_longer_record_keeps_unknown_bytes():
    """If a radio sends more than the reference shows, the extra bytes go back unchanged."""
    base = rm.encode(rm.RadioMemory(7, empty=False, freq=7_074_000, name="40m"))
    longer = base[:17] + b"\x01\x02\x03" + base[17:]
    m = rm.decode(longer)
    assert (m.freq, m.name, m.extra) == (7_074_000, "40m", b"\x01\x02\x03")
    m.name = "40m FT8"
    assert rm.encode(m)[17:20] == b"\x01\x02\x03"


def test_validate():
    m = rm.RadioMemory(1, empty=False, freq=145_000_000)
    assert "60" in rm.validate(m)
    m.freq = 50_313_000
    assert rm.validate(m) is None
    m.name = "much too long a name"
    assert "10" in rm.validate(m)


def test_csv_row_round_trip():
    m = rm.RadioMemory(100, empty=False, freq=14_000_000, mode="CW", filter=3, name="P1 edge")
    row = {k: str(v) for k, v in rm.to_row(m).items()}
    assert row["channel"] == "P1"
    assert rm.from_row(row).same_as(m)


def test_program_memory_conversion():
    app_mem = Memory(name="A very long name", freq_hz=7_074_000, mode="USB", data=True, filter=2)
    m = rm.from_app(app_mem, 12)
    assert (m.channel, m.freq, m.mode, m.data, m.filter, m.name) == (12, 7_074_000, "USB", 1, 2, "A very lon")
    back = Memory(**rm.to_app_fields(m))
    assert (back.freq_hz, back.mode, back.data, back.filter) == (7_074_000, "USB", True, 2)


# ---------------------------------------------------------------- through the radio
@pytest.fixture
def radio():
    rc = RadioController()
    sim = SimulatorTransport()
    got = {}
    rc.memoryChannel.connect(lambda m: got.__setitem__(m.channel, m))
    rc.connect_radio(sim, sim.addr)
    _spin(300)
    yield rc, sim, got
    rc.disconnect_radio()


def test_read_write_clear_through_radio(radio):
    rc, sim, got = radio
    for ch in (1, 5, 100):
        rc.read_memory_channel(ch)
    _spin(1500)
    assert got[1].name == "80m FT8" and got[1].freq == 3_573_000 and got[1].data == 1
    assert got[5].empty and got[100].empty
    rc.write_memory_channel(rm.RadioMemory(5, empty=False, freq=21_074_000, data=1, name="15m FT8"))
    _spin(1500)
    assert got[5].name == "15m FT8" and rm.decode(sim.mem_channels[5]).freq == 21_074_000
    rc.write_memory_channel(rm.RadioMemory(5))
    _spin(1500)
    assert 5 not in sim.mem_channels and got[5].empty


# ---------------------------------------------------------------- the editor window
@pytest.fixture
def dlg(monkeypatch, tmp_path):
    from icomctl.ui.radio_memory_dialog import COL, RadioMemoryDialog
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    rc = RadioController()
    sim = SimulatorTransport()
    rc.connect_radio(sim, sim.addr)
    _spin(300)
    store = MemoryStore(tmp_path / "memories.json")
    refreshed = []
    d = RadioMemoryDialog(rc, store, lambda: 0, on_store_changed=lambda: refreshed.append(1))
    for _ in range(40):                  # reads all 101 channels at open
        _spin(250)
        if not d._reading:
            break
    yield d, sim, COL, store, refreshed
    d._changed = lambda: []              # no "unsaved changes" question on close
    d.close()
    rc.disconnect_radio()


def test_reads_all_channels_at_open(dlg):
    d, sim, COL, *_ = dlg
    assert not d._reading and not d.unreadable
    assert len(d.orig) == len(rm.ALL_CHANNELS)
    assert d.table.item(0, COL["Name"]).text() == "80m FT8"
    assert d.table.item(0, COL["DATA"]).text() == "D1"
    assert d.table.item(4, COL["Name"]).text() == "(empty)"
    assert d.table.item(100, COL["Ch"]).text() == "P2"


def test_edit_and_write(dlg):
    d, sim, COL, *_ = dlg
    d.table.item(2, COL["Name"]).setText("20m DX")
    d.table.item(2, COL["Frequency (MHz)"]).setText("14.195")
    assert d._changed() == [3]
    d.write_changes()
    _spin(1500)
    m = rm.decode(sim.mem_channels[3])
    assert (m.name, m.freq) == ("20m DX", 14_195_000)
    assert d._changed() == [] and not d.bad


def test_out_of_range_frequency_is_flagged_not_written(dlg):
    d, sim, COL, *_ = dlg
    d.table.item(1, COL["Frequency (MHz)"]).setText("145.5")
    assert 2 in d.bad
    before = dict(sim.mem_channels)
    d.write_changes()
    _spin(800)
    assert sim.mem_channels == before


def test_clear_channel(dlg):
    d, sim, COL, *_ = dlg
    d.table.selectRow(1)
    d.clear_selected()
    d.write_changes()
    _spin(1500)
    assert 2 not in sim.mem_channels
    assert d.table.item(1, COL["Name"]).text() == "(empty)"


def test_copy_channels_to_program_list(dlg):
    d, sim, COL, store, refreshed = dlg
    d.table.selectRow(0)
    d.to_program()
    assert [(m.name, m.freq_hz, m.data) for m in store.items] == [("80m FT8", 3_573_000, True)]
    assert refreshed
    d.to_program()                       # not added twice
    assert len(store.items) == 1


def test_fill_empty_channels_from_program_list(dlg):
    d, sim, COL, store, _ = dlg
    store.items = [Memory("20m FT8", 14_074_000, "USB", True, 1),
                   Memory("40m FT8", 7_074_000, "USB", True, 1)]   # already in channel 2
    d.table.selectRow(4)                 # start at channel 5
    d.from_program()
    assert d._changed() == [5]
    d.write_changes()
    _spin(1500)
    m = rm.decode(sim.mem_channels[5])
    assert (m.name, m.freq, m.data) == ("20m FT8", 14_074_000, 1)


def test_csv_export_and_import(dlg, tmp_path):
    d, sim, COL, *_ = dlg
    path = tmp_path / "radio.csv"
    assert d.write_csv(str(path)) == 5
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    rows[0]["channel"], rows[0]["name"] = "50", "copy"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rm.CSV_FIELDS)
        w.writeheader()
        w.writerow(rows[0])
    assert d.read_csv(str(path)) == (1, 0)
    assert d._changed() == [50]
