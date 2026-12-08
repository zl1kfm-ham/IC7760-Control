# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""CAT server speaking the rigctld (Hamlib NET rigctl) text protocol, so WSJT-X, JS8Call,
fldigi, loggers etc. can control the radio *through this app* - the radio only allows
one network client, and this way the app and the digital-mode program share it.

Port base (default 4532) controls MAIN, base+1 controls SUB. In each program choose
rig "Hamlib NET rigctl", server 127.0.0.1:4532 (or :4533), PTT method "CAT".

Implemented: f F m M t T v V s S i I x X l L q, \\chk_vfo \\dump_state \\get_powerstat
\\dump_caps-free basics, and the long command names (\\get_freq etc.)."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket

log = logging.getLogger("icomctl.cat")

# Hamlib mode bits
HL_MODES = {"AM": 1 << 0, "CW": 1 << 1, "USB": 1 << 2, "LSB": 1 << 3, "RTTY": 1 << 4, "FM": 1 << 5,
            "CWR": 1 << 7, "RTTYR": 1 << 8, "PKTLSB": 1 << 10, "PKTUSB": 1 << 11, "PKTFM": 1 << 12}
ALL_MODES = sum(HL_MODES.values())
# our mode names <-> Hamlib names (DATA on SSB/FM = PKT*)
TO_HAMLIB = {"LSB": "LSB", "USB": "USB", "AM": "AM", "CW": "CW", "CW-R": "CWR", "RTTY": "RTTY",
             "RTTY-R": "RTTYR", "FM": "FM"}
FROM_HAMLIB = {"LSB": ("LSB", False), "USB": ("USB", False), "AM": ("AM", False), "CW": ("CW", False),
               "CWR": ("CW-R", False), "RTTY": ("RTTY", False), "RTTYR": ("RTTY-R", False),
               "FM": ("FM", False), "PKTUSB": ("USB", True), "PKTLSB": ("LSB", True),
               "PKTFM": ("FM", True)}
LONG = {"get_freq": "f", "set_freq": "F", "get_mode": "m", "set_mode": "M", "get_ptt": "t",
        "set_ptt": "T", "get_vfo": "v", "set_vfo": "V", "get_split_vfo": "s", "set_split_vfo": "S",
        "get_split_freq": "i", "set_split_freq": "I", "get_split_mode": "x", "set_split_mode": "X",
        "get_level": "l", "set_level": "L", "quit": "q"}
OK, EINVAL, ENIMPL = "RPRT 0\n", "RPRT -1\n", "RPRT -11\n"


def dump_state() -> str:
    """Capabilities block the Hamlib NET rigctl client reads on connect (protocol 1)."""
    from . import models
    m = models.current()
    rx = [f"{lo:.6f} {hi:.6f} 0x{ALL_MODES:x} -1 -1 0x3 0x0" for lo, hi in m.coverage]
    if m.key == "IC-7760":   # transmits 1.8-54 MHz, receives 30 kHz-60 MHz
        tx = [f"1800000.000000 54000000.000000 0x{ALL_MODES:x} 2000 200000 0x3 0x0"]
    else:                    # VHF/UHF: transmit range = receive range, power per band (mW)
        tx = [f"{lo:.6f} {hi:.6f} 0x{ALL_MODES:x} 1000 {int(m.max_watts(lo) * 1000)} 0x3 0x0"
              for lo, hi in m.coverage]
    lines = ["1", "2", "0",                                            # proto, model (NET rigctl), ITU
             *rx, "0 0 0 0 0 0 0",                                     # rx ranges
             *tx, "0 0 0 0 0 0 0",                                     # tx ranges (mW)
             f"0x{ALL_MODES:x} 1", f"0x{ALL_MODES:x} 10", f"0x{ALL_MODES:x} 100", "0 0",   # steps
             f"0x{HL_MODES['USB'] | HL_MODES['LSB'] | HL_MODES['PKTUSB'] | HL_MODES['PKTLSB']:x} 2400",
             f"0x{HL_MODES['CW'] | HL_MODES['CWR']:x} 500", f"0x{HL_MODES['AM']:x} 6000",
             f"0x{HL_MODES['FM'] | HL_MODES['PKTFM']:x} 15000", "0 0",                      # filters
             "9999", "9999", "0", "0",                                  # max rit/xit/ifshift, announces
             "", "",                                                    # preamps, attenuators
             "0x0", "0x0", "0x40000010", "0x40000010", "0x0", "0x0",   # funcs, levels (RFPOWER|STRENGTH)
             "vfo_ops=0x0", "ptt_type=0x1", "targetable_vfo=0x0", "has_set_vfo=1", "has_get_vfo=1",
             "has_set_freq=1", "has_get_freq=1", "has_set_conf=0", "has_get_conf=0",
             "has_power2mW=0", "has_mW2power=0", "timeout=1000", "rig_model=2", "done"]
    return "\n".join(lines) + "\n"


