# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""FT8 / FT4 modem: encode a message to tones and audio, and decode a slot of audio.

Encoding: 77 message bits (+ FT4 scrambling) -> CRC-14 -> (174,91) LDPC -> Gray-coded
8-FSK (FT8) or 4-FSK (FT4) tones with Costas sync blocks -> GFSK audio.

Decoding (one receive slot at 12 kHz):
  1. spectrogram (half-symbol steps, half-tone bins)
  2. Costas-array sync search over time and frequency -> candidates
  3. per candidate: fine time/frequency search, matched-filter tone energies
  4. soft bits -> belief-propagation LDPC decoding (all candidates at once) -> CRC check
  5. decoded signals are rebuilt and subtracted, then the search runs again, so weaker
     signals hidden under strong ones are found too.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import ftx_message as msg
from .ftx_tables import (CRC_POLY, FT4_COSTAS, FT4_GRAY, FT4_XOR, FT8_COSTAS, FT8_GRAY,
                         LDPC_GENERATOR, LDPC_NM)

FS = 12_000          # decoder sample rate
N, K, M = 174, 91, 83


# ---------------------------------------------------------------- mode descriptions
@dataclass(frozen=True)
class Mode:
    name: str
    slot: float              # seconds per T/R period
    sym: float               # seconds per symbol (tone spacing = 1/sym)
    ntones: int
    bits_per_sym: int
    nsym: int                # channel symbols including sync (and FT4 ramp symbols)
    sync: tuple              # (symbol index, tone) pairs
    data_pos: tuple          # symbol indices that carry data
    gray: tuple
    bt: float
    start: float = 0.5       # nominal start of transmission within the slot
    ramp_symbols: int = 0    # FT4: one ramp symbol at each end

    @property
    def nsps(self) -> int:
        return int(round(self.sym * FS))

    @property
    def spacing(self) -> float:
        return 1.0 / self.sym

    @property
    def duration(self) -> float:
        return self.nsym * self.sym


def _ft8() -> Mode:
    sync = tuple((b + i, t) for b in (0, 36, 72) for i, t in enumerate(FT8_COSTAS))
    sp = {s for s, _ in sync}
    return Mode("FT8", 15.0, 0.160, 8, 3, 79, sync, tuple(i for i in range(79) if i not in sp), FT8_GRAY, 2.0)


def _ft4() -> Mode:
    sync = tuple((b + i, t) for b, pat in zip((1, 34, 67, 100), FT4_COSTAS) for i, t in enumerate(pat))
    sp = {s for s, _ in sync} | {0, 104}
    return Mode("FT4", 7.5, 0.048, 4, 2, 105, sync, tuple(i for i in range(105) if i not in sp), FT4_GRAY,
                1.0, ramp_symbols=1)


FT8 = _ft8()
FT4 = _ft4()
MODES = {"FT8": FT8, "FT4": FT4}

