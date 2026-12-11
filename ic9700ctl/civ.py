# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Icom CI-V protocol: framing, BCD helpers and command constants.

Frame layout:  FE FE <to> <from> <cmd> [sub] [data...] FD
Frequencies are 5-byte BCD, least-significant byte first (10 Hz/1 Hz digits first).
Levels/meters are 2-byte BCD, most-significant first, value 0000-0255.

Command numbers below are from the Icom CI-V reference for the IC-7610/IC-7760
family. Anything marked VERIFY should be checked against the IC-7760 CI-V
reference manual before relying on it.
"""
from __future__ import annotations

from dataclasses import dataclass

PREAMBLE = 0xFE
EOM = 0xFD
OK = 0xFB
NG = 0xFA

DEFAULT_CONTROLLER_ADDR = 0xE0
DEFAULT_RADIO_ADDR = 0xB2  # IC-7760 (confirmed on a real radio); per-model addresses are in models.py

# IC-7760 model facts (from the AetherSDR model table, citing the IC-7760 CI-V
# Reference Guide A7788-8EX-2, May 2025): 689 scope points, amplitudes 0-200,
# USB sweeps split into 15 packets, LAN sweeps arrive as a single packet.
SCOPE_POINTS = 689
SCOPE_MAX_AMPLITUDE = 200

# --- Commands -------------------------------------------------------------
CMD_TRX_FREQ = 0x00        # transceive: frequency changed (unsolicited)
CMD_TRX_MODE = 0x01        # transceive: mode changed (unsolicited)
CMD_READ_FREQ = 0x03
CMD_READ_MODE = 0x04
CMD_SET_FREQ = 0x05
CMD_SET_MODE = 0x06
CMD_VFO = 0x07             # 07 D0 = select MAIN, 07 D1 = select SUB, 07 B0 = exchange
CMD_MEM = 0x08             # 08 = memory mode, 08 <ch 2B BCD> = select memory channel (07 = VFO mode)
CMD_SCAN = 0x0E            # 0E 00 stop, 01 programmed/memory, 03 dF, 12 fine, 23 select memory
CMD_SPLIT = 0x0F
CMD_ATT = 0x11             # one BCD byte of dB (00 = off)
CMD_RIT = 0x21             # 21 00 offset, 21 01 RIT on/off, 21 02 dTX on/off
CMD_EXT = 0x1A             # 1A 03 = IF filter width index, 1A 05 = menu items
CMD_RX = 0x29              # 29 <00 MAIN | 01 SUB> <cmd> [sub] [data]: address one receiver
CMD_LEVEL = 0x14
CMD_METER = 0x15
CMD_FUNC = 0x16
CMD_SEND_CW = 0x17         # 17 <ascii...> = send CW with the internal keyer; 17 FF = stop
CMD_TX = 0x1C              # 1C 00 xx = PTT
CMD_READ_ID = 0x19         # 19 00 -> reply carries the radio's model ID / CI-V address
CMD_SEL_FREQ = 0x25       # 25 00 = MAIN/selected, 25 01 = SUB/unselected (VERIFY)
CMD_SEL_MODE = 0x26        # 26 00 / 26 01 mode, data mode, filter
CMD_SCOPE = 0x27

# 0x14 level sub-commands
LVL_AF = 0x01
LVL_RF = 0x02
LVL_SQL = 0x03
LVL_NR = 0x06
LVL_PBT_IN = 0x07          # 0128 = centre
LVL_PBT_OUT = 0x08
LVL_RFPOWER = 0x0A
LVL_MICGAIN = 0x0B
LVL_NOTCH_POS = 0x0D
LVL_NB = 0x12

# 0x16 function sub-commands (on/off unless noted)
FN_PREAMP = 0x02           # 00 off, 01 P.AMP1, 02 P.AMP2
FN_AGC = 0x12              # 01 fast, 02 mid, 03 slow
FN_NB = 0x22
FN_NR = 0x40
FN_ANF = 0x41
FN_MNF = 0x48

EXT_FILTER_WIDTH = 0x03

# 0x15 meter sub-commands
MTR_SQL_STATUS = 0x01
MTR_S = 0x02
MTR_PO = 0x11
MTR_SWR = 0x12
MTR_ALC = 0x13
MTR_COMP = 0x14
MTR_VD = 0x15
MTR_ID = 0x16

# 0x27 scope sub-commands
SCOPE_WAVE = 0x00
SCOPE_ONOFF = 0x10
SCOPE_OUTPUT = 0x11
SCOPE_MAINSUB = 0x12
SCOPE_SINGLE_DUAL = 0x13
SCOPE_MODE = 0x14          # center / fixed / scroll-C / scroll-F
SCOPE_SPAN = 0x15
SCOPE_EDGE = 0x16
SCOPE_HOLD = 0x17
SCOPE_REF = 0x19
SCOPE_SPEED = 0x1A
SCOPE_MODES = {0: "Center", 1: "Fixed", 2: "Scroll-C"}   # scroll-F not offered on the IC-7760
SCOPE_SPEEDS = {0: "Fast", 1: "Mid", 2: "Slow"}

MODES = {
    0x00: "LSB", 0x01: "USB", 0x02: "AM", 0x03: "CW", 0x04: "RTTY",
    0x05: "FM", 0x07: "CW-R", 0x08: "RTTY-R",
    0x17: "DV", 0x22: "DD",          # D-STAR voice / data (IC-9700)
}
MODE_CODES = {v: k for k, v in MODES.items()}


# --- IF filter width (1A 03) --------------------------------------------------
def filter_width_hz(mode: str, index: int) -> int | None:
    """Decode the 1A 03 width index. SSB/CW/RTTY: 0-9 = 50-500 Hz in 50 Hz steps,
    10-40 = 600-3600 Hz in 100 Hz steps. AM: 0-49 = 200-10000 Hz in 200 Hz steps.
    FM widths are fixed per FIL and aren't reported."""
    if mode == "AM":
        return 200 + 200 * index if 0 <= index <= 49 else None
    if mode == "FM":
        return None
    if 0 <= index <= 9:
        return 50 + 50 * index
    if 10 <= index <= 40:
        return 600 + 100 * (index - 10)
    return None


