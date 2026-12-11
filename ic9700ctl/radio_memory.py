"""IC-9700 memory channels over CI-V (1A 00), so they can be programmed from the PC.

Layout of a channel (after "1A 00"), 67 bytes, as used by CHIRP's IC-9700 driver:

    bank        1   BCD band: 01 = 2 m, 02 = 70 cm, 03 = 23 cm
    channel     2   BCD, big-endian (0001-0099)
    select      1   memory-scan SEL setting (kept as read)
    freq        5   BCD, little-endian, Hz
    mode        1   CI-V mode code (00 LSB ... 05 FM, 17 DV, 22 DD)
    filter      1   01-03 = FIL1-FIL3
    data        1   00 / 01 DATA mode
    duplex|tone 1   high nibble duplex (0 simplex, 1 -, 2 +); low nibble tone mode
    dig_sql     1   high nibble D-STAR digital squelch (kept as read)
    tone        3   BCD, big-endian, tenths of Hz (00 08 85 = 88.5 Hz)
    tsql        3   same, the TSQL tone
    dtcs pol    1   00 NN, 01 NR, 10 RN, 11 RR
    dtcs        2   BCD, big-endian (00 23 = 023)
    dig_code    1   D-STAR digital code (kept as read)
    offset      3   BCD, little-endian, units of 100 Hz
    ur, r1, r2  8+8+8 D-STAR callsigns, space padded
    name        16  space padded

An empty channel reads back as  bank channel FF ; writing  bank channel FF  clears it.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields, replace

from . import civ

RECORD_LEN = 67
BANDS = {1: ("2 m", 144_000_000, 148_000_000),
         2: ("70 cm", 430_000_000, 450_000_000),
         3: ("23 cm", 1_240_000_000, 1_300_000_000)}
CHANNELS = range(1, 100)
# per band after channel 99 (CHIRP's IC-9700 driver): programmed-scan edge pairs and CALL
SPECIAL = {100: "1A", 101: "1B", 102: "2A", 103: "2B", 104: "3A", 105: "3B", 106: "C1", 107: "C2"}
ALL_CHANNELS = list(CHANNELS) + list(SPECIAL)


def channel_label(ch: int) -> str:
    """'12', or a scan edge / call channel name ('1A' ... '3B', 'C1', 'C2')."""
    return SPECIAL.get(ch, str(ch))
DUPLEX = ["", "-", "+"]
TONE_MODES = ["", "Tone", "TSQL", "DTCS", "DTCS(T)", "Tone(T)/DTCS(R)", "DTCS(T)/Tone(R)", "Tone(T)/TSQL(R)"]
POLARITY = {0x00: "NN", 0x01: "NR", 0x10: "RN", 0x11: "RR"}
POLARITY_CODES = {v: k for k, v in POLARITY.items()}
FILTERS = [1, 2, 3]
# CTCSS tones the radio offers, Hz
TONES = [67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5,
         107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8,
         162.2, 165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5,
         203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1]
DTCS_CODES = [23, 25, 26, 31, 32, 36, 43, 47, 51, 53, 54, 65, 71, 72, 73, 74, 114, 115, 116, 122,
              125, 131, 132, 134, 143, 145, 152, 155, 156, 162, 165, 172, 174, 205, 212, 223, 225,
              226, 243, 244, 245, 246, 251, 252, 255, 261, 263, 265, 266, 271, 274, 306, 311, 315,
              325, 331, 332, 343, 346, 351, 356, 364, 365, 371, 411, 412, 413, 423, 431, 432, 445,
              446, 452, 454, 455, 462, 464, 465, 466, 503, 506, 516, 523, 526, 532, 546, 565, 606,
              612, 624, 627, 631, 632, 654, 662, 664, 703, 712, 723, 731, 732, 734, 743, 754]


@dataclass
class RadioMemory:
    bank: int
    channel: int
    empty: bool = True
    freq: int = 0
    mode: str = "FM"
    filter: int = 1
    data: bool = False
    duplex: str = ""
    offset: int = 0                 # Hz
    tone_mode: str = ""
    tone: float = 88.5              # Hz, sent in Tone mode
    tsql: float = 88.5              # Hz, TSQL tone
    dtcs: int = 23
    polarity: str = "NN"
    name: str = ""
    ur: str = "CQCQCQ"
    r1: str = ""
    r2: str = ""
    # kept as read and written back unchanged
    select: int = 0
    dig_sql: int = 0
    dig_code: int = 0

    @property
    def band_name(self) -> str:
        return BANDS[self.bank][0]

    def same_as(self, other: "RadioMemory") -> bool:
        return all(getattr(self, f.name) == getattr(other, f.name) for f in fields(self))

    def copy(self) -> "RadioMemory":
        return replace(self)


def band_of(hz: int) -> int | None:
    for b, (_, lo, hi) in BANDS.items():
        if lo <= hz <= hi:
            return b
    return None


def location(bank: int, channel: int) -> bytes:
    return bytes([int(f"{bank:02d}", 16)]) + civ.int_to_bcd_be(channel, 2)


def read_payload(bank: int, channel: int) -> bytes:
    """The data for a 1A 00 read of one channel."""
    return b"\x00" + location(bank, channel)


def clear_payload(bank: int, channel: int) -> bytes:
    return b"\x00" + location(bank, channel) + b"\xff"


def _text(raw: bytes) -> str:
    return raw.decode("ascii", "replace").rstrip(" \x00")


def _pad(s: str, n: int) -> bytes:
    s = "".join(c if 32 <= ord(c) < 127 else "?" for c in s)[:n]
    return s.ljust(n).encode("ascii")


def _tone_bytes(hz: float) -> bytes:
    return civ.int_to_bcd_be(int(round(hz * 10)), 3)


def decode(body: bytes) -> RadioMemory | None:
    """body = the reply data after 1A 00. None if it isn't a channel record."""
    if len(body) < 3:
        return None
    bank = civ.bcd_be_to_int(body[0:1])
    channel = civ.bcd_be_to_int(body[1:3])
    m = RadioMemory(bank, channel)
    if len(body) < RECORD_LEN or body[3] == 0xFF:
        return m                                       # empty channel
    m.empty = False
    m.select = body[3]
    m.freq = civ.bcd_to_freq(body[4:9])
    m.mode = civ.MODES.get(body[9], f"?{body[9]:02X}")
    m.filter = body[10] if body[10] in FILTERS else 1
    m.data = body[11] == 0x01
    d, t = body[12] >> 4, body[12] & 0x0F
    m.duplex = DUPLEX[d] if d < len(DUPLEX) else ""
    m.tone_mode = TONE_MODES[t] if t < len(TONE_MODES) else ""
    m.dig_sql = body[13]
    m.tone = civ.bcd_be_to_int(body[14:17]) / 10
    m.tsql = civ.bcd_be_to_int(body[17:20]) / 10
    m.polarity = POLARITY.get(body[20], "NN")
    m.dtcs = civ.bcd_be_to_int(body[21:23])
    m.dig_code = body[23]
    m.offset = civ.bcd_to_freq(body[24:27]) * 100
    m.ur, m.r1, m.r2 = _text(body[27:35]), _text(body[35:43]), _text(body[43:51])
    m.name = _text(body[51:67])
    return m


