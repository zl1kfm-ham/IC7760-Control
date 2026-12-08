# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
import numpy as np
import pytest

from ic9700ctl.digital import cw, rtty


def _morse_audio(text, wpm, tone, snr_db=10, fs=48_000, seed=0):
    env = cw.keying_envelope(text, wpm, rate=fs)
    # soften the edges (5 ms) like a real keyer
    r = int(0.005 * fs)
    env = np.convolve(env, np.ones(r) / r, mode="same")
    t = np.arange(len(env)) / fs
    sig = env * np.sin(2 * np.pi * tone * t)
    rng = np.random.default_rng(seed)
    # SNR measured in a 500 Hz bandwidth
    noise_sd = np.sqrt(0.5 / (10 ** (snr_db / 10)) * (fs / 2) / 500)
    pre = rng.normal(0, noise_sd, fs)                    # a second of noise first
    return np.concatenate([pre, sig + rng.normal(0, noise_sd, len(sig)), rng.normal(0, noise_sd, fs)])


def _run(dec, audio, block=960):
    out = ""
    for i in range(0, len(audio), block):
        out += dec.process(audio[i:i + block].astype(np.float32))
    return out


@pytest.mark.parametrize("wpm,tone", [(15, 600), (25, 750), (35, 520)])
def test_cw_auto_speed_and_tone(wpm, tone):
    text = "CQ CQ DE G4ABC G4ABC PSE K  TNX FER CALL UR RST 599 5NN BK"
    dec = cw.CwDecoder()
    got = _run(dec, _morse_audio("VVV VVV " + text, wpm, tone))
    assert abs(dec.tone - tone) < 10
    assert abs(dec.wpm - wpm) / wpm < 0.15
    words = got.split()
    want = text.split()
    hits = sum(1 for w in want if w in words)
    assert hits >= len(want) - 2, got


def test_cw_squelch_prints_nothing_on_noise():
    rng = np.random.default_rng(5)
    dec = cw.CwDecoder()
    assert _run(dec, rng.normal(0, 0.1, 48_000 * 5)).strip() == ""


def test_morse_timing():
    assert cw.morse_units("PARIS") == 50 - 0      # PARIS + word gap = 50 units
    assert cw.to_radio_text("cq de g4abc <ar>") == "CQ DE G4ABC ^AR"


@pytest.mark.parametrize("usb,reverse", [(False, False), (True, False), (False, True)])
def test_rtty_loopback(usb, reverse):
    text = "CQ CQ DE G4ABC G4ABC RST 599 599 QTH LONDON 73 K\n"
    audio = rtty.modulate("RYRYRY " + text, mark=2125, usb=usb, reverse=reverse, amplitude=0.5)
    rng = np.random.default_rng(1)
    audio = audio + rng.normal(0, 0.15, len(audio))
    dec = rtty.RttyDecoder()
    dec.usb, dec.reverse = usb, reverse
    got = _run(dec, audio)
    assert "CQ CQ DE G4ABC G4ABC RST 599 599 QTH LONDON 73 K" in got, repr(got)


def test_rtty_find_tones():
    audio = rtty.modulate("RYRYRYRYRYRYRYRYRYRYRYRYRYRY", mark=1445, amplitude=0.5)
    dec = rtty.RttyDecoder()
    _run(dec, audio)
    assert abs(dec.find_tones() - 1445) <= 10       # the tone filters are ~45 Hz wide
