# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Digital modes / CAT settings: the CAT server for WSJT-X etc., and the audio devices
that carry receive audio to those programs and their transmit audio back."""
from __future__ import annotations

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QSpinBox)

from ..audio import list_devices

HELP = (
    "<b>In WSJT-X / JS8Call</b> (Settings → Radio): Rig <i>Hamlib NET rigctl</i>, "
    "Network Server <i>127.0.0.1:{port}</i> (MAIN) or <i>:{port1}</i> (SUB), PTT method <i>CAT</i>, "
    "Mode <i>Data/Pkt</i>, Split <i>Rig</i> or <i>Fake It</i>.<br>"
    "<b>fldigi</b>: Rig control → Hamlib → <i>Hamlib NET rigctl</i>, device <i>127.0.0.1:{port}</i>.<br><br>"
    "<b>Audio</b>: the program's <i>Input</i> must be where this app sends receive audio, and its "
    "<i>Output</i> where this app picks up transmit audio. Over the network that needs a virtual "
    "audio cable - e.g. the free VB-Audio Virtual Cable: choose <i>CABLE Input</i> below for "
    "'Receive audio to apps', and in WSJT-X select <i>CABLE Output</i> as its input. For "
    "transmit, a second cable (or VB-Audio's 'Hi-Fi Cable') is needed the other way round.<br>"
    "On a <b>USB</b> connection the programs can use the radio's own <i>USB Audio CODEC</i> "
    "directly instead.<br><br>"
    "A program can only transmit while <b>TX enable</b> is ticked. While digital modes are on, "
    "the radio's <b>DATA MOD</b> is set to LAN (USB on a USB cable) and put back on disconnect.")


class DigitalDialog(QDialog):
    def __init__(self, engine, cat_port: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Digital modes / CAT")
        self.setMinimumWidth(560)
        outs, ins = list_devices("output"), list_devices("input")

        def combo(names, current):
            c = QComboBox()
            c.addItem("(none)", "")
            for n in names:
                c.addItem(n, n)
            c.setCurrentIndex(max(0, c.findData(current)))
            return c

        self.enable = QCheckBox("Enable digital modes (CAT server + audio for programs)")
        self.enable.setChecked(engine.digital_enabled)
        self.port = QSpinBox(); self.port.setRange(1024, 65534); self.port.setValue(cat_port)
        self.rx_out = combo(outs, engine.dig_out_name)
        self.tx_in = combo(ins, engine.dig_in_name)
        f = QFormLayout(self)
        f.addRow(self.enable)
        f.addRow("CAT base port (MAIN; SUB = +1)", self.port)
        f.addRow("Receive audio to apps", self.rx_out)
        f.addRow("Transmit audio from apps", self.tx_in)
        help_ = QLabel(HELP.format(port=cat_port, port1=cat_port + 1)); help_.setWordWrap(True)
        f.addRow(help_)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept); b.rejected.connect(self.reject)
        f.addRow(b)

    def values(self) -> tuple[bool, int, str, str]:
        return (self.enable.isChecked(), self.port.value(), self.rx_out.currentData(),
                self.tx_in.currentData())