class CatServer(QObject):
    clientsChanged = Signal(int)
    pttRequested = Signal(bool)          # main window decides (TX enable interlock, audio source)

    def __init__(self, radio, parent=None) -> None:
        super().__init__(parent)
        self.radio = radio
        self.servers: list[QTcpServer] = []
        self.clients: dict[QTcpSocket, int] = {}       # socket -> receiver
        self._buf: dict[QTcpSocket, bytes] = {}
        self.port = 0

    # ------------------------------------------------------------ server
    def start(self, base_port: int = 4532) -> str | None:
        self.stop()
        self.port = base_port
        for rx in (0, 1):
            srv = QTcpServer(self)
            if not srv.listen(QHostAddress.LocalHost, base_port + rx):
                err = srv.errorString()
                self.stop()
                log.error("CAT server could not listen on %d: %s", base_port + rx, err)
                return f"CAT port {base_port + rx} is in use ({err}). Choose another base port."
            srv.newConnection.connect(lambda s=srv, r=rx: self._accept(s, r))
            self.servers.append(srv)
        log.info("CAT server listening on 127.0.0.1:%d (MAIN) and :%d (SUB)", base_port, base_port + 1)
        return None

    def stop(self) -> None:
        for sock in list(self.clients):
            sock.disconnectFromHost()
        for srv in self.servers:
            srv.close()
        self.servers.clear()

    @property
    def running(self) -> bool:
        return bool(self.servers)

    def _accept(self, srv: QTcpServer, rx: int) -> None:
        while srv.hasPendingConnections():
            sock = srv.nextPendingConnection()
            self.clients[sock] = rx
            self._buf[sock] = b""
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(lambda s=sock: self._gone(s))
            log.info("CAT client connected for %s", "SUB" if rx else "MAIN")
            self.clientsChanged.emit(len(self.clients))

    def _gone(self, sock: QTcpSocket) -> None:
        self.clients.pop(sock, None)
        self._buf.pop(sock, None)
        sock.deleteLater()
        self.clientsChanged.emit(len(self.clients))

    def _read(self, sock: QTcpSocket) -> None:
        self._buf[sock] += bytes(sock.readAll())
        while b"\n" in self._buf[sock]:
            line, self._buf[sock] = self._buf[sock].split(b"\n", 1)
            text = line.decode(errors="replace").strip()
            if not text:
                continue
            reply = self.handle(text, self.clients.get(sock, 0))
            if reply is None:            # quit
                sock.disconnectFromHost()
                return
            sock.write(reply.encode())

    # ------------------------------------------------------------ protocol
    def handle(self, line: str, rx: int) -> str | None:
        """One rigctld command -> reply text (None = close the connection)."""
        r = self.radio
        parts = line.split()
        cmd, args = parts[0], parts[1:]
        if cmd.startswith("+") or cmd.startswith(";") or cmd.startswith("|"):
            cmd = cmd[1:]                # extended-response prefixes: answer in the plain form
        if cmd.startswith("\\"):
            name = cmd[1:]
            if name == "chk_vfo":
                return "0\n"
            if name == "dump_state":
                return dump_state()
            if name == "get_powerstat":
                return "1\n"
            if name == "get_lock_mode":
                return "0\n"
            cmd = LONG.get(name, cmd)
        try:
            if cmd == "q" or cmd == "Q":
                return None
            if cmd == "f":
                return f"{r.freq[rx]}\n"
            if cmd == "F":
                r.set_freq(rx, int(float(args[0])))
                return OK
            if cmd == "m":
                return f"{self._mode(rx)}\n{r.width[rx] or 2400}\n"
            if cmd == "M":
                return self._set_mode(rx, args)
            if cmd == "t":
                return f"{1 if r.tx else 0}\n"
            if cmd == "T":
                self.pttRequested.emit(args[0] not in ("0",))
                return OK
            if cmd == "v":
                return "VFOA\n"
            if cmd == "V":
                return OK
            if cmd == "s":
                return f"{1 if r.split else 0}\nVFOB\n"
            if cmd == "S":
                r.set_split(args[0] == "1")
                r.split = args[0] == "1"
                return OK
            if cmd == "i":                                   # split TX freq = other receiver
                return f"{r.freq[1 - rx]}\n"
            if cmd == "I":
                r.set_freq(1 - rx, int(float(args[0])))
                return OK
            if cmd == "x":
                return f"{self._mode(1 - rx)}\n{r.width[1 - rx] or 2400}\n"
            if cmd == "X":
                return self._set_mode(1 - rx, args)
            if cmd == "l":
                return self._get_level(rx, args[0] if args else "")
            if cmd == "L":
                if args and args[0] == "RFPOWER":
                    r.set_level("PWR", round(float(args[1]) * 255))
                    return OK
                return ENIMPL
        except (IndexError, ValueError):
            return EINVAL
        return ENIMPL

    def _mode(self, rx: int) -> str:
        m = TO_HAMLIB.get(self.radio.mode[rx], "USB")
        if self.radio.data[rx] and m in ("USB", "LSB", "FM"):
            m = "PKT" + m
        return m

    def _set_mode(self, rx: int, args: list[str]) -> str:
        if not args or args[0] not in FROM_HAMLIB:
            return EINVAL
        mode, data = FROM_HAMLIB[args[0]]
        self.radio.set_mode(rx, mode, data=data)
        if len(args) > 1 and args[1].lstrip("-").isdigit() and int(args[1]) > 0:
            self.radio.set_width_hz(rx, int(args[1]))
        return OK

    def _get_level(self, rx: int, name: str) -> str:
        if name == "RFPOWER":
            return f"{self.radio.level_values.get('PWR', 0) / 255:.3f}\n"
        if name == "STRENGTH":                      # dB relative to S9
            raw = self.radio.meter_values.get("S" if rx == 0 else "S-SUB", 0)
            db = (raw - 120) / 13.33 * 6 if raw <= 120 else (raw - 120) / 121 * 60
            return f"{int(round(db))}\n"
        return ENIMPL