# ---------------------------------------------------------------- CRC + LDPC
_GEN = np.array([[(int(h, 16) >> (95 - j)) & 1 for j in range(K)] for h in LDPC_GENERATOR], dtype=np.uint8)
_NM = [[i - 1 for i in row if i] for row in LDPC_NM]
_FT4_XOR_BITS = np.array([(FT4_XOR[i // 8] >> (7 - i % 8)) & 1 for i in range(77)], dtype=np.uint8)


def crc14(bits) -> int:
    reg = 0
    for b in bits:
        top = (reg >> 13) & 1
        reg = (reg << 1) & 0x3FFF
        if top ^ int(b):
            reg ^= CRC_POLY
    return reg


def add_crc(bits77) -> np.ndarray:
    c = crc14(list(bits77) + [0] * 5)
    return np.array(list(bits77) + [(c >> (13 - i)) & 1 for i in range(14)], dtype=np.uint8)


def check_crc(bits91) -> bool:
    b = [int(x) for x in bits91]
    want = 0
    for x in b[77:91]:
        want = (want << 1) | x
    return crc14(b[:77] + [0] * 5) == want


def ldpc_encode(bits91) -> np.ndarray:
    a = np.asarray(bits91, dtype=np.uint8)
    parity = (_GEN.astype(np.int32) @ a.astype(np.int32)) % 2
    return np.concatenate([a, parity.astype(np.uint8)])


def parity_ok(cw) -> bool:
    return all(sum(int(cw[i]) for i in row) % 2 == 0 for row in _NM)


# edge tables for the batch belief-propagation decoder
_EDGE_CHECK, _EDGE_VAR = [], []
for _m, _row in enumerate(_NM):
    for _n in _row:
        _EDGE_CHECK.append(_m)
        _EDGE_VAR.append(_n)
_EDGE_CHECK = np.array(_EDGE_CHECK)
_EDGE_VAR = np.array(_EDGE_VAR)
_E = len(_EDGE_VAR)
_CE = np.full((M, 7), _E)               # check -> its edges (padded with a dummy edge)
_CV = np.full((M, 7), N)                # check -> its variables (padded with a dummy bit)
for _m, _row in enumerate(_NM):
    for _k, _n in enumerate(_row):
        _CE[_m, _k] = [e for e in range(_E) if _EDGE_CHECK[e] == _m and _EDGE_VAR[e] == _n][0]
        _CV[_m, _k] = _n
_VE = np.zeros((N, 3), dtype=int)       # variable -> its 3 edges
for _n in range(N):
    _VE[_n] = np.nonzero(_EDGE_VAR == _n)[0]
_VALID = _CE < _E


def bp_decode(llr: np.ndarray, iterations: int = 40) -> tuple[np.ndarray, np.ndarray]:
    """Belief propagation for a batch. llr: (B, 174), positive = bit 1 more likely.
    Returns (hard bits (B,174), ok (B,)) where ok means every parity check passed."""
    llr = np.atleast_2d(llr).astype(np.float64)
    B = llr.shape[0]
    L = -llr                                    # internal: log P(0)/P(1)
    tov = np.zeros((B, _E))
    best = (llr > 0).astype(np.uint8)
    ok = np.zeros(B, dtype=bool)
    active = np.ones(B, dtype=bool)
    for _ in range(iterations + 1):
        total = L + tov[:, _VE].sum(axis=2)
        hard = (total < 0).astype(np.uint8)
        ext = np.concatenate([hard, np.zeros((B, 1), dtype=np.uint8)], axis=1)
        synd_ok = (ext[:, _CV].sum(axis=2) % 2 == 0).all(axis=1)
        newly = synd_ok & active
        best[newly] = hard[newly]
        ok |= newly
        active &= ~synd_ok
        if not active.any():
            break
        toc = total[:, _EDGE_VAR] - tov
        t = np.tanh(np.clip(toc, -40, 40) / 2)
        T = np.concatenate([t, np.ones((B, 1))], axis=1)[:, _CE]          # (B, M, 7)
        left = np.cumprod(np.concatenate([np.ones((B, M, 1)), T[:, :, :-1]], axis=2), axis=2)
        right = np.cumprod(np.concatenate([np.ones((B, M, 1)), T[:, :, :0:-1]], axis=2), axis=2)[:, :, ::-1]
        excl = np.clip(left * right, -0.9999999, 0.9999999)
        msgs = 2 * np.arctanh(excl)
        new = np.zeros((B, _E + 1))
        new[:, _CE[_VALID]] = msgs[:, _VALID]
        tov = np.where(active[:, None], new[:, :_E], tov)
    return best, ok


# ---------------------------------------------------------------- message <-> tones
def bits_to_tones(bits77, mode: Mode) -> list[int]:
    b = np.asarray(bits77, dtype=np.uint8)
    if mode is FT4:
        b = b ^ _FT4_XOR_BITS
    cw = ldpc_encode(add_crc(b))
    tones = [0] * mode.nsym
    for s, t in mode.sync:
        tones[s] = t
    k = mode.bits_per_sym
    for i, s in enumerate(mode.data_pos):
        v = 0
        for j in range(k):
            v = (v << 1) | int(cw[i * k + j])
        tones[s] = mode.gray[v]
    return tones


def encode(text: str, mode: Mode) -> list[int]:
    return bits_to_tones(msg.pack(text), mode)


def _gfsk_pulse(nsps: int, bt: float) -> np.ndarray:
    c = math.pi * math.sqrt(2 / math.log(2))
    t = np.arange(3 * nsps) / nsps - 1.5
    erf = np.vectorize(math.erf)
    return (erf(c * bt * (t + 0.5)) - erf(c * bt * (t - 0.5))) / 2


def synth(tones, mode: Mode, f0: float, fs: int = 48_000, amplitude: float = 1.0) -> np.ndarray:
    """GFSK waveform for a tone sequence, tone 0 at f0 Hz."""
    nsps = int(round(mode.sym * fs))
    n = len(tones)
    pulse = _gfsk_pulse(nsps, mode.bt)
    hdphi = 2 * math.pi / nsps                       # modulation index 1
    dphi = np.zeros((n + 2) * nsps)
    for j, t in enumerate(tones):
        dphi[j * nsps:j * nsps + 3 * nsps] += hdphi * pulse * t
    dphi[0:2 * nsps] += hdphi * tones[0] * pulse[nsps:3 * nsps]
    dphi[n * nsps:(n + 2) * nsps] += hdphi * tones[-1] * pulse[0:2 * nsps]
    dphi = dphi[nsps:nsps + n * nsps] + 2 * math.pi * f0 / fs
    wave = np.sin(np.cumsum(dphi) - dphi[0])
    nr = nsps * mode.ramp_symbols if mode.ramp_symbols else nsps // 8
    ramp = (1 - np.cos(np.pi * np.arange(nr) / nr)) / 2
    wave[:nr] *= ramp
    wave[-nr:] *= ramp[::-1]
    return (amplitude * wave).astype(np.float32)


# ---------------------------------------------------------------- decoding
@dataclass
class Decode:
    text: str
    snr: int
    dt: float          # seconds, relative to the nominal start (0.5 s into the slot)
    freq: float        # Hz, audio frequency of tone 0
    bits: tuple = field(repr=False, default=())


PAD = 4 * FS          # zero padding around the slot so any candidate position is in range


def _tone_basis(f0: float, mode: Mode) -> np.ndarray:
    """(nsps, 2*ntones) real matrix: cos and sin at each tone (a real DFT at those tones)."""
    n = np.arange(mode.nsps)
    ph = 2 * np.pi * np.outer(n, f0 + np.arange(mode.ntones) * mode.spacing) / FS
    return np.concatenate([np.cos(ph), np.sin(ph)], axis=1)


def _energies(xp: np.ndarray, n0: int, basis: np.ndarray, mode: Mode, symbols) -> np.ndarray:
    """|DFT|^2 of the listed symbols at the mode's tones -> (len(symbols), ntones).
    xp is the slot audio with PAD zeros each side; n0 is relative to the unpadded audio."""
    nsps, nt = mode.nsps, mode.ntones
    a = n0 + PAD
    seg = xp[a:a + mode.nsym * nsps].reshape(mode.nsym, nsps)[list(symbols)]
    r = seg @ basis
    return r[:, :nt] ** 2 + r[:, nt:] ** 2


def _matched_energies(x: np.ndarray, n0: int, f0: float, mode: Mode, symbols) -> np.ndarray:
    """Convenience form for unpadded audio (used by tests and small jobs)."""
    xp = np.pad(np.asarray(x, dtype=np.float64), (PAD, PAD))
    return _energies(xp, n0, _tone_basis(f0, mode), mode, symbols)


_TONE_BITS = {}


def _bit_tables(mode: Mode):
    if mode.name not in _TONE_BITS:
        k = mode.bits_per_sym
        inv = {mode.gray[v]: v for v in range(mode.ntones)}
        ones = [[t for t in range(mode.ntones) if (inv[t] >> (k - 1 - b)) & 1] for b in range(k)]
        zeros = [[t for t in range(mode.ntones) if not (inv[t] >> (k - 1 - b)) & 1] for b in range(k)]
        _TONE_BITS[mode.name] = (ones, zeros)
    return _TONE_BITS[mode.name]


def _soft_bits(E: np.ndarray, mode: Mode) -> np.ndarray:
    """Tone energies of the data symbols -> 174 LLRs (WSJT-X style: magnitudes, max-log,
    normalised)."""
    mag = np.sqrt(E)
    ones, zeros = _bit_tables(mode)
    k = mode.bits_per_sym
    llr = np.empty((E.shape[0], k))
    for b in range(k):
        llr[:, b] = mag[:, ones[b]].max(axis=1) - mag[:, zeros[b]].max(axis=1)
    llr = llr.reshape(-1)[:N]
    sd = llr.std()
    return 2.83 * llr / sd if sd > 0 else llr


class Decoder:
    """Decodes FT8/FT4 slots. Keep one per mode so callsign hashes are remembered."""

    def __init__(self, mode: Mode = FT8) -> None:
        self.mode = mode
        self.hashes = msg.CallHashes()
        self.fmin, self.fmax = 200.0, 3000.0
        self.max_candidates = 250
        self.passes = 3

    def decode(self, audio: np.ndarray, t_first: float) -> list[Decode]:
        """audio: 12 kHz float samples; t_first: time of the first sample in seconds
        relative to the slot start (e.g. -1.0)."""
        x = np.asarray(audio, dtype=np.float64).copy()
        if not len(x) or not np.any(x):
            return []
        x /= (np.std(x) or 1.0)
        found: dict[tuple, Decode] = {}
        for _pass in range(self.passes):
            new = self._one_pass(x, t_first, found)
            if not new:
                break
            for d, n0, tones in new:
                found[d.bits] = d
                self._subtract(x, n0, d.freq, tones)
        return sorted(found.values(), key=lambda d: d.freq)

    # -- one search + decode pass
    def _one_pass(self, x, t_first, found):
        mode = self.mode
        nsps = mode.nsps
        step = nsps // 2
        nfft = 2 * nsps
        binw = FS / nfft                     # half the tone spacing
        nfr = (len(x) - nsps) // step + 1
        if nfr < 4:
            return []
        win = np.hanning(nsps)
        idx = np.arange(nfr)[:, None] * step + np.arange(nsps)[None, :]
        P = np.abs(np.fft.rfft(x[idx] * win, n=nfft, axis=1)) ** 2
        # start frames to search: DT from -2.0 to +2.5 s
        t_lo = int(math.floor((mode.start - 2.0 - t_first) * FS / step))
        t_hi = int(math.ceil((mode.start + 2.5 - t_first) * FS / step))
        last_sym_frame = 2 * (mode.nsym - 1)
        pad_lo = max(0, -t_lo)
        pad_hi = max(0, t_hi + last_sym_frame + 1 - nfr)
        floor = np.median(P, axis=0)
        Pp = np.concatenate([np.repeat(floor[None], pad_lo, 0), P, np.repeat(floor[None], pad_hi, 0)])
        t0s = np.arange(t_lo, t_hi + 1) + pad_lo
        kmin = max(1, int(self.fmin / binw))
        kmax = min(P.shape[1] - 2 * mode.ntones, int(self.fmax / binw))
        nk = kmax - kmin
        if nk <= 0:
            return []
        num = np.zeros((len(t0s), nk))
        den = np.zeros((len(t0s), nk))
        for s, tone in mode.sync:
            rows = Pp[t0s + 2 * s]
            num += rows[:, kmin + 2 * tone:kmin + 2 * tone + nk]
            for j in range(mode.ntones):
                den += rows[:, kmin + 2 * j:kmin + 2 * j + nk]
        score = num / np.maximum(den / mode.ntones, 1e-12)     # ~1 for noise, up to ntones
        # local maxima above threshold
        cands = []
        pad = np.pad(score, 1, constant_values=0)
        peak = np.ones_like(score, dtype=bool)
        for dt in (-1, 0, 1):
            for dk in (-1, 0, 1):
                if dt or dk:
                    peak &= score >= pad[1 + dt:1 + dt + score.shape[0], 1 + dk:1 + dk + nk]
        ti, ki = np.nonzero(peak & (score > 1.35))
        order = np.argsort(-score[ti, ki])[: self.max_candidates]
        for o in order:
            t_frame = t0s[ti[o]] - pad_lo
            cands.append((t_frame * step, (kmin + ki[o]) * binw))
        if not cands:
            return []
        # refine each candidate and collect soft bits
        llrs, info = [], []
        sync_syms = [s for s, _ in mode.sync]
        sync_tones = np.array([t for _, t in mode.sync])
        # noise per matched-filter bin, from the median of the spectrogram (for SNR)
        noise_var = np.median(P[:, kmin:kmax]) / math.log(2) / (win ** 2).sum()
        noise_E = nsps * noise_var
        xp = np.pad(x, (PAD, PAD))
        dns = (-step // 2, -step // 4, 0, step // 4, step // 2)
        rows = np.arange(len(sync_syms))
        for n0, f0 in cands:
            if not (-PAD <= n0 - step and n0 + step + mode.nsym * nsps <= len(x) + PAD):
                continue
            best = None
            for df in (-binw / 2, 0.0, binw / 2):
                basis = _tone_basis(f0 + df, mode)
                for dn in dns:
                    E = _energies(xp, n0 + dn, basis, mode, sync_syms)
                    q = E[rows, sync_tones].sum() / (E.sum() + 1e-12)
                    if best is None or q > best[0]:
                        best = (q, n0 + dn, f0 + df, basis)
            _q, n1, f1, basis = best
            E = _energies(xp, n1, basis, mode, mode.data_pos)
            llrs.append(_soft_bits(E, mode))
            info.append((n1, f1, basis))
        if not llrs:
            return []
        bits, ok = bp_decode(np.array(llrs))
        out, seen = [], set(found)
        for i in np.nonzero(ok)[0]:
            cw = bits[i]
            if not check_crc(cw[:K]):
                continue
            b77 = cw[:77].copy()
            if mode is FT4:
                b77 ^= _FT4_XOR_BITS
            if not b77.any():
                continue
            key = tuple(int(v) for v in b77)
            if key in seen:
                continue
            seen.add(key)
            n1, f1, basis = info[i]
            tones = bits_to_tones(b77, mode)
            E = _energies(xp, n1, basis, mode, range(mode.nsym))
            sig = E[np.arange(mode.nsym), tones]
            ratio = max(1e-3, sig.mean() / max(noise_E, 1e-12) - 1)
            snr = int(round(10 * math.log10(ratio) + 10 * math.log10(mode.spacing / 2500)))
            snr = max(-28, min(30, snr))
            dt = t_first + n1 / FS - mode.start
            text = msg.unpack(b77, self.hashes)
            out.append((Decode(text, snr, round(dt, 2), round(f1, 1), key), n1, tones))
        return out

    def _subtract(self, x: np.ndarray, n0: int, f0: float, tones) -> None:
        """Remove a decoded signal: rebuild it, estimate its slowly varying complex
        amplitude, and subtract."""
        mode = self.mode
        ref = synth(tones, mode, f0, fs=FS).astype(np.float64)
        # complex reference: same phase track, analytic
        nsps = mode.nsps
        ph = _phase_track(tones, mode, f0)
        cref = np.exp(1j * ph)
        a, b = max(0, n0), min(len(x), n0 + len(cref))
        if b - a < nsps:
            return
        seg = x[a:b]
        r = cref[a - n0:b - n0]
        env = np.abs(ref[a - n0:b - n0]) > 0
        prod = seg * np.conj(r)
        w = np.ones(nsps) / nsps
        amp = 2 * np.convolve(prod, w, mode="same")
        x[a:b] -= np.real(amp * r) * env


def _phase_track(tones, mode: Mode, f0: float) -> np.ndarray:
    nsps = mode.nsps
    n = len(tones)
    pulse = _gfsk_pulse(nsps, mode.bt)
    hd = 2 * math.pi / nsps
    dphi = np.zeros((n + 2) * nsps)
    for j, t in enumerate(tones):
        dphi[j * nsps:j * nsps + 3 * nsps] += hd * pulse * t
    dphi[0:2 * nsps] += hd * tones[0] * pulse[nsps:3 * nsps]
    dphi[n * nsps:(n + 2) * nsps] += hd * tones[-1] * pulse[0:2 * nsps]
    dphi = dphi[nsps:nsps + n * nsps] + 2 * math.pi * f0 / FS
    return np.cumsum(dphi) - dphi[0]


def resample_48k_to_12k(x: np.ndarray) -> np.ndarray:
    """Band-limit and decimate by 4 (FFT method: exact, fine for whole slots)."""
    x = np.asarray(x, dtype=np.float64)
    n = len(x) - len(x) % 4
    if n <= 0:
        return np.zeros(0)
    X = np.fft.rfft(x[:n])
    keep = n // 8 + 1
    return np.fft.irfft(X[:keep], n=n // 4) / 4
