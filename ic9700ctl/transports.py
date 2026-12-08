# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Byte transports that carry CI-V frames to and from the radio.

Every transport delivers received bytes through the ``on_data`` callback from a
background thread; the RadioController marshals them onto the Qt thread.
"""
from __future__ import annotations

import socket
import threading
from typing import Callable

DataCallback = Callable[[bytes], None]
ErrorCallback = Callable[[str], None]


class Transport:
    name = "base"

    def __init__(self) -> None:
        self.on_data: DataCallback = lambda _b: None
        self.on_error: ErrorCallback = lambda _m: None
        # receive audio: float32 mono samples in -1..1 and the sample rate
        self.on_audio = lambda _samples, _rate: None
        self._running = False
        self._thread: threading.Thread | None = None

    def open(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self._running = False

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def _start_reader(self, fn) -> None:
        self._running = True
        self._thread = threading.Thread(target=fn, name=f"{self.name}-reader", daemon=True)
        self._thread.start()


class SerialTransport(Transport):
    """USB connection. The IC-7760 exposes two virtual COM ports over USB;
    use the one assigned to CI-V (the first/"A" port by default)."""

    name = "serial"

    def __init__(self, port: str, baud: int = 115200) -> None:
        super().__init__()
        self.port = port
        self.baud = baud
        self._ser = None

    def open(self) -> None:
        import serial  # pyserial

        self._ser = serial.Serial(self.port, self.baud, timeout=0.05)
        # Icom USB ports can key the transmitter on RTS/DTR depending on menu settings.
        self._ser.rts = False
        self._ser.dtr = False
        self._start_reader(self._read_loop)

    def _read_loop(self) -> None:
        while self._running:
            try:
                data = self._ser.read(4096)
            except Exception as e:  # port unplugged etc.
                self._running = False
                self.on_error(f"Serial error: {e}")
                return
            if data:
                self.on_data(data)

    def write(self, data: bytes) -> None:
        if self._ser and self._ser.is_open:
            self._ser.write(data)

    def close(self) -> None:
        super().close()
        if self._ser:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None


class TcpTransport(Transport):
    """Raw CI-V bytes over TCP, e.g. a remote PC running ser2net / a serial-to-IP
    bridge attached to the radio's USB port. Works across LAN or internet (use a
    VPN for internet access; raw CI-V has no authentication)."""

    name = "tcp"

    def __init__(self, host: str, port: int) -> None:
        super().__init__()
        self.host = host
        self.port = port
        self._sock: socket.socket | None = None

    def open(self) -> None:
        self._sock = socket.create_connection((self.host, self.port), timeout=5)
        self._sock.settimeout(0.2)
        self._start_reader(self._read_loop)

    def _read_loop(self) -> None:
        while self._running:
            try:
                data = self._sock.recv(4096)
            except socket.timeout:
                continue
            except OSError as e:
                self._running = False
                self.on_error(f"Network error: {e}")
                return
            if not data:
                self._running = False
                self.on_error("Remote host closed the connection")
                return
            self.on_data(data)

    def write(self, data: bytes) -> None:
        if self._sock:
            self._sock.sendall(data)

    def close(self) -> None:
        super().close()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
