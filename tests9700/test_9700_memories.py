# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
from ic9700ctl.memories import Memory, MemoryStore


def test_store_save_reload_and_csv(tmp_path):
    st = MemoryStore(tmp_path / "m.json")
    st.add(Memory("FT8 20m", 14_074_000, "USB", True, 1))
    st.add(Memory("CW 40m", 7_030_000, "CW", False, 2, "QRP"))
    again = MemoryStore(tmp_path / "m.json")
    assert [m.name for m in again.items] == ["FT8 20m", "CW 40m"]
    assert again.items[0].mode_label == "USB-D"
    csv_path = tmp_path / "m.csv"
    again.export_csv(str(csv_path))
    other = MemoryStore(tmp_path / "o.json")
    assert other.import_csv(str(csv_path)) == 2
    assert other.items[1].freq_hz == 7_030_000 and other.items[1].note == "QRP"
    # a hand-made CSV with MHz instead of Hz is accepted too
    (tmp_path / "h.csv").write_text("name,freq_mhz,mode\nBeacon,28.2,CW\nbad,,\n", encoding="utf-8")
    assert other.import_csv(str(tmp_path / "h.csv")) == 1
    assert other.items[-1].freq_hz == 28_200_000
    other.remove(0)
    assert len(MemoryStore(tmp_path / "o.json").items) == 2