def encode(m: RadioMemory) -> bytes:
    """The data for a 1A 00 write (without the leading 00 sub-command)."""
    if m.empty:
        return location(m.bank, m.channel) + b"\xff"
    if m.mode not in civ.MODE_CODES:
        raise ValueError(f"unknown mode {m.mode}")
    out = bytearray(location(m.bank, m.channel))
    out.append(m.select & 0xFF)
    out += civ.freq_to_bcd(m.freq, 5)
    out.append(civ.MODE_CODES[m.mode])
    out.append(m.filter if m.filter in FILTERS else 1)
    out.append(0x01 if m.data and m.mode in ("LSB", "USB", "AM", "FM") else 0x00)
    out.append(DUPLEX.index(m.duplex) << 4 | TONE_MODES.index(m.tone_mode))
    out.append(m.dig_sql & 0xFF)
    out += _tone_bytes(m.tone) + _tone_bytes(m.tsql)
    out.append(POLARITY_CODES.get(m.polarity, 0))
    out += civ.int_to_bcd_be(m.dtcs, 2)
    out.append(m.dig_code & 0xFF)
    out += civ.freq_to_bcd(m.offset // 100, 3)
    out += _pad(m.ur, 8) + _pad(m.r1, 8) + _pad(m.r2, 8) + _pad(m.name, 16)
    assert len(out) == RECORD_LEN
    return bytes(out)


def validate(m: RadioMemory) -> str | None:
    """A reason the radio would refuse this channel, or None."""
    if m.empty:
        return None
    if band_of(m.freq) != m.bank:
        lo, hi = BANDS[m.bank][1:]
        return f"frequency must be {lo / 1e6:g}-{hi / 1e6:g} MHz for {m.band_name}"
    if m.mode == "DD" and m.bank != 3:
        return "DD mode is only on 23 cm"
    if m.mode not in civ.MODE_CODES:
        return f"unknown mode {m.mode}"
    if not 0 <= m.offset <= 99_999_900:
        return "offset out of range"
    if m.tone not in TONES or m.tsql not in TONES:
        return "tone must be a standard CTCSS tone"
    if m.dtcs not in DTCS_CODES:
        return "DTCS code not valid"
    if len(m.name) > 16:
        return "name longer than 16 characters"
    return None


CSV_FIELDS = ["bank", "channel", "empty", "freq", "mode", "filter", "data", "duplex", "offset",
              "tone_mode", "tone", "tsql", "dtcs", "polarity", "name", "ur", "r1", "r2",
              "select", "dig_sql", "dig_code"]


def to_row(m: RadioMemory) -> dict:
    return {k: getattr(m, k) for k in CSV_FIELDS}


def from_row(row: dict) -> RadioMemory:
    def b(v) -> bool:
        return str(v).strip().lower() in ("1", "true", "yes", "y")
    m = RadioMemory(int(row["bank"]), int(row["channel"]))
    m.empty = b(row.get("empty", "False"))
    if m.empty:
        return m
    m.freq = int(float(row["freq"]))
    m.mode = row.get("mode") or "FM"
    m.filter = int(row.get("filter") or 1)
    m.data = b(row.get("data", ""))
    m.duplex = row.get("duplex") or ""
    m.offset = int(float(row.get("offset") or 0))
    m.tone_mode = row.get("tone_mode") or ""
    m.tone = float(row.get("tone") or 88.5)
    m.tsql = float(row.get("tsql") or 88.5)
    m.dtcs = int(row.get("dtcs") or 23)
    m.polarity = row.get("polarity") or "NN"
    m.name = row.get("name") or ""
    m.ur = row.get("ur") or ""
    m.r1 = row.get("r1") or ""
    m.r2 = row.get("r2") or ""
    m.select = int(row.get("select") or 0)
    m.dig_sql = int(row.get("dig_sql") or 0)
    m.dig_code = int(row.get("dig_code") or 0)
    return m