def filter_width_index(mode: str, hz: int) -> int:
    if mode == "AM":
        return max(0, min(49, round((hz - 200) / 200)))
    if hz <= 500:
        return max(0, min(9, round((hz - 50) / 50)))
    return max(10, min(40, 10 + round((hz - 600) / 100)))


def scope_ref_bytes(db: float) -> bytes:
    """Reference level -20.0..+20.0 dB in 0.5 dB steps: 2 BCD bytes of |dB|*100, then sign (00 +, 01 -).
    VERIFY against the IC-7760 CI-V guide."""
    db = max(-20.0, min(20.0, round(db * 2) / 2))
    return int_to_bcd_be(int(round(abs(db) * 100)), 2) + bytes([0x01 if db < 0 else 0x00])


def scope_ref_db(data: bytes) -> float:
    v = bcd_be_to_int(data[:2]) / 100
    return -v if len(data) > 2 and data[2] == 0x01 else v

# Center-mode span options (± half-width in Hz) as used by IC-7610/7760 class rigs.
SCOPE_SPANS_HZ = [2_500, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000]


@dataclass
class Frame:
    dst: int
    src: int
    cmd: int
    body: bytes  # everything after cmd, before FD (sub-command + data)

    @property
    def sub(self) -> int | None:
        return self.body[0] if self.body else None

    def __repr__(self) -> str:
        return f"Frame(to={self.dst:02X} from={self.src:02X} cmd={self.cmd:02X} body={self.body.hex(' ')})"


def encode(radio: int, cmd: int, *payload: int | bytes, ctrl: int = DEFAULT_CONTROLLER_ADDR) -> bytes:
    out = bytearray([PREAMBLE, PREAMBLE, radio & 0xFF, ctrl & 0xFF, cmd & 0xFF])
    for p in payload:
        if isinstance(p, (bytes, bytearray)):
            out += p
        else:
            out.append(p & 0xFF)
    out.append(EOM)
    return bytes(out)


class FrameParser:
    """Incremental parser; feed raw bytes, get complete frames back."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self._buf += data
        frames: list[Frame] = []
        while True:
            start = self._buf.find(b"\xFE\xFE")
            if start < 0:
                # keep a trailing FE in case the next chunk starts with FE
                self._buf = self._buf[-1:] if self._buf.endswith(b"\xFE") else bytearray()
                break
            if start:
                del self._buf[:start]
            # skip repeated preamble bytes (FE FE FE ...)
            i = 2
            while i < len(self._buf) and self._buf[i] == PREAMBLE:
                i += 1
            end = self._buf.find(bytes([EOM]), i)
            nxt = self._buf.find(b"\xFE\xFE", i)
            if nxt >= 0 and (end < 0 or nxt < end):
                # a new frame started before this one ended: the partial frame
                # lost bytes in transit, so drop it rather than merge the two
                del self._buf[:nxt]
                continue
            if end < 0:
                if i > 2:
                    del self._buf[: i - 2]
                break
            raw = bytes(self._buf[i:end])
            del self._buf[: end + 1]
            if len(raw) >= 3:
                frames.append(Frame(raw[0], raw[1], raw[2], raw[3:]))
        return frames


# --- BCD helpers -------------------------------------------------------------

def freq_to_bcd(hz: int, nbytes: int = 5) -> bytes:
    """Hz -> little-endian packed BCD (two digits per byte)."""
    out = bytearray()
    for _ in range(nbytes):
        lo = hz % 10
        hz //= 10
        hi = hz % 10
        hz //= 10
        out.append((hi << 4) | lo)
    return bytes(out)


def bcd_to_freq(data: bytes) -> int:
    hz = 0
    mult = 1
    for b in data:
        hz += ((b & 0x0F) + ((b >> 4) & 0x0F) * 10) * mult
        mult *= 100
    return hz


def int_to_bcd_be(value: int, nbytes: int = 2) -> bytes:
    """Integer -> big-endian packed BCD, e.g. 128 -> 01 28."""
    digits = f"{value:0{nbytes * 2}d}"[-nbytes * 2:]
    return bytes(int(digits[i]) << 4 | int(digits[i + 1]) for i in range(0, len(digits), 2))


def bcd_be_to_int(data: bytes) -> int:
    v = 0
    for b in data:
        v = v * 100 + ((b >> 4) & 0x0F) * 10 + (b & 0x0F)
    return v
