# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Accurate time for FT8/FT4.

FT8 needs the PC clock within about a second of real time (FT2-style fast modes far
less). Changing the Windows clock needs administrator rights, so instead the app asks
an NTP server how far off the PC clock is and adds that correction to every time it
uses for the T/R slots. Windows itself is left alone.

A second, optional correction comes from the decodes: if nearly every station shows
the same DT offset, the receive path (radio + network + sound card) has a delay, and
the app can take that out too ("DT trim").
"""
from __future__ import annotations

import logging
import socket
import struct
import threading
import time

log = logging.getLogger("icomctl.time")

NTP_EPOCH = 2208988800       # seconds from 1900 to 1970


def sntp_offset(server: str = "pool.ntp.org", timeout: float = 2.0, tries: int = 3) -> tuple[float, float]:
    """Ask an NTP server. Returns (offset, round_trip) in seconds: true time = PC time + offset.
    The reply with the shortest round trip is used. Raises OSError on failure."""
    best = None
    addr = socket.getaddrinfo(server, 123, socket.AF_INET, socket.SOCK_DGRAM)[0][4]
    for _ in range(tries):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            pkt = b"\x23" + bytes(47)            # LI=0, version 4, mode 3 (client)
            t0 = time.time()
            s.sendto(pkt, addr)
            data, _ = s.recvfrom(512)
            t3 = time.time()
        if len(data) < 48:
            continue
        t1 = _ts(data, 32)
        t2 = _ts(data, 40)
        offset = ((t1 - t0) + (t2 - t3)) / 2
        delay = (t3 - t0) - (t2 - t1)
        if best is None or delay < best[1]:
            best = (offset, delay)
    if best is None:
        raise OSError("no usable reply")
    return best


def _ts(data: bytes, at: int) -> float:
    sec, frac = struct.unpack_from("!II", data, at)
    return sec - NTP_EPOCH + frac / 2 ** 32


class Clock:
    """PC time plus a correction. Shared by everything that needs slot timing."""

    def __init__(self) -> None:
        self.offset = 0.0           # from NTP
        self.dt_trim = 0.0          # from decodes (receive path delay), applied to RX timing
        self.source = "PC clock"
        self.last_sync = 0.0
        self.error = ""

    def now(self) -> float:
        return time.time() + self.offset

    def sync(self, server: str, done=None) -> None:
        """Query NTP in the background; done(ok: bool) is called from that thread."""
        def run():
            try:
                off, rtt = sntp_offset(server)
                self.offset = off
                self.source = f"NTP {server}"
                self.last_sync = time.time()
                self.error = ""
                log.info("clock: NTP %s offset %+.3f s (round trip %.0f ms)", server, off, rtt * 1000)
                ok = True
            except OSError as e:
                self.error = f"NTP {server}: {e}"
                log.warning("clock: %s", self.error)
                ok = False
            if done:
                done(ok)
        threading.Thread(target=run, name="ntp", daemon=True).start()


CLOCK = Clock()
