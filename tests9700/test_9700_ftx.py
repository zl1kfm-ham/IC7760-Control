# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
import numpy as np
import pytest

from ic9700ctl.digital import ftx
from ic9700ctl.digital import ftx_message as m
from ic9700ctl.digital.ftx_tables import LDPC_GENERATOR


def test_tables_consistent():
    assert len(LDPC_GENERATOR) == 83 and all(len(h) == 24 for h in LDPC_GENERATOR)
    rng = np.random.default_rng(1)
    for _ in range(20):
        a91 = ftx.add_crc(rng.integers(0, 2, 77))
        assert ftx.check_crc(a91)
        assert ftx.parity_ok(ftx.ldpc_encode(a91))     # generator and parity checks agree


@pytest.mark.parametrize("text", [
    "CQ K1ABC FN42", "K1ABC W9XYZ -12", "W9XYZ K1ABC R-05", "K1ABC W9XYZ RR73", "K1ABC W9XYZ 73",
    "K1ABC W9XYZ RRR", "CQ DX G4ABC IO91", "CQ 123 K1ABC FN42", "ZL1ABC/R VK2XYZ QF56",
    "K1ABC W9XYZ +05", "HELLO WORLD", "TNX 73 GL", "CQ PJ4/K1ABC", "G4ABC/P W1AW/P JO01",
])
def test_pack_roundtrip(text):
    h = m.CallHashes()
    assert m.unpack(m.pack(text), h) == text


def test_hashed_call_resolved_after_heard():
    h = m.CallHashes()
    h.add("PJ4/K1ABC")
    h.add("W9XYZ")
    assert m.unpack(m.pack("W9XYZ PJ4/K1ABC RR73"), h) == "<W9XYZ> PJ4/K1ABC RR73"
    assert m.unpack(m.pack("<PJ4/K1ABC> W9XYZ -10"), h) == "<PJ4/K1ABC> W9XYZ -10"


def test_bp_corrects_errors():
    rng = np.random.default_rng(2)
    cw = ftx.ldpc_encode(ftx.add_crc(rng.integers(0, 2, 77)))
    llr = (2.0 * cw - 1) * 2.5 + rng.normal(0, 1.6, 174)
    assert ((llr > 0) != cw).sum() > 0               # some raw bit errors
    bits, ok = ftx.bp_decode(llr)
    assert ok[0] and (bits[0] == cw).all()


@pytest.mark.parametrize("mode,snr", [(ftx.FT8, -16), (ftx.FT4, -12)])
def test_decode_synthetic_slot(mode, snr):
    """Two signals plus noise in one slot; both decode with the right DT, frequency, SNR."""
    rng = np.random.default_rng(3)
    t_first = -1.0
    n = int((mode.slot - 0.5 - t_first) * ftx.FS)
    x = np.zeros(n)
    sigs = [("CQ K1ABC FN42", 1000.0, 0.1), ("K1ABC W9XYZ -12", 1612.5, -0.3)]
    noise_sd = 1.0
    # SNR in 2500 Hz: signal power / (noise density * 2500); noise density = sd^2 / (FS/2)
    amp = np.sqrt(2 * (noise_sd ** 2 / (ftx.FS / 2)) * 2500 * 10 ** (snr / 10))
    for text, f0, dt in sigs:
        w = ftx.synth(ftx.encode(text, mode), mode, f0, fs=ftx.FS, amplitude=amp)
        start = int((mode.start + dt - t_first) * ftx.FS)
        x[start:start + len(w)] += w[: n - start]
    x += rng.normal(0, noise_sd, n)
    res = ftx.Decoder(mode).decode(x, t_first)
    got = {d.text: d for d in res}
    for text, f0, dt in sigs:
        assert text in got, f"{text} not decoded; got {list(got)}"
        d = got[text]
        assert abs(d.freq - f0) < mode.spacing / 2
        assert abs(d.dt - dt) < 0.05
        assert abs(d.snr - snr) <= 4
