# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""FT8/FT4 77-bit messages: pack text into bits and unpack bits back into text.

Implements the WSJT-X message formats (QEX 2020, "The FT4 and FT8 Communication Protocols"):
  i3=1  standard:      CALL1 CALL2 [GRID | +rpt | R+rpt | RRR | RR73 | 73]   ("/R" allowed)
  i3=2  EU VHF /P:     same with "/P"
  i3=4  non-standard callsign (compound calls such as PJ4/K1ABC), with a hashed partner call
  i3=0 n3=0  free text, up to 13 characters
  i3=0 n3=1  DXpedition "K1ABC RR73; W9XYZ <KH1/KH7Z> -08" (receive only)
Other types are shown as "<i3.n3 message>" on receive.
"""
from __future__ import annotations

import re

A1 = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
A2 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
A3 = "0123456789"
A4 = " ABCDEFGHIJKLMNOPQRSTUVWXYZ"
A38 = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ/"
A42 = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ+-./?"
NTOKENS = 2063592
MAX22 = 4194304
MAXGRID4 = 32400

_GRID4 = re.compile(r"^[A-R]{2}[0-9]{2}$")
_REPORT = re.compile(r"^(R)?([+-])([0-9]{1,2})$")


class PackError(ValueError):
    pass


# ---------------------------------------------------------------- callsign hashes
def ihashcall(call: str, m: int) -> int:
    c = call.strip().upper()[:11].ljust(11)
    n8 = 0
    for ch in c:
        j = A38.find(ch)
        n8 = 38 * n8 + (j if j >= 0 else 0)
    return ((47055833459 * n8) & 0xFFFFFFFFFFFFFFFF) >> (64 - m)


class CallHashes:
    """Remembers callsigns heard, so hashed ones ("<...>") can be shown in full."""

    def __init__(self) -> None:
        self.h10: dict[int, str] = {}
        self.h12: dict[int, str] = {}
        self.h22: dict[int, str] = {}

    def add(self, call: str) -> None:
        call = call.strip().upper()
        if not call or call.startswith("<") or call in ("CQ", "DE", "QRZ"):
            return
        self.h10[ihashcall(call, 10)] = call
        self.h12[ihashcall(call, 12)] = call
        self.h22[ihashcall(call, 22)] = call

    def lookup(self, table: dict[int, str], h: int) -> str:
        c = table.get(h)
        return f"<{c}>" if c else "<...>"


# ---------------------------------------------------------------- 28-bit callsigns
def _basecall_c6(call: str) -> str | None:
    if len(call) > 2 and call.startswith("3DA0") and len(call) <= 7:
        call = "3D0" + call[4:]
    elif len(call) > 2 and call.startswith("3X") and call[2].isalpha() and len(call) <= 7:
        call = "Q" + call[2:]
    if len(call) >= 3 and call[2].isdigit() and len(call) <= 6:
        c6 = call.ljust(6)
    elif len(call) >= 2 and call[1].isdigit() and len(call) <= 5:
        c6 = (" " + call).ljust(6)
    else:
        return None
    for ch, alpha in zip(c6, (A1, A2, A3, A4, A4, A4)):
        if ch not in alpha:
            return None
    return c6


def is_standard_call(call: str) -> bool:
    call = call.upper()
    for sfx in ("/R", "/P"):
        if call.endswith(sfx):
            call = call[:-2]
    return _basecall_c6(call) is not None


def pack28(token: str) -> int:
    t = token.upper()
    if t == "DE":
        return 0
    if t == "QRZ":
        return 1
    if t == "CQ":
        return 2
    if t.startswith("CQ_") or t.startswith("CQ "):
        rest = t[3:]
        if len(rest) == 3 and rest.isdigit():
            return 3 + int(rest)
        if 1 <= len(rest) <= 4 and rest.isalpha():
            m = 0
            for ch in rest:
                m = 27 * m + (ord(ch) - ord("A") + 1)
            return 3 + 1000 + m
        raise PackError(f"bad CQ modifier {rest!r}")
    if t.startswith("<") and t.endswith(">"):
        return NTOKENS + ihashcall(t[1:-1], 22)
    c6 = _basecall_c6(t)
    if c6 is None:
        raise PackError(f"not a standard callsign: {token!r}")
    i0, i1, i2 = A1.index(c6[0]), A2.index(c6[1]), A3.index(c6[2])
    i3, i4, i5 = A4.index(c6[3]), A4.index(c6[4]), A4.index(c6[5])
    n = ((((i0 * 36 + i1) * 10 + i2) * 27 + i3) * 27 + i4) * 27 + i5
    return NTOKENS + MAX22 + n


def unpack28(n: int, hashes: CallHashes | None) -> str:
    if n < NTOKENS:
        if n == 0:
            return "DE"
        if n == 1:
            return "QRZ"
        if n == 2:
            return "CQ"
        if n <= 1002:
            return f"CQ {n - 3:03d}"
        if n <= 532443:
            m = n - 1003
            s = ""
            for _ in range(4):
                s = A4[m % 27] + s
                m //= 27
            return "CQ " + s.strip()
        return "<?>"
    n -= NTOKENS
    if n < MAX22:
        return hashes.lookup(hashes.h22, n) if hashes else "<...>"
    n -= MAX22
    i5 = n % 27; n //= 27
    i4 = n % 27; n //= 27
    i3 = n % 27; n //= 27
    i2 = n % 10; n //= 10
    i1 = n % 36; n //= 36
    i0 = n
    if i0 >= len(A1):
        return "<?>"
    c = (A1[i0] + A2[i1] + A3[i2] + A4[i3] + A4[i4] + A4[i5]).strip()
    if c.startswith("3D0") and len(c) > 3:
        c = "3DA0" + c[3:]
    elif c.startswith("Q") and len(c) > 1 and c[1].isalpha():
        c = "3X" + c[1:]
    return c


# ---------------------------------------------------------------- grid / report field
def _pack_g15(extra: str) -> tuple[int, int]:
    """-> (R flag, 15-bit value)"""
    e = extra.upper()
    if e == "":
        return 0, MAXGRID4 + 1
    if e == "RRR":
        return 0, MAXGRID4 + 2
    if e == "RR73":
        return 0, MAXGRID4 + 3
    if e == "73":
        return 0, MAXGRID4 + 4
    r = 0
    if e.startswith("R ") and _GRID4.match(e[2:]):
        r, e = 1, e[2:]
    if _GRID4.match(e):
        v = ((ord(e[0]) - 65) * 18 + (ord(e[1]) - 65)) * 100 + int(e[2]) * 10 + int(e[3])
        return r, v
    m = _REPORT.match(e)
    if m:
        dd = int(m.group(3)) * (-1 if m.group(2) == "-" else 1)
        dd = max(-30, min(30, dd))
        return (1 if m.group(1) else 0), MAXGRID4 + 35 + dd
    raise PackError(f"not a grid or report: {extra!r}")


def _unpack_g15(r: int, g: int) -> str:
    if g <= MAXGRID4 - 1:
        d3 = g % 10; g //= 10
        d2 = g % 10; g //= 10
        c1 = g % 18; c0 = g // 18
        grid = chr(65 + c0) + chr(65 + c1) + str(d2) + str(d3)
        return ("R " + grid) if r else grid
    irpt = g - MAXGRID4
    if irpt == 1:
        return ""
    if irpt == 2:
        return "RRR"
    if irpt == 3:
        return "RR73"
    if irpt == 4:
        return "73"
    dd = irpt - 35
    s = f"{dd:+03d}"
    return ("R" + s) if r else s


# ---------------------------------------------------------------- whole messages
def _to_bits(v: int) -> list[int]:
    return [(v >> (76 - i)) & 1 for i in range(77)]


def _from_bits(bits) -> int:
    v = 0
    for b in bits[:77]:
        v = (v << 1) | int(b)
    return v


def pack_free_text(text: str) -> list[int]:
    t = text.upper()[:13].rjust(13)
    v = 0
    for ch in t:
        j = A42.find(ch)
        if j < 0:
            raise PackError(f"character {ch!r} can't be sent in free text")
        v = v * 42 + j
    return _to_bits(v << 6)          # f71 | n3=0 | i3=0


def _strip_suffix(call: str) -> tuple[str, int, str]:
    for sfx in ("/R", "/P"):
        if call.endswith(sfx):
            return call[:-2], 1, sfx
    return call, 0, ""


def pack(message: str) -> list[int]:
    """Text -> 77 bits. Raises PackError if the text doesn't fit any format."""
    words = message.upper().split()
    if not words:
        raise PackError("empty message")
    # "CQ DX K1ABC FN42", "CQ 123 K1ABC" -> join the CQ modifier
    if words[0] == "CQ" and len(words) >= 3 and (
            (len(words[1]) <= 4 and words[1].isalpha()) or (len(words[1]) == 3 and words[1].isdigit())):
        if not (len(words) == 3 and _GRID4.match(words[2])):        # "CQ K1ABC FN42" is not a modifier
            words = ["CQ " + words[1]] + words[2:]
    if 2 <= len(words) <= 3:
        c1, c2 = words[0], words[1]
        extra = words[2] if len(words) == 3 else ""
        if extra == "R" and len(words) == 3:
            extra = ""
        try:
            b1, r1, s1 = _strip_suffix(c1)
            b2, r2, s2 = _strip_suffix(c2)
            i3 = 2 if "/P" in (s1, s2) else 1
            n1 = pack28(b1)
            n2 = pack28(b2)
            rflag, g15 = _pack_g15(extra)
            v = n1
            v = (v << 1) | r1
            v = (v << 28) | n2
            v = (v << 1) | r2
            v = (v << 1) | rflag
            v = (v << 15) | g15
            v = (v << 3) | i3
            return _to_bits(v)
        except PackError:
            pass
        # non-standard callsign (i3=4): one full call (up to 11 chars) + one hashed
        if extra in ("", "RRR", "RR73", "73") and all(
                _looks_like_call(c) for c in (c1, c2) if c != "CQ" and not c.startswith("<")):
            r2v = {"": 0, "RRR": 1, "RR73": 2, "73": 3}[extra]
            if c1 in ("CQ",) and not is_standard_call(c2) and len(c2) <= 11:
                return _pack_i3_4(0, c2, 0, 0, 1)
            if not is_standard_call(c2) and len(c2) <= 11 and (is_standard_call(c1) or c1.startswith("<")):
                return _pack_i3_4(ihashcall(c1.strip("<>"), 12), c2, 0, r2v, 0)
            if not is_standard_call(c1) and len(c1) <= 11:
                return _pack_i3_4(ihashcall(c2.strip("<>"), 12), c1, 1, r2v, 0)
    if len(message.strip()) <= 13:
        return pack_free_text(message.strip())
    raise PackError("message doesn't fit an FT8/FT4 format (free text is 13 characters max)")


