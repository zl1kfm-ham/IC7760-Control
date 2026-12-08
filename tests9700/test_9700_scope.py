# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Scope sweep assembly and LAN packet de-duplication."""
import struct

from PySide6.QtCore import QCoreApplication

from ic9700ctl import civ
from ic9700ctl.icomlan import IcomLanTransport, header
from ic9700ctl.radio import RadioController

app = QCoreApplication.instance() or QCoreApplication([])


def _scope_frames(rx, total, chunks):
    frames = [civ.encode(0xE0, civ.CMD_SCOPE, 0x00, rx, civ.int_to_bcd_be(1, 1), civ.int_to_bcd_be(total, 1),
                         0x00, civ.freq_to_bcd(14_074_000), civ.freq_to_bcd(50_000), 0x00, ctrl=0xB2)]
    for i, c in enumerate(chunks):
        frames.append(civ.encode(0xE0, civ.CMD_SCOPE, 0x00, rx, civ.int_to_bcd_be(i + 2, 1),
                                 civ.int_to_bcd_be(total, 1), bytes(c), ctrl=0xB2))
    return frames


def _collect(rc):
    got = []
    rc.scopeFrame.connect(lambda rx, lo, hi, a: got.append((rx, lo, hi, a.tolist())))
    return got


def test_scope_sweep_assembles():
    rc = RadioController(); got = _collect(rc)
    for f in _scope_frames(0, 3, [[10, 20], [30, 40]]):
        rc._on_bytes(f)
    assert got == [(0, 14_024_000, 14_124_000, [10, 20, 30, 40])]


def test_scope_center_flag_tracked():
    rc = RadioController(); _collect(rc)
    for f in _scope_frames(0, 2, [[1, 2]]):          # header mode byte 0x00 = centre
        rc._on_bytes(f)
    assert rc.scope_center[0] is True


def test_scope_axis_fixed_matches_radio():
    from ic9700ctl.ui.widgets import scope_axis
    grid, labels, left, right = scope_axis(14_000_000, 14_350_000, False)
    assert (left, right) == ("14.000", "14.350")
    assert [t for _, t in labels] == ["14.05", "14.10", "14.15", "14.20", "14.25", "14.30"]
    assert grid[0] == 14_025_000 and len(grid) == 13          # 25 kHz grid


def test_scope_axis_center_matches_radio():
    from ic9700ctl.ui.widgets import scope_axis
    grid, labels, left, right = scope_axis(14_145_000, 14_245_000, True)
    assert (left, right) == ("-50k", "+50k")
    assert [t for _, t in labels] == ["-40", "-30", "-20", "-10", "0", "+10", "+20", "+30", "+40"]
    assert len(grid) == 9                                     # 10 kHz grid
    _, labels, left, _ = scope_axis(14_192_500, 14_197_500, True)
    assert left == "-2.5k" and labels[0][1] == "-2"


def test_scope_missing_packet_drops_sweep():
    rc = RadioController(); got = _collect(rc)
    frames = _scope_frames(0, 4, [[1], [2], [3]])
    for f in frames[:2] + frames[3:]:   # packet 3 lost
        rc._on_bytes(f)
    assert got == [] and rc.scope_stats["dropped"] == 1


def test_scope_out_of_range_rejected():
    rc = RadioController(); got = _collect(rc)
    for f in _scope_frames(0, 2, [[10, 201]]):     # IC-7760 maximum is 200
        rc._on_bytes(f)
    assert got == [] and rc.scope_stats["bad"] == 1


def test_scope_full_ic7760_range_accepted():
    rc = RadioController(); got = _collect(rc)
    for f in _scope_frames(0, 2, [[0, 160, 200]]):
        rc._on_bytes(f)
    assert got and got[0][3] == [0, 160, 200]


def test_rx_prefixed_reply_decoded_with_or_without_wrapper():
    rc = RadioController()
    seen = []
    rc.rxFuncChanged.connect(lambda rx, n, v: seen.append((rx, n, v)))
    # wrapped: 29 01 16 22 01  -> SUB NB on
    rc._on_bytes(civ.encode(0xE0, civ.CMD_RX, 0x01, civ.CMD_FUNC, civ.FN_NB, 0x01, ctrl=0xB2))
    # attenuator has no sub-command: 29 00 11 12 -> MAIN ATT 12 dB
    rc._on_bytes(civ.encode(0xE0, civ.CMD_RX, 0x00, civ.CMD_ATT, 0x12, ctrl=0xB2))
    assert (1, "NB", 1) in seen and (0, "ATT", 12) in seen


def test_filter_width_codec():
    assert civ.filter_width_hz("USB", 0) == 50
    assert civ.filter_width_hz("USB", 9) == 500
    assert civ.filter_width_hz("USB", 34) == 3000
    assert civ.filter_width_hz("AM", 29) == 6000
    for hz in (50, 250, 500, 600, 2400, 3600):
        assert civ.filter_width_hz("USB", civ.filter_width_index("USB", hz)) == hz
    assert civ.scope_ref_db(civ.scope_ref_bytes(-10.5)) == -10.5


def _civ_pkt(seq, payload):
    p = header(0x15 + len(payload), 0, seq, 1, 2) + bytes([0xC1]) + struct.pack("<H", len(payload)) \
        + bytes([0, 0]) + payload
    return bytes(p)


def test_lan_long_frame_not_truncated():
    """A scope sweep is longer than 255 bytes; its length must not wrap (IC-7760 sent 455)."""
    t = IcomLanTransport("127.0.0.1", "u", "p")
    out = []
    t.on_data = out.append
    frame = civ.encode(0xE0, civ.CMD_SCOPE, 0x00, 0x00, 0x01, 0x01, bytes(450), ctrl=0xB2)
    assert len(frame) > 255
    t._rx_civ(_civ_pkt(1, frame))
    assert out == [frame] and t.stats["bad_length"] == 0


def test_lan_duplicates_and_gaps():
    t = IcomLanTransport("127.0.0.1", "u", "p")
    out = []
    t.on_data = out.append
    a = civ.encode(0xE0, 0x03, civ.freq_to_bcd(7_000_000), ctrl=0xB2)
    t._rx_civ(_civ_pkt(5, a))
    t._rx_civ(_civ_pkt(5, a))            # duplicate: dropped
    t._rx_civ(_civ_pkt(7, b"\x11\x22\xFD"))  # 6 lost, 7 is a mid-frame tail: skipped
    t._rx_civ(_civ_pkt(8, a))            # next frame start: delivered
    t._rx_civ(_civ_pkt(4, a))            # late: dropped
    assert out == [a, a]
    assert t.stats["duplicates"] == 1 and t.stats["lost"] == 1 and t.stats["late"] == 1
