# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""The IC-7760's own memory channels over CI-V (1A 00), so they can be read and programmed
from the PC.

Layout of a channel after "1A 00", from the IC-7760 CI-V reference ("Memory content"):

    channel     2   BCD, big-endian: 00 01-00 99, 01 00 = P1, 01 01 = P2 (scan edges)
    select      1   memory-scan SEL setting (0 for P1/P2). FF = empty / clear the channel
    freq        5   BCD, little-endian, Hz
    mode        1   CI-V mode code (00 LSB ... 08 RTTY-R)
    filter      1   01-03 = FIL1-FIL3
    data|tone   1   DATA mode (0 off, 1-3 = DATA1-3) and tone type (0 off, 1 TONE, 2 TSQL),
                    one in each half of the byte. Taken as high half = DATA, low half = tone
                    (the order the reference lists them). NOT YET CHECKED ON A RADIO.
    tone        3   repeater tone, BCD big-endian, tenths of Hz (00 08 85 = 88.5 Hz)
    tsql        3   tone squelch frequency, the same
    name        10  ASCII, space padded

27 bytes in all. If a radio sends a longer record, the bytes between the tone squelch and the
name (the last 10 bytes) are kept as read and written back unchanged, so nothing is lost.
"""
from __future__ import annotations

from dataclasses import dataclass, fields, replace

from . import civ

RECORD_LEN = 27
NAME_LEN = 10
CHANNELS = range(1, 100)
SPECIAL = {100: "P1", 101: "P2"}          # programmed-scan edges
ALL_CHANNELS = list(CHANNELS) + list(SPECIAL)
LOW_HZ, HIGH_HZ = 30_000, 60_000_000
FILTERS = [1, 2, 3]
TONE_MODES = ["", "Tone", "TSQL"]
DATA_MODES = ["", "D1", "D2", "D3"]
# modes a channel can hold (the 1A 00 table also lists 12 PSK / 13 PSK-R; kept if read)
MEM_MODES = dict(civ.MODES)
MEM_MODES.update({0x12: "PSK", 0x13: "PSK-R"})
MEM_MODE_CODES = {v: k for k, v in MEM_MODES.items()}
DATA_OK = ("LSB", "USB", "AM", "FM")      # modes with a DATA setting
# CTCSS tones the radio offers, Hz
TONES = [67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5,
         107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8,
         162.2, 165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5,
         203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1]


def channel_label(ch: int) -> str:
    """'12', or 'P1' / 'P2' for the scan edges."""
    return SPECIAL.get(ch, str(ch))


@dataclass
class RadioMemory:
    channel: int
    empty: bool = True
    freq: int = 0
    mode: str = "USB"
    filter: int = 1
    data: int = 0                   # 0 off, 1-3 DATA1-DATA3
    tone_mode: str = ""
    tone: float = 88.5              # Hz
    tsql: float = 88.5              # Hz
    name: str = ""
    # kept as read and written back unchanged
    select: int = 0
    extra: bytes = b""

    @property
    def label(self) -> str:
        return channel_label(self.channel)

    @property
    def mode_label(self) -> str:
        return f"{self.mode}-D{self.data}" if self.data else self.mode

    def same_as(self, other: "RadioMemory") -> bool:
        return all(getattr(self, f.name) == getattr(other, f.name) for f in fields(self))

    def copy(self) -> "RadioMemory":
        return replace(self)


def location(channel: int) -> bytes:
    return civ.int_to_bcd_be(channel, 2)


def read_payload(channel: int) -> bytes:
    """The data for a 1A 00 read of one channel."""
    return b"\x00" + location(channel)


def _text(raw: bytes) -> str:
    return raw.decode("ascii", "replace").rstrip(" \x00")


def _pad(s: str, n: int) -> bytes:
    s = "".join(c if 32 <= ord(c) < 127 else "?" for c in s)[:n]
    return s.ljust(n).encode("ascii")


def _tone_bytes(hz: float) -> bytes:
    return civ.int_to_bcd_be(int(round(hz * 10)), 3)


def decode(body: bytes) -> RadioMemory | None:
    """body = the reply data after 1A 00. None if it isn't a channel record."""
    if len(body) < 2:
        return None
    try:
        channel = civ.bcd_be_to_int(body[0:2])
    except ValueError:
        return None
    m = RadioMemory(channel)
    if len(body) < RECORD_LEN or body[2] == 0xFF:
        return m                                       # empty channel
    m.empty = False
    m.select = body[2]
    m.freq = civ.bcd_to_freq(body[3:8])
    m.mode = MEM_MODES.get(body[8], f"?{body[8]:02X}")
    m.filter = body[9] if body[9] in FILTERS else 1
    d, t = body[10] >> 4, body[10] & 0x0F
    m.data = d if d < len(DATA_MODES) else 0
    m.tone_mode = TONE_MODES[t] if t < len(TONE_MODES) else ""
    m.tone = civ.bcd_be_to_int(body[11:14]) / 10
    m.tsql = civ.bcd_be_to_int(body[14:17]) / 10
    m.extra = bytes(body[17:-NAME_LEN])
    m.name = _text(body[-NAME_LEN:])
    return m