def _looks_like_call(c: str) -> bool:
    return (3 <= len(c) <= 11 and any(ch.isdigit() for ch in c) and any(ch.isalpha() for ch in c)
            and all(ch in A38[1:] for ch in c))


def _pack_i3_4(h12: int, call: str, h1: int, r2: int, cq: int) -> list[int]:
    c = call.strip("<>").upper().rjust(11)
    n58 = 0
    for ch in c:
        j = A38.find(ch)
        if j < 0:
            raise PackError(f"bad character in callsign {call!r}")
        n58 = n58 * 38 + j
    v = h12
    v = (v << 58) | n58
    v = (v << 1) | h1
    v = (v << 2) | r2
    v = (v << 1) | cq
    v = (v << 3) | 4
    return _to_bits(v)


def unpack(bits, hashes: CallHashes | None = None) -> str:
    v = _from_bits(bits)
    i3 = v & 7
    if i3 in (1, 2):
        g15 = (v >> 3) & 0x7FFF
        rflag = (v >> 18) & 1
        r2 = (v >> 19) & 1
        n2 = (v >> 20) & 0xFFFFFFF
        r1 = (v >> 48) & 1
        n1 = (v >> 49) & 0xFFFFFFF
        sfx = "/R" if i3 == 1 else "/P"
        c1 = unpack28(n1, hashes) + (sfx if r1 else "")
        c2 = unpack28(n2, hashes) + (sfx if r2 else "")
        if hashes is not None:
            for c in (c1, c2):
                if not c.startswith("<") and not c.startswith("CQ") and c not in ("DE", "QRZ"):
                    hashes.add(c[:-2] if c.endswith(("/R", "/P")) else c)
                    hashes.add(c)
        extra = _unpack_g15(rflag, g15)
        return " ".join(x for x in (c1, c2, extra) if x)
    if i3 == 4:
        cq = (v >> 3) & 1
        r2 = (v >> 4) & 3
        h1 = (v >> 6) & 1
        n58 = (v >> 7) & ((1 << 58) - 1)
        h12 = (v >> 65) & 0xFFF
        s = ""
        for _ in range(11):
            s = A38[n58 % 38] + s
            n58 //= 38
        call = s.strip()
        if hashes is not None:
            hashes.add(call)
        if cq:
            return f"CQ {call}"
        other = hashes.lookup(hashes.h12, h12) if hashes else "<...>"
        c1, c2 = (call, other) if h1 else (other, call)
        extra = ("", "RRR", "RR73", "73")[r2]
        return " ".join(x for x in (c1, c2, extra) if x)
    if i3 == 0:
        n3 = (v >> 3) & 7
        if n3 == 0:
            f71 = v >> 6
            s = ""
            for _ in range(13):
                s = A42[f71 % 42] + s
                f71 //= 42
            return s.strip()
        if n3 == 1:
            r5 = (v >> 6) & 31
            h10 = (v >> 11) & 0x3FF
            n2 = (v >> 21) & 0xFFFFFFF
            n1 = (v >> 49) & 0xFFFFFFF
            c1, c2 = unpack28(n1, hashes), unpack28(n2, hashes)
            other = hashes.lookup(hashes.h10, h10) if hashes else "<...>"
            return f"{c1} RR73; {c2} {other} {2 * r5 - 30:+03d}"
        return f"<{i3}.{n3} message>"
    return f"<{i3} message>"
