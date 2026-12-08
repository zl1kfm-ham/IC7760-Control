# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Connection dialog: Simulator / USB / TCP bridge / Icom LAN."""
from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QStackedWidget, QVBoxLayout,
                               QWidget, QHBoxLayout)

from .. import civ, models, credentials
from ..simulator import SimulatorTransport
from ..icomlan import IcomLanTransport, discover
from ..transports import SerialTransport, TcpTransport, Transport

KINDS = ["Simulator (no radio)", "USB (serial CI-V)", "Network: TCP CI-V bridge",
         "Network: Icom LAN (direct to radio)"]


def list_serial_ports() -> list[tuple[str, str]]:
    try:
        from serial.tools import list_ports
        return [(p.device, f"{p.device} - {p.description}") for p in list_ports.comports()]
    except Exception:
        return []


class ConnectDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Connect to {models.current().key}")
        self.setMinimumWidth(440)
        s = QSettings()

        self.kind = QComboBox(); self.kind.addItems(KINDS)
        self.addr = QLineEdit(s.value("conn/addr", f"{models.current().civ_addr:02X}"))
        self.addr.setInputMask("HH")
        self.stack = QStackedWidget()

        # simulator
        sim = QLabel(f"Built-in fake {models.current().key} for trying the interface without a radio.")
        sim.setWordWrap(True)
        self.stack.addWidget(sim)

        # serial
        ser = QWidget(); f = QFormLayout(ser)
        self.port = QComboBox(); self.port.setEditable(True)
        refresh = QPushButton("Refresh"); refresh.clicked.connect(self._fill_ports)
        row = QHBoxLayout(); row.addWidget(self.port, 1); row.addWidget(refresh)
        self.baud = QComboBox(); self.baud.addItems(["115200", "57600", "38400", "19200", "9600"])
        self.baud.setCurrentText(s.value("conn/baud", "115200"))
        f.addRow("Port", row); f.addRow("Baud", self.baud)
        self.stack.addWidget(ser)
        self._fill_ports(s.value("conn/port", ""))

        # tcp
        tcp = QWidget(); f = QFormLayout(tcp)
        self.host = QLineEdit(s.value("conn/host", "192.168.1.50"))
        self.tport = QSpinBox(); self.tport.setRange(1, 65535); self.tport.setValue(int(s.value("conn/tport", 4532)))
        hint = QLabel("Raw CI-V over TCP from a bridge (e.g. ser2net on a PC/Pi attached to the "
                      "radio's USB). For internet use, connect through a VPN.")
        hint.setWordWrap(True)
        f.addRow("Host", self.host); f.addRow("Port", self.tport); f.addRow(hint)
        self.stack.addWidget(tcp)

        # icom lan
        lan = QWidget(); f = QFormLayout(lan)
        self.lan_host = QComboBox(); self.lan_host.setEditable(True)
        self.lan_host.setEditText(s.value("conn/lan_host", ""))
        find = QPushButton("Find radio"); find.clicked.connect(self._find_radios)
        hrow = QHBoxLayout(); hrow.addWidget(self.lan_host, 1); hrow.addWidget(find)
        self.lan_user = QLineEdit(s.value("conn/lan_user", ""))
        self.lan_pass = QLineEdit(); self.lan_pass.setEchoMode(QLineEdit.Password)
        self.save_pass = QCheckBox(f"Save password ({credentials.store_name()})")
        self.save_pass.setToolTip("Stored encrypted by the operating system under your user account, "
                                  "never in the app's settings file")
        self.lan_status = QLabel("Radio: MENU > SET > Network > Network Control ON, and a Network "
                                 "User set up.")
        self.lan_status.setWordWrap(True)
        f.addRow("Radio IP", hrow); f.addRow("User", self.lan_user); f.addRow("Password", self.lan_pass)
        f.addRow("", self.save_pass)
        f.addRow(self.lan_status)
        self.stack.addWidget(lan)
        self._load_saved_password()
        self.lan_user.editingFinished.connect(self._load_saved_password)
        self.lan_host.currentTextChanged.connect(lambda _t: self._load_saved_password())
        if not credentials.available():
            self.save_pass.setEnabled(False)
            self.save_pass.setText("Save password (no secure store available on this system)")

        self.kind.currentIndexChanged.connect(self.stack.setCurrentIndex)
        self.kind.setCurrentIndex(int(s.value("conn/kind", 0)))

        self.autoconnect = QCheckBox("Connect automatically when the program starts")
        self.autoconnect.setChecked(s.value("conn/autoconnect", False) in (True, "true"))
        top = QFormLayout()
        top.addRow("Connection", self.kind)
        top.addRow("CI-V address (hex)", self.addr)
        top.addRow("", self.autoconnect)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Connect")
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(top); lay.addWidget(self.stack); lay.addWidget(buttons)

    def _fill_ports(self, preferred: str = "") -> None:
        cur = preferred or self.port.currentData() or self.port.currentText()
        self.port.clear()
        for dev, desc in list_serial_ports():
            self.port.addItem(desc, dev)
        idx = self.port.findData(cur)
        if idx >= 0:
            self.port.setCurrentIndex(idx)
        elif cur:
            self.port.setEditText(cur)

    def _find_radios(self) -> None:
        self.lan_status.setText("Searching the local network…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            extra = [self.lan_host.currentText()] if self.lan_host.currentText().count(".") == 3 else []
            found = discover(1.5, extra)
        finally:
            QApplication.restoreOverrideCursor()
        current = self.lan_host.currentText()
        self.lan_host.clear()
        self.lan_host.addItems(found)
        if found:
            self.lan_host.setCurrentText(current if current in found else found[0])
            self.lan_status.setText(f"Found {len(found)} Icom radio(s) on the network: {', '.join(found)}")
        else:
            self.lan_host.setEditText(current)
            self.lan_status.setText("No radio answered. Check Network Control is ON and the PC is on "
                                    "the same subnet, or type the IP in.")

    def _load_saved_password(self) -> None:
        pw = credentials.get_password(self.lan_host.currentText().strip(), self.lan_user.text().strip())
        if pw is not None:
            self.lan_pass.setText(pw)
            self.save_pass.setChecked(True)

    def can_autoconnect(self) -> bool:
        """Auto-connect only when nothing needs typing (LAN needs a saved password)."""
        if not self.autoconnect.isChecked():
            return False
        if self.kind.currentIndex() == 3:
            return bool(self.lan_host.currentText().strip() and self.lan_pass.text())
        return True

    def radio_addr(self) -> int:
        try:
            return int(self.addr.text() or "0", 16) or models.current().civ_addr
        except ValueError:
            return models.current().civ_addr

    def build_transport(self) -> Transport:
        s = QSettings()
        k = self.kind.currentIndex()
        s.setValue("conn/kind", k)
        s.setValue("conn/addr", self.addr.text())
        s.setValue("conn/autoconnect", self.autoconnect.isChecked())
        if k == 0:
            return SimulatorTransport(self.radio_addr())
        if k == 1:
            port = self.port.currentData() or self.port.currentText()
            s.setValue("conn/port", port); s.setValue("conn/baud", self.baud.currentText())
            return SerialTransport(port, int(self.baud.currentText()))
        if k == 2:
            s.setValue("conn/host", self.host.text()); s.setValue("conn/tport", self.tport.value())
            return TcpTransport(self.host.text(), self.tport.value())
        host = self.lan_host.currentText().strip()
        user = self.lan_user.text().strip()
        s.setValue("conn/lan_host", host); s.setValue("conn/lan_user", user)
        if self.save_pass.isChecked() and self.lan_pass.text():
            credentials.set_password(host, user, self.lan_pass.text())
        elif not self.save_pass.isChecked():
            credentials.delete_password(host, user)
        return IcomLanTransport(host, user, self.lan_pass.text())