def encode(m: RadioMemory) -> bytes:
    """The data for a 1A 00 write (without the leading 00 sub-command)."""
    if m.empty:
        return location(m.channel) + b"\xff"
    if m.mode not in MEM_MODE_CODES:
        raise ValueError(f"unknown mode {m.mode}")
    out = bytearray(location(m.channel))
    out.append(0 if m.channel in SPECIAL else m.select & 0xFF)
    out += civ.freq_to_bcd(m.freq, 5)
    out.append(MEM_MODE_CODES[m.mode])
    out.append(m.filter if m.filter in FILTERS else 1)
    data = m.data if m.mode in DATA_OK and 0 <= m.data < len(DATA_MODES) else 0
    tone = TONE_MODES.index(m.tone_mode) if m.mode == "FM" and m.tone_mode in TONE_MODES else 0
    out.append(data << 4 | tone)
    out += _tone_bytes(m.tone) + _tone_bytes(m.tsql)
    out += m.extra
    out += _pad(m.name, NAME_LEN)
    assert len(out) == RECORD_LEN + len(m.extra)
    return bytes(out)


def validate(m: RadioMemory) -> str | None:
    """A reason the radio would refuse this channel, or None."""
    if m.empty:
        return None
    if not LOW_HZ <= m.freq <= HIGH_HZ:
        return f"frequency must be {LOW_HZ / 1e6:g}-{HIGH_HZ / 1e6:g} MHz"
    if m.mode not in MEM_MODE_CODES:
        return f"unknown mode {m.mode}"
    if m.tone not in TONES or m.tsql not in TONES:
        return "tone must be a standard CTCSS tone"
    if len(m.name) > NAME_LEN:
        return f"name longer than {NAME_LEN} characters"
    return None


# --- to and from the program's own memory list (memories.Memory) ---------------------
def from_app(app_mem, channel: int) -> RadioMemory:
    """A program memory (name, frequency, mode, DATA, filter) as a radio channel."""
    mode = app_mem.mode if app_mem.mode in MEM_MODE_CODES else "USB"
    return RadioMemory(channel, empty=False, freq=int(app_mem.freq_hz), mode=mode,
                       filter=app_mem.filter if app_mem.filter in FILTERS else 1,
                       data=1 if app_mem.data and mode in DATA_OK else 0,
                       name=app_mem.name[:NAME_LEN])


def to_app_fields(m: RadioMemory) -> dict:
    """Fields for memories.Memory(**...) from a radio channel."""
    return dict(name=m.name or f"Ch {m.label}", freq_hz=m.freq,
                mode=m.mode if m.mode in civ.MODE_CODES else "USB",
                data=bool(m.data), filter=m.filter, note=f"IC-7760 channel {m.label}")


CSV_FIELDS = ["channel", "empty", "freq", "mode", "filter", "data", "tone_mode", "tone", "tsql",
              "name", "select"]


def to_row(m: RadioMemory) -> dict:
    row = {k: getattr(m, k) for k in CSV_FIELDS}
    row["channel"] = m.label
    return row


def parse_channel(text: str) -> int:
    t = str(text).strip().upper()
    for ch, lab in SPECIAL.items():
        if t == lab:
            return ch
    return int(t)


def from_row(row: dict) -> RadioMemory:
    def b(v) -> bool:
        return str(v).strip().lower() in ("1", "true", "yes", "y")
    m = RadioMemory(parse_channel(row["channel"]))
    m.empty = b(row.get("empty", "False"))
    if m.empty:
        return m
    m.freq = int(float(row["freq"]))
    m.mode = row.get("mode") or "USB"
    m.filter = int(row.get("filter") or 1)
    d = str(row.get("data") or "0").strip()
    m.data = int(d) if d.isdigit() else (1 if b(d) else 0)
    m.tone_mode = row.get("tone_mode") or ""
    m.tone = float(row.get("tone") or 88.5)
    m.tsql = float(row.get("tsql") or 88.5)
    m.name = (row.get("name") or "")[:NAME_LEN]
    m.select = int(row.get("select") or 0)
    return m
