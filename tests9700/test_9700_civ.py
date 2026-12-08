# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
from ic9700ctl import civ


def test_freq_bcd_roundtrip():
    for hz in (0, 1_840_000, 14_074_123, 50_313_000, 1_234_567_890):
        assert civ.bcd_to_freq(civ.freq_to_bcd(hz)) == hz


def test_freq_bcd_layout():
    # 14.074.000 Hz -> 00 40 07 14 00 (LSB first)
    assert civ.freq_to_bcd(14_074_000) == bytes([0x00, 0x40, 0x07, 0x14, 0x00])


def test_level_bcd():
    assert civ.int_to_bcd_be(128) == bytes([0x01, 0x28])
    assert civ.bcd_be_to_int(bytes([0x02, 0x55])) == 255


def test_parser_drops_truncated_frame():
    good = civ.encode(0xE0, 0x27, 0x00, bytes(range(10)), ctrl=0xB2)
    p = civ.FrameParser()
    # first frame lost its tail (no FD) before the next frame started
    out = p.feed(good[:9] + good)
    assert len(out) == 1 and out[0].body == good[5:-1]


def test_encode_and_parse():
    frame = civ.encode(0xB2, civ.CMD_SEL_FREQ, 0x00, civ.freq_to_bcd(7_074_000))
    assert frame[:5] == bytes([0xFE, 0xFE, 0xB2, 0xE0, 0x25]) and frame[-1] == 0xFD
    p = civ.FrameParser()
    # split across chunks, with noise and extra preamble
    out = p.feed(b"\x00\x11" + frame[:4]) + p.feed(frame[4:] + b"\xFE\xFE\xFE")
    out += p.feed(frame[2:])
    assert len(out) == 2
    f = out[0]
    assert (f.dst, f.src, f.cmd) == (0xB2, 0xE0, 0x25)
    assert civ.bcd_to_freq(f.body[1:6]) == 7_074_000
