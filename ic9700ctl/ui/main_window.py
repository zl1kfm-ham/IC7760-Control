# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Main window: every section is a dock panel (VFOs, scopes, receiver strips, meters...)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QPainter
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDockWidget,
                               QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QSizePolicy, QSlider, QSpinBox, QToolBar, QVBoxLayout,
                               QWidget)

from ..radio import MAIN, SUB, RadioController
import logging

from ..audio import AudioEngine
from ..catserver import CatServer
from .digital_dialog import DigitalDialog
from .digital_panels import CwPanel, FtPanel, RttyPanel, StationDialog, TxHelper, station
from ..digital.ftengine import FtEngine

log = logging.getLogger("icomctl.ui")
from .audio_bar import AudioToolBar
from .audio_scope import AudioScope
from .background import INTENSITY, STYLES, background
from .theme import THEMES, WINDOW, theme
from .connect_dialog import ConnectDialog
from .flow import FlowLayout, scrollable
from ..memories import MemoryStore
from .panels import BandBar, DiagnosticsPanel, ReceiverStrip, ScopePanel, VfoPanel, _pair, _quiet
from .. import bandplan, models
from .panels_more import FunctionsPanel, MemoriesPanel
from .widgets import (ACCENT, SUB_ACCENT, FrequencyDisplay, StationBanner, StationClock, make_meters,
                      show_tx_power)

TUNE_STEPS = [10, 50, 100, 500, 1000, 5000]
LAYOUT_VERSION = 9# bump when the default panel set changes, so old saved layouts are ignored

# Fallback widths per FIL1/2/3 until the radio reports the real width (1A 03).
DEFAULT_WIDTHS = {"SSB": (3000, 2400, 1800), "CW": (1200, 500, 250), "RTTY": (2400, 500, 250),
                  "AM": (9000, 6000, 3000), "FM": (15000, 10000, 7000)}


def default_width(mode: str, filt: int) -> int:
    fam = {"USB": "SSB", "LSB": "SSB", "CW-R": "CW", "RTTY-R": "RTTY"}.get(mode, mode)
    return DEFAULT_WIDTHS.get(fam, DEFAULT_WIDTHS["SSB"])[max(1, min(3, filt)) - 1]


def passband(mode: str, width: int) -> tuple[int, int]:
    """Receive passband relative to the dial frequency."""
    if mode == "USB":
        return 100, 100 + width
    if mode == "LSB":
        return -100 - width, -100
    return -width // 2, width // 2      # CW/RTTY/AM/FM: centred on the dial


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.model = models.current()
        self.setWindowTitle(self.model.app_name)
        self.resize(1500, 1000)
        self.radio = RadioController(self)
        self.active_rx = MAIN
        self.settings = QSettings()
        self.band_memory = {}
        self._load_band_memory()
        bandplan.region().changed.connect(self._region_changed)

        # VFOs
        self.vfo = [FrequencyDisplay("MAIN", ACCENT),
                    FrequencyDisplay("SUB", SUB_ACCENT, has_power=self.model.sub_onoff)]
        self.muted = [False, False]
        self._saved_af = [128, 128]
        for rx, v in enumerate(self.vfo):
            v.tuneRequested.connect(lambda hz, rx=rx: self.radio.set_freq(rx, hz))
            v.activated.connect(lambda rx=rx: self.set_active_rx(rx))
            v.muteClicked.connect(lambda rx=rx: self._toggle_mute(rx))
            v.setToolTip("Click to make active · scroll over a digit to tune it · double-click to type a "
                         "frequency · MUTE silences this receiver"
                         + (" · ON/OFF switches the SUB receiver (dual watch)"
                            if rx == SUB and self.model.sub_onoff else
                            "" if rx == SUB else f" (MAIN is always on - the {self.model.key} has no MAIN off)"))
        self.vfo[SUB].powerClicked.connect(self._toggle_sub_power)
        background().changed.connect(self.update)
        # scopes (panel = toolbar + spectrum/waterfall)
        self.scope_panels = [ScopePanel(MAIN, "MAIN", ACCENT, self.radio),
                             ScopePanel(SUB, "SUB", SUB_ACCENT, self.radio)]
        self.scope = [p.view for p in self.scope_panels]
        for p in self.scope_panels:
            # p.rx: on a one-scope radio the MAIN panel shows whichever band is selected
            p.view.tuneRequested.connect(lambda hz, p=p: (self.set_active_rx(p.rx), self.radio.set_freq(p.rx, hz)))
        # receiver strips
        self.strips = [ReceiverStrip(MAIN, self.radio), ReceiverStrip(SUB, self.radio)]
        # PC audio + audio scope (FFT + oscilloscope of the receive audio)
        self.audio = AudioEngine(self.radio, self)
        self.audio_scope = AudioScope()
        self.audio.rxAudio.connect(self.audio_scope.push)
        self.audio_bar = AudioToolBar(self.audio, self)
        # top row: callsign, name, grid and QTH, then the large LOCAL / UTC clocks (and the
        # DEMO badge) on the right (View > Station and clocks). The audio toolbar has the row below.
        self.station_bar = QToolBar("Station and clocks")
        self.station_bar.setObjectName("station_bar")
        self.station_bar.setMovable(False)
        self.banner = StationBanner(station)
        self.banner.clicked.connect(self._station_details)
        self.station_bar.addWidget(self.banner)
        self.clock = StationClock()
        self.station_bar.addWidget(self.clock)
        self.addToolBar(Qt.TopToolBarArea, self.station_bar)
        self.addToolBarBreak(Qt.TopToolBarArea)
        self.addToolBar(Qt.TopToolBarArea, self.audio_bar)
        self.audio_bar.audioScopeToggled.connect(lambda on: self.docks["Audio scope"].setVisible(on))
        self.audio.status.connect(lambda m: self.statusBar().showMessage(m, 8000))
        # CAT server for digital-mode programs and loggers
        self.cat = CatServer(self.radio, self)
        self.cat.pttRequested.connect(self._cat_ptt)
        self.cat.clientsChanged.connect(lambda _n: self._update_cat_label())
        self.audio_bar.digitalClicked.connect(self._digital_settings)
        # default port differs per radio, so two windows can both offer CAT
        self._cat_port = int(self.settings.value("digital/cat_port",
                                                 4532 + 2 * list(models.MODELS).index(self.model.key)))
        if self.audio.digital_enabled:
            err = self.cat.start(self._cat_port)
            if err:
                QTimer.singleShot(500, lambda: self.statusBar().showMessage(err, 10000))
        self._update_cat_label()
        # meters: needle dials (default) or bars - View > Meter style
        self.meter_style = self.settings.value("ui/meter_style", "dials")
        mbox = QWidget()
        self._meter_outer = QVBoxLayout(mbox)
        self._meter_outer.setContentsMargins(0, 0, 0, 0)
        self._meter_inner: QWidget | None = None
        self.s_boxes = {}
        for name in self.S_METERS:
            box = QWidget()
            bl = QVBoxLayout(box)
            bl.setContentsMargins(0, 0, 0, 0)
            self.s_boxes[name] = box
        self._build_meters()
        # phase 4 panels
        docs = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or str(Path.home())
        # the radio's own memory channels (the PC-side list of 0.9.0 is not used on the IC-9700)
        from .radio_mem_panel import RadioMemoriesPanel
        self.memories_panel = RadioMemoriesPanel(self.radio, lambda: self.active_rx,
                                                 lambda: self.open_radio_memories())
        self.functions_panel = FunctionsPanel(self.radio)

        self._build_docks(mbox, self._build_controls())
        self._build_digital()
        self._build_menus()

        # status bar
        self.conn_btn = QPushButton("Connect…")
        self.conn_btn.clicked.connect(self._toggle_connection)
        self.demo_btn = QPushButton("Demo")
        self.demo_btn.setToolTip(f"Run the program against a built-in simulated {self.model.key} - no radio needed")
        self.demo_btn.clicked.connect(self.start_demo)
        self.status_lbl = QLabel("Not connected")
        self.statusBar().addWidget(self.status_lbl, 1)
        self.capture_btn = QPushButton("Capture 10 s")
        self.capture_btn.setToolTip("Record 10 seconds of radio data to the captures folder for diagnosis")
        self.capture_btn.clicked.connect(self._start_capture)
        diag_btn = QPushButton("Diagnostics")
        diag_btn.setToolTip("Link health: command round-trip, timeouts, rejected commands, packet loss")
        diag_btn.clicked.connect(self._show_diagnostics)
        self.statusBar().addPermanentWidget(diag_btn)
        self.statusBar().addPermanentWidget(self.capture_btn)
        self.statusBar().addPermanentWidget(self.demo_btn)
        self.statusBar().addPermanentWidget(self.conn_btn)

        # radio signals
        r = self.radio
        r.connected.connect(self._on_connected)
        r.disconnected.connect(self._on_disconnected)
        self._reconnect = QTimer(self)        # lost link: try the saved connection again
        self._reconnect.setSingleShot(True)
        self._reconnect.timeout.connect(self._try_reconnect)
        self._reconnect_n = 0
        self._was_demo = False
        r.freqChanged.connect(self._on_freq)
        r.modeChanged.connect(self._on_mode)
        r.filterWidthChanged.connect(self._on_width)
        r.meterChanged.connect(self._on_meter)
        r.levelChanged.connect(self._on_level)
        r.scopeStatus.connect(lambda rx, text: self._scope_view(rx).clear(text)
                              if self._scope_view(rx) is not None and text else None)
        r.scopeFrame.connect(lambda rx, lo, hi, a: self._scope_view(rx).push(lo, hi, a, r.scope_center.get(rx, False))
                             if self._scope_view(rx) is not None else None)
        r.txChanged.connect(self._on_tx)
        r.splitChanged.connect(lambda on: _quiet(self.split_btn, lambda: self.split_btn.setChecked(on)))
        r.ritChanged.connect(self._on_rit)
        r.selectedChanged.connect(lambda rx: self.set_active_rx(rx, send=False))
        r.addressDetected.connect(self._check_model)
        r.subRxChanged.connect(self._on_sub_rx)
        r.rxFuncChanged.connect(self._on_rx_func)
        r.log.connect(lambda m: self.statusBar().showMessage(m, 5000))
        r.captureFinished.connect(self._capture_done)

        self.set_active_rx(MAIN)
        self._restore_layout()

    # ------------------------------------------------------------ layout
    def _dock(self, title: str, widget: QWidget, scroll: bool = True) -> QDockWidget:
        """scroll=True wraps the panel so it can be made smaller than its controls
        (it scrolls); displays that scale themselves (VFOs, scopes) pass False."""
        d = QDockWidget(title, self)
        d.setObjectName("dock_" + "".join(ch for ch in title if ch.isalnum()))
        d.setWidget(scrollable(widget) if scroll else widget)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
                      | QDockWidget.DockWidgetClosable)
        self.docks[title] = d
        return d

    def _build_docks(self, meters: QWidget, controls: dict[str, QWidget]) -> None:
        """Every panel is a dock: drag by its title bar to move, double-click it to pop
        out into its own window, drop it on another panel to make tabs."""
        self.docks: dict[str, QDockWidget] = {}
        # the central widget is an invisible zero-height strip: it must be allowed to take
        # width, or Qt hands all spare width to the side panels
        placeholder = QWidget()
        placeholder.setMaximumHeight(0)
        self.setCentralWidget(placeholder)
        self.setDockOptions(QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks
                            | QMainWindow.AllowTabbedDocks)

        # each frequency display carries its own receiver's mode buttons (View > Mode buttons)
        self.vfo_panels = [VfoPanel(MAIN, self.vfo[MAIN], self.radio), VfoPanel(SUB, self.vfo[SUB], self.radio)]
        for p in self.vfo_panels:
            p.bandClicked.connect(lambda rx, name: self._goto_band(name, rx))
        self._dock("MAIN VFO", self.vfo_panels[MAIN], scroll=False)
        self._dock("SUB VFO", self.vfo_panels[SUB], scroll=False)
        self._dock("MAIN scope", self.scope_panels[MAIN], scroll=False)
        self._dock("SUB scope", self.scope_panels[SUB], scroll=False)
        aud = self._dock("Audio scope", self.audio_scope, scroll=False)
        aud.visibilityChanged.connect(lambda _v: self._sync_audio_buttons())
        self._dock("Meters", meters)
        for name, title in self.S_METERS.items():
            self._dock(title, self.s_boxes[name], scroll=False)
        for name in ("Band", "Mode / Filter", "Receiver", "Transmit"):
            self._dock(name, controls[name])
        self._dock("Functions", self.functions_panel)
        self._dock("Memories", self.memories_panel, scroll=False)
        self._dock("MAIN receiver", self.strips[MAIN])
        self._dock("SUB receiver", self.strips[SUB])
        # diagnostics: its own floating window, opened from the status bar or View menu
        diag = self._dock("Diagnostics", DiagnosticsPanel(self.radio))
        self.addDockWidget(Qt.RightDockWidgetArea, diag)
        diag.setFloating(True)
        diag.resize(360, 380)
        diag.hide()
        self.panel_pos = self.settings.value("ui/panel_pos", "bottom")
        self.mode_buttons = self.settings.value("ui/mode_buttons", "both")
        self.band_buttons = self.settings.value("ui/band_buttons", "both")
        self._arrange(self.panel_pos)
        aud.hide()

    DIGITAL_DOCKS = {"CW": (780, 440), "RTTY": (800, 460), "FT8 / FT4": (940, 640)}

    def _build_digital(self) -> None:
        """CW, RTTY and FT8/FT4 panels. They open as their own windows (Digital menu) and
        can be docked anywhere; a hidden panel doesn't decode, so it costs nothing."""
        self.txh = TxHelper(self.radio, self.audio, self.tx_enable, self)
        self.txh.message.connect(lambda m: self.statusBar().showMessage(m, 8000))
        self.ft_engine = FtEngine(self)
        get_rx = lambda: self.active_rx
        self.cw_panel = CwPanel(self.radio, self.audio, self.txh, get_rx)
        self.rtty_panel = RttyPanel(self.radio, self.audio, self.txh, get_rx)
        self.ft_panel = FtPanel(self.radio, self.audio, self.txh, get_rx, self.ft_engine)
        for (title, size), panel in zip(self.DIGITAL_DOCKS.items(),
                                        (self.cw_panel, self.rtty_panel, self.ft_panel)):
            d = self._dock(title, panel, scroll=False)
            self.addDockWidget(Qt.RightDockWidgetArea, d)
            d.setFloating(True)
            d.resize(*size)
            d.hide()
            d.visibilityChanged.connect(lambda vis, p=panel: p.set_shown(vis))

    def _station_details(self) -> None:
        if StationDialog(self).exec() == StationDialog.Accepted:
            self.ft_panel.generate()
            self.banner.refresh()

    CONTROL_DOCKS = ("Meters", "Band", "Mode / Filter", "Receiver", "Transmit",
                     "MAIN receiver", "SUB receiver", "Functions", "Memories")
    DISPLAY_DOCKS = ("Main - S", "MAIN VFO", "SUB VFO", "Sub - S", "MAIN scope", "SUB scope")

    def _arrange(self, pos: str) -> None:
        """Place the panels. Displays (VFOs, scopes, audio scope) always fill the main
        area; the control panels go along the bottom or down the left or right side.
        Both side areas always run the full height, so any panel can also be dragged
        to either side by hand."""
        d = self.docks
        T, L, R, B = (Qt.TopDockWidgetArea, Qt.LeftDockWidgetArea,
                      Qt.RightDockWidgetArea, Qt.BottomDockWidgetArea)
        side = {"left": L, "right": R}.get(pos)
        self.setCorner(Qt.TopLeftCorner, L if pos == "left" else T)
        self.setCorner(Qt.TopRightCorner, R if pos == "right" else T)
        self.setCorner(Qt.BottomLeftCorner, L)
        self.setCorner(Qt.BottomRightCorner, R)
        visible = {n: d[n].isVisible() for n in ("Audio scope", "Main - S", "Sub - S")}
        first_time = not getattr(self, "_arranged", False)
        self._arranged = True
        for name in self.DISPLAY_DOCKS + ("Audio scope",) + self.CONTROL_DOCKS:
            d[name].setFloating(False)
            self.removeDockWidget(d[name])

        # displays: top row = Main S-meter | MAIN VFO | SUB VFO | Sub S-meter (like the
        # radio's screen), then a row with both scopes, then the audio scope row
        self.addDockWidget(T, d["Main - S"])
        self.splitDockWidget(d["Main - S"], d["MAIN VFO"], Qt.Horizontal)
        self.splitDockWidget(d["MAIN VFO"], d["SUB VFO"], Qt.Horizontal)
        self.splitDockWidget(d["SUB VFO"], d["Sub - S"], Qt.Horizontal)
        self.addDockWidget(T, d["MAIN scope"], Qt.Vertical)
        self.splitDockWidget(d["MAIN scope"], d["SUB scope"], Qt.Horizontal)
        self._single_scope_layout()
        self.addDockWidget(T, d["Audio scope"], Qt.Vertical)   # full-width row under the scopes

        if side is None:
            # bottom: meters down the left, then band/mode/receiver/transmit and the two strips
            self.addDockWidget(L, d["Meters"])
            self.addDockWidget(B, d["Band"])
            self.addDockWidget(B, d["MAIN receiver"], Qt.Vertical)
            self.splitDockWidget(d["Band"], d["Mode / Filter"], Qt.Horizontal)
            self.splitDockWidget(d["Mode / Filter"], d["Receiver"], Qt.Horizontal)
            self.splitDockWidget(d["Receiver"], d["Transmit"], Qt.Horizontal)
            self.splitDockWidget(d["MAIN receiver"], d["SUB receiver"], Qt.Horizontal)
            self.tabifyDockWidget(d["Band"], d["Memories"])
            self.splitDockWidget(d["Transmit"], d["Functions"], Qt.Vertical)   # stacked, not tabbed
            d["Band"].raise_()
        else:
            # one side column of full-width rows: meters; band | mode; then two columns -
            # receiver over the MAIN/SUB strips (tabs), transmit over functions (stacked)
            self.addDockWidget(side, d["Meters"])
            self.splitDockWidget(d["Meters"], d["Band"], Qt.Vertical)
            self.splitDockWidget(d["Band"], d["Receiver"], Qt.Vertical)   # rows first, so each
            self.splitDockWidget(d["Band"], d["Mode / Filter"], Qt.Horizontal)  # spans the width
            self.splitDockWidget(d["Receiver"], d["Transmit"], Qt.Horizontal)
            self.splitDockWidget(d["Receiver"], d["MAIN receiver"], Qt.Vertical)
            self.splitDockWidget(d["Transmit"], d["Functions"], Qt.Vertical)
            self.tabifyDockWidget(d["MAIN receiver"], d["SUB receiver"])
            self.tabifyDockWidget(d["Band"], d["Memories"])
            d["MAIN receiver"].raise_(); d["Band"].raise_()
        for name in ("MAIN VFO", "SUB VFO", "MAIN scope", "SUB scope") + self.CONTROL_DOCKS:
            d[name].show()
        self._single_scope_layout()
        d["Audio scope"].setVisible(visible["Audio scope"])
        for name in ("Main - S", "Sub - S"):         # S-meters: shown by default, else as they were
            d[name].setVisible(True if first_time else visible[name])
        self.apply_mode_buttons()

    def set_mode_buttons(self, where: str) -> None:
        self.mode_buttons = where
        self.settings.setValue("ui/mode_buttons", where)
        self.apply_mode_buttons()

    def apply_mode_buttons(self) -> None:
        """'vfo' = buttons in each frequency display, 'panel' = the Mode / Filter panel, 'both'.
        The band buttons have the same choice (View > Band buttons)."""
        where = self.mode_buttons
        for p in self.vfo_panels:
            p.set_bar_visible(where in ("vfo", "both"))
        self.docks["Mode / Filter"].setVisible(where in ("panel", "both"))
        bands = getattr(self, "band_buttons", "both")
        for p in self.vfo_panels:
            p.set_bands_visible(bands in ("vfo", "both"))
        self.docks["Band"].setVisible(bands in ("panel", "both"))

    def set_band_buttons(self, where: str) -> None:
        self.band_buttons = where
        self.settings.setValue("ui/band_buttons", where)
        self.apply_mode_buttons()

    S_METERS = {"S": "Main - S", "S-SUB": "Sub - S"}     # meter name -> its own dock

    def _build_meters(self) -> None:
        """Meters panel = Po, SWR, ALC, COMP, Vd, Id (each can be hidden); the two
        S-meters live in their own panels so they can be moved and sized freely."""
        if self._meter_inner is not None:
            self._meter_outer.removeWidget(self._meter_inner)
            self._meter_inner.deleteLater()
        self.meters = make_meters(self.meter_style)
        hidden = self._hidden_meters()
        inner = QWidget()
        if self.meter_style == "dials":
            lay = FlowLayout(inner, margin=4, hspacing=6, vspacing=6)   # dials wrap to fit
        else:
            lay = QVBoxLayout(inner)
        for name, m in self.meters.items():
            if name in self.S_METERS:
                continue
            lay.addWidget(m)
            m.setVisible(name not in hidden)
        if self.meter_style != "dials":
            lay.addStretch(1)
        self._meter_inner = inner
        self._meter_outer.addWidget(inner)
        for name in self.S_METERS:
            box_lay = self.s_boxes[name].layout()
            while box_lay.count():
                old = box_lay.takeAt(0).widget()
                if old is not None:
                    old.deleteLater()
            m = self.meters[name]
            m.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            m.setMinimumSize(120, 40)
            box_lay.addWidget(m)
        if hasattr(self, "radio"):
            self.meters["S"].freq_hz = self.radio.freq[MAIN]
            self.meters["S-SUB"].freq_hz = self.radio.freq[SUB]

    def _hidden_meters(self) -> set:
        v = self.settings.value("meters/hidden", []) or []
        return {v} if isinstance(v, str) else set(v)     # one item comes back as a plain string

    def set_meter_hidden(self, name: str, hide: bool) -> None:
        hidden = self._hidden_meters()
        hidden.discard(name)
        if hide:
            hidden.add(name)
        self.settings.setValue("meters/hidden", sorted(hidden))
        self.meters[name].setVisible(not hide)

    def set_meter_style(self, style: str) -> None:
        self.meter_style = style
        self.settings.setValue("ui/meter_style", style)
        self._build_meters()

    def set_panel_position(self, pos: str) -> None:
        self.panel_pos = pos
        self.settings.setValue("ui/panel_pos", pos)
        self._arrange(pos)
        QTimer.singleShot(0, self._apply_default_sizes)

    def _apply_default_sizes(self) -> None:
        """Panels can shrink freely, so give each arrangement explicit starting sizes
        (otherwise Qt hands most of the space to whichever panel asks first)."""
        d = self.docks
        W, H = self.width(), self.height()
        if self.panel_pos in ("left", "right"):
            sw = min(580, max(400, W // 4))     # two ~290 px columns on a wide screen
            self.resizeDocks([d["Meters"]], [sw], Qt.Horizontal)
            # meters: only as tall as their dials need, the rest goes to the controls below
            mh = min(int(H * .30), d["Meters"].widget().sizeHint().height() + 34)
            bh = int(H * .17)
            rest = max(300, H - mh - bh - 60)
            self.resizeDocks([d["Meters"], d["Band"], d["Receiver"]], [mh, bh, rest], Qt.Vertical)
            self.resizeDocks([d["Receiver"], d["MAIN receiver"]], [int(rest * .36), int(rest * .64)],
                             Qt.Vertical)
            self.resizeDocks([d["Transmit"], d["Functions"]], [int(rest * .42), int(rest * .58)],
                             Qt.Vertical)
            # the side column can end up wider than asked (the meters set its minimum):
            # split whatever width it really got evenly between its two columns
            QTimer.singleShot(0, self._balance_side_columns)
            disp = W - sw
        else:
            mw = 360 if self.meter_style == "dials" else 330      # dials: two per row
            self.resizeDocks([d["Meters"]], [mw], Qt.Horizontal)
            rest = max(600, W - mw - 10)
            self.resizeDocks([d["Band"], d["Mode / Filter"], d["Receiver"], d["Transmit"]],
                             [int(rest * .2), int(rest * .3), int(rest * .27), int(rest * .23)],
                             Qt.Horizontal)
            self.resizeDocks([d["MAIN receiver"], d["SUB receiver"]], [rest // 2, rest // 2],
                             Qt.Horizontal)
            self.resizeDocks([d["Band"], d["MAIN receiver"]], [130, 200], Qt.Vertical)
            disp = W
        sw = 200          # each S-meter beside its frequency display
        self.resizeDocks([d["Main - S"], d["MAIN VFO"], d["SUB VFO"], d["Sub - S"]],
                         [sw, (disp - 2 * sw) // 2, (disp - 2 * sw) // 2, sw], Qt.Horizontal)
        if self.model.dual_scope:
            self.resizeDocks([d["MAIN scope"], d["SUB scope"]], [disp // 2, disp // 2], Qt.Horizontal)
        scope_h = int(H * (0.62 if self.panel_pos in ("left", "right") else 0.42))
        vfo_h = (120 + (34 if self.mode_buttons in ("vfo", "both") else 0)
                 + (30 if self.band_buttons in ("vfo", "both") else 0))
        self.resizeDocks([d["MAIN VFO"], d["MAIN scope"]], [vfo_h, max(250, scope_h)], Qt.Vertical)

    def _single_scope_layout(self) -> None:
        """One-scope radios (IC-9700): a single full-width "Scope" panel that shows the
        selected band; the SUB scope panel is hidden and left out of the View menu."""
        if self.model.dual_scope:
            return
        d = self.docks
        d["MAIN scope"].setWindowTitle("Scope")
        d["SUB scope"].hide()
        d["SUB scope"].toggleViewAction().setVisible(False)

    def _balance_side_columns(self) -> None:
        d = self.docks
        half = max(170, d["Meters"].width() // 2)
        self.resizeDocks([d["Band"], d["Mode / Filter"]], [half, half], Qt.Horizontal)
        self.resizeDocks([d["Receiver"], d["Transmit"]], [half, half], Qt.Horizontal)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not getattr(self, "_sized", False):
            self._sized = True
            if not self._restored:
                QTimer.singleShot(0, self._apply_default_sizes)

    def _build_menus(self) -> None:
        radio = self.menuBar().addMenu("&Radio")
        radio.addAction("Connect / Disconnect…").triggered.connect(self._toggle_connection)
        radio.addAction("Demo mode (no radio needed)").triggered.connect(self.start_demo)
        radio.addAction("Capture 10 s of radio data").triggered.connect(self._start_capture)
        radio.addAction("Station details…").triggered.connect(self._station_details)
        radio.addAction("Memory channels (program the radio)…").triggered.connect(
            self.open_radio_memories)
        radio.addSeparator()
        # the IC-7760 has its own program
        radio.addAction("Open IC7760 Control").triggered.connect(lambda: self.open_other_program())
        radio.addAction("Open IC7760 Control - demo (no radio)").triggered.connect(
            lambda: self.open_other_program(demo=True))
        radio.addSeparator()
        radio.addAction("Exit").triggered.connect(self.close)

        view = self.menuBar().addMenu("&View")
        for title, d in self.docks.items():
            if title not in self.DIGITAL_DOCKS:
                view.addAction(d.toggleViewAction())

        dig = self.menuBar().addMenu("&Digital")
        for title in self.DIGITAL_DOCKS:
            a = self.docks[title].toggleViewAction()
            a.setText({"CW": "CW decoder / keyboard", "RTTY": "RTTY",
                       "FT8 / FT4": "FT8 / FT4"}[title])
            dig.addAction(a)
        dig.addSeparator()
        dig.addAction("Station details (call, grid, name)…").triggered.connect(self._station_details)
        dig.addAction("Sync clock now (FT8/FT4)").triggered.connect(self.ft_panel.sync_clock)
        dig.addSeparator()
        dig.addAction("External programs (WSJT-X, fldigi): CAT && audio…").triggered.connect(self._digital_settings)
        view.addSeparator()
        view.addAction(self.station_bar.toggleViewAction())
        lock = view.addAction("Lock layout")
        lock.setCheckable(True)
        lock.toggled.connect(self._lock_layout)
        self._lock_action = lock
        view.addAction("Reset layout").triggered.connect(self._reset_layout)
        posmenu = view.addMenu("Control panels position")
        pgroup = QActionGroup(self)
        for key, label in (("bottom", "Bottom"), ("left", "Left side"), ("right", "Right side")):
            a = posmenu.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == self.panel_pos)
            pgroup.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_panel_position(k))
        bmenu = view.addMenu("Mode buttons")
        bgroup2 = QActionGroup(self)
        for key, label in (("vfo", "In the frequency displays (per receiver)"),
                           ("panel", "In the Mode / Filter panel"), ("both", "Both")):
            a = bmenu.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == self.mode_buttons)
            bgroup2.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_mode_buttons(k))
        bbmenu = view.addMenu("Band buttons")
        bgroup3 = QActionGroup(self)
        for key, label in (("vfo", "In the frequency displays (per receiver)"),
                           ("panel", "In the Band panel"), ("both", "Both")):
            a = bbmenu.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == self.band_buttons)
            bgroup3.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_band_buttons(k))
        rmenu = view.addMenu("Band plan region")
        rgroup = QActionGroup(self)
        self._region_actions = {}
        for r, label in bandplan.REGION_NAMES.items():
            a = rmenu.addAction(label)
            a.setCheckable(True)
            a.setChecked(r == bandplan.region().value)
            rgroup.addAction(a)
            a.triggered.connect(lambda _=False, r=r: bandplan.region().set(r))
            self._region_actions[r] = a
        bandplan.region().changed.connect(lambda r: self._region_actions[r].setChecked(True))
        smenu = view.addMenu("Show meters")
        for title in self.S_METERS.values():
            smenu.addAction(self.docks[title].toggleViewAction())
        smenu.addSeparator()
        hidden = self._hidden_meters()
        for name in ("Po", "SWR", "ALC", "COMP", "Vd", "Id"):
            a = smenu.addAction(name)
            a.setCheckable(True)
            a.setChecked(name not in hidden)
            a.toggled.connect(lambda on, n=name: self.set_meter_hidden(n, not on))
        mmenu = view.addMenu("Meter style")
        mgroup = QActionGroup(self)
        for key, label in (("dials", "Dials (needle gauges)"), ("bars", "Bars")):
            a = mmenu.addAction(label)
            a.setCheckable(True)
            a.setChecked(key == self.meter_style)
            mgroup.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_meter_style(k))
        view.addSeparator()
        tmenu = view.addMenu("Theme")
        tgroup = QActionGroup(self)
        for name in THEMES:
            a = tmenu.addAction(f"{name} mode")
            a.setCheckable(True)
            a.setChecked(name == theme().name)
            tgroup.addAction(a)
            a.triggered.connect(lambda _=False, n=name: theme().set(n))
        bg = background()
        bgmenu = view.addMenu("Display background")
        group = QActionGroup(self)
        for style in STYLES:
            a = bgmenu.addAction(style + ("…" if style == "Custom image" else ""))
            a.setCheckable(True)
            a.setChecked(style == bg.style)
            group.addAction(a)
            a.triggered.connect(lambda _=False, s=style: self._choose_background(s))
        bgmenu.addSeparator()
        spec = bgmenu.addAction("Show map behind spectrum")
        spec.setCheckable(True)
        spec.setChecked(bg.in_spectrum)
        spec.toggled.connect(bg.set_in_spectrum)
        bgmenu.addSeparator()
        igroup = QActionGroup(self)
        for name in INTENSITY:
            a = bgmenu.addAction(name)
            a.setCheckable(True)
            a.setChecked(name == bg.intensity)
            igroup.addAction(a)
            a.triggered.connect(lambda _=False, n=name: bg.set_intensity(n))

        help_ = self.menuBar().addMenu("&Help")
        help_.addAction("About IC-9700 Control").triggered.connect(self._about)

    def _about(self) -> None:
        from .. import __version__
        QMessageBox.about(
            self, "About IC-9700 Control",
            f"<h3>IC-9700 Control {__version__}</h3>"
            "<p>Control software for the Icom IC-9700. The IC-7760 has its own program, "
            "IC7760 Control (Radio menu).</p>"
            "<p>Copyright © 2026 the IC7760 Control contributors.</p>"
            "<p>This program is free software: you can redistribute it and/or modify it under the "
            "terms of the GNU General Public License as published by the Free Software Foundation, "
            "either version 3 of the License, or (at your option) any later version.</p>"
            "<p>This program is distributed in the hope that it will be useful, but <b>WITHOUT ANY "
            "WARRANTY</b>; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A "
            "PARTICULAR PURPOSE. See the LICENSE file or "
            "<a href='https://www.gnu.org/licenses/'>gnu.org/licenses</a> for details.</p>"
            "<p>Icom LAN protocol knowledge draws on the public work of the kappanhang, wfview and "
            "AetherSDR projects. FT8/FT4 are protocols by K1JT, K9AN and the WSJT-X team; the "
            "protocol tables come from ft8_lib by Karlis Goba (MIT licence). Icom and IC-7760 are "
            "trademarks of Icom Inc.; this project is not affiliated with Icom.</p>")

    def _choose_background(self, style: str) -> None:
        if style == "Custom image":
            path, _ = QFileDialog.getOpenFileName(self, "Choose a background image", "",
                                                  "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
            if not path:
                return
            background().set_style(style, path)
        else:
            background().set_style(style)

    def _lock_layout(self, locked: bool) -> None:
        feats = QDockWidget.NoDockWidgetFeatures if locked else (
            QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
        for d in self.docks.values():
            d.setFeatures(feats)
        self.settings.setValue("ui/locked", locked)

    def _reset_layout(self) -> None:
        self.docks["Audio scope"].hide()
        self.set_panel_position(self.panel_pos)

    def _restore_layout(self) -> None:
        geo = self.settings.value("ui/geometry")
        state = self.settings.value("ui/state")
        if geo is not None:
            self.restoreGeometry(geo)
        self._restored = state is not None and bool(self.restoreState(state, LAYOUT_VERSION))
        self._single_scope_layout()   # a layout saved by 0.9.0 test builds still had two
        self.apply_mode_buttons()     # the saved layout may not match the current choice
        if self.settings.value("ui/locked", False) in (True, "true"):
            self._lock_action.setChecked(True)

    def _save_layout(self) -> None:
        self.settings.setValue("ui/geometry", self.saveGeometry())
        self.settings.setValue("ui/state", self.saveState(LAYOUT_VERSION))

    # ------------------------------------------------------------ controls
    def _build_controls(self) -> dict[str, QWidget]:
        panels: dict[str, QWidget] = {}

        # bands: buttons wrap onto as many rows as the panel's width allows; the band plan
        # region (band edges) is chosen underneath
        bands = QWidget()
        bv = QVBoxLayout(bands)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(2)
        self.band_bar = BandBar()
        self.band_bar.bandClicked.connect(self._goto_band)
        bv.addWidget(self.band_bar)
        rrow = QHBoxLayout()
        rrow.setContentsMargins(6, 0, 6, 4)
        self.region_combo = QComboBox()
        for r, label in bandplan.REGION_NAMES.items():
            self.region_combo.addItem(f"Region {r}", r)
            self.region_combo.setItemData(self.region_combo.count() - 1, label, Qt.ToolTipRole)
        self.region_combo.setCurrentIndex(self.region_combo.findData(bandplan.region().value))
        self.region_combo.setToolTip("ITU region, sets the band edges (saved):\n"
                                     + "\n".join(bandplan.REGION_NAMES.values()))
        self.region_combo.currentIndexChanged.connect(
            lambda _i: bandplan.region().set(self.region_combo.currentData()))
        rrow.addWidget(QLabel("Band plan"))
        rrow.addWidget(self.region_combo, 1)
        bv.addLayout(rrow)
        bv.addStretch(1)
        panels["Band"] = bands

        # modes + data + filters (also wrapping)
        modes = QWidget()
        mlay = FlowLayout(modes)
        self.mode_group = QButtonGroup(self)
        self.mode_btns = {}
        for m in self.model.modes:
            b = QPushButton(m); b.setCheckable(True); b.setFixedWidth(56)
            b.clicked.connect(lambda _=False, m=m: self.radio.set_mode(self.active_rx, m))
            self.mode_group.addButton(b); self.mode_btns[m] = b
            mlay.addWidget(b)
        self.data_btn = QPushButton("DATA"); self.data_btn.setCheckable(True); self.data_btn.setFixedWidth(56)
        self.data_btn.setToolTip("Data mode (USB-D etc.): on the radio this selects the DATA MOD audio input")
        self.data_btn.clicked.connect(lambda on: self.radio.set_mode(
            self.active_rx, self.radio.mode[self.active_rx] or "USB", data=on))
        mlay.addWidget(self.data_btn)
        self.fil_group = QButtonGroup(self)
        self.fil_btns = []
        for i in (1, 2, 3):
            b = QPushButton(f"FIL{i}"); b.setCheckable(True); b.setFixedWidth(56)
            b.clicked.connect(lambda _=False, i=i: self.radio.set_mode(
                self.active_rx, self.radio.mode[self.active_rx] or "USB", i))
            self.fil_group.addButton(b); self.fil_btns.append(b)
            mlay.addWidget(b)
        panels["Mode / Filter"] = modes

        # receiver: swap, split, tuning step, RIT / delta-TX
        rxbox = QWidget()
        rl = FlowLayout(rxbox, margin=6, hspacing=6, vspacing=6)
        swap = QPushButton("M ⇄ S"); swap.clicked.connect(self.radio.swap_main_sub)
        self.split_btn = QPushButton("SPLIT"); self.split_btn.setCheckable(True)
        self.split_btn.toggled.connect(self.radio.set_split)
        self.step = QComboBox()
        for s in TUNE_STEPS:
            self.step.addItem(f"{s} Hz" if s < 1000 else f"{s // 1000} kHz", s)
        self.step.setCurrentIndex(2)
        self.step.currentIndexChanged.connect(self._set_step)
        self.rit_btn = QPushButton("RIT"); self.rit_btn.setCheckable(True)
        self.rit_btn.toggled.connect(self.radio.set_rit)
        self.dtx_btn = QPushButton("ΔTX"); self.dtx_btn.setCheckable(True)
        self.dtx_btn.toggled.connect(self.radio.set_dtx)
        self.rit_hz = QSpinBox(); self.rit_hz.setRange(-self.model.rit_max, self.model.rit_max)
        self.rit_hz.setSingleStep(10)
        self.rit_hz.setSuffix(" Hz"); self.rit_hz.setKeyboardTracking(False)
        self.rit_hz.setToolTip("RIT / ΔTX offset (acts on the selected receiver)")
        self.rit_hz.valueChanged.connect(self.radio.set_rit_offset)
        clr = QPushButton("CLR"); clr.clicked.connect(lambda: self.rit_hz.setValue(0))
        self.subrx_btn = QPushButton("SUB RX"); self.subrx_btn.setCheckable(True); self.subrx_btn.setChecked(True)
        self.subrx_btn.setToolTip("SUB receiver on/off (dual watch)")
        self.subrx_btn.toggled.connect(self.radio.set_sub_rx)
        for w in (swap, self.split_btn, self.subrx_btn, _pair("Step", self.step),
                  self.rit_btn, self.dtx_btn, self.rit_hz, clr):
            rl.addWidget(w)
        # IC-9700: SUB band always on, no delta-TX
        self.subrx_btn.setVisible(self.model.sub_onoff)
        self.dtx_btn.setVisible(self.model.has_dtx)
        if not self.model.has_dtx:
            self.rit_hz.setToolTip("RIT offset (acts on the selected band)")
        panels["Receiver"] = rxbox

        # transmit: power (with watts), mic gain, AMP drive limit, interlock, PTT
        txbox = QWidget()
        tl = FlowLayout(txbox, margin=6, hspacing=8, vspacing=6)
        self.sliders: dict[str, QSlider] = {}
        self.pwr_lbl = QLabel("— W")
        self.pwr_lbl.setMinimumWidth(48)
        for name, label in (("PWR", "RF power"), ("MIC", "Mic gain")):
            s = QSlider(Qt.Horizontal); s.setRange(0, 255); s.setMinimumWidth(120)
            s.valueChanged.connect(lambda v, n=name: self._level_moved(n, v))
            self.sliders[name] = s
            box = _pair(label, s)
            if name == "PWR":
                box.layout().addWidget(self.pwr_lbl)
            tl.addWidget(box)
        self.amp_btn = QPushButton("AMP"); self.amp_btn.setCheckable(True)
        self.amp_btn.setToolTip("External amplifier: drop the radio to the drive power set here and "
                                "hold it there (the power slider can't go higher) until AMP is off")
        self.amp_w = QSpinBox(); self.amp_w.setRange(2, 200); self.amp_w.setSuffix(" W")
        self.amp_w.setValue(int(self.settings.value("tx/amp_watts", 18)))
        self.amp_w.setToolTip("Amplifier drive power")
        self.amp_w.valueChanged.connect(self._amp_watts_changed)
        self.amp_btn.toggled.connect(self._amp_toggled)
        abox = QWidget(); ah = QHBoxLayout(abox); ah.setContentsMargins(0, 0, 0, 0)
        ah.addWidget(self.amp_btn); ah.addWidget(self.amp_w)
        tl.addWidget(abox)
        self.tx_enable = QCheckBox("TX enable")
        self.tx_enable.setToolTip("Safety interlock: PTT is ignored until this is ticked")
        self.ptt = QPushButton("PTT"); self.ptt.setCheckable(True); self.ptt.setObjectName("ptt")
        self.ptt.setMinimumSize(110, 44)
        self.ptt.toggled.connect(self._ptt_toggled)
        tl.addWidget(self.tx_enable); tl.addWidget(self.ptt)
        panels["Transmit"] = txbox
        return panels

    # ------------------------------------------------------------ RF power / amplifier
    def max_watts(self) -> float:
        """Full power on the transmitting band: 200 W (IC-7760); IC-9700 100 / 75 / 10 W
        on 2 m / 70 cm / 23 cm."""
        return self.model.max_watts(self.radio.freq[self.radio.selected])

    def watts_to_level(self, w: float) -> int:
        return max(0, min(255, round(w / self.max_watts() * 255)))

    def level_to_watts(self, lvl: int) -> float:
        return lvl / 255 * self.max_watts()

    # ------------------------------------------------------------ radio models / windows
    def open_radio_memories(self) -> None:
        """The radio's own memory channels, edited here and written to the IC-9700."""
        from .radio_memory_dialog import RadioMemoryDialog
        dlg = getattr(self, "_radio_mem_dlg", None)
        if dlg is None or not dlg.isVisible():
            dlg = self._radio_mem_dlg = RadioMemoryDialog(self.radio, self)
            dlg.setAttribute(Qt.WA_DeleteOnClose)
            dlg.destroyed.connect(lambda: setattr(self, "_radio_mem_dlg", None))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def open_other_program(self, demo: bool = False) -> None:
        """Start IC7760 Control: a separate program with its own window and settings."""
        from .. import other_program
        if other_program.start(demo):
            self.statusBar().showMessage(f"Opening {other_program.NAME}…", 5000)
        else:
            QMessageBox.warning(self, other_program.NAME,
                                f"Couldn't start {other_program.NAME}. Is it installed? "
                                "(Run the installer again and tick it.)")

    def _check_model(self, _addr: int) -> None:
        """19 00 says which radio answered: warn if this window is set up for the other one."""
        found = self.radio.detected_model
        if not found or found is self.model or getattr(self, "_model_warned", False):
            return
        self._model_warned = True
        # the radio controller has already stopped sending: the two radios' commands differ
        # (MAIN/SUB frequency, menu numbers), so this window must not drive that radio
        self.radio.disconnect_radio(f"Wrong window: the radio is an {found.key}")
        self.statusBar().showMessage(f"The radio is an {found.key}: this {self.model.key} window "
                                     "has disconnected", 0)
        if QMessageBox.question(
                self, "Different radio",
                f"The radio that answered is an {found.key}, but this window is set up for the "
                f"{self.model.key}, so it has disconnected without changing anything on the radio."
                f"\n\nOpen IC7760 Control and connect from there?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
            self.open_other_program()
        self._model_warned = False      # ask again on the next connect

    def _level_moved(self, name: str, v: int) -> None:
        if name == "PWR":
            self.pwr_lbl.setText(f"{self.level_to_watts(v):.0f} W")
        self.radio.set_level(name, v)

    def _amp_toggled(self, on: bool) -> None:
        s = self.sliders["PWR"]
        if on:
            self._pwr_before_amp = s.value()
            cap = self.watts_to_level(self.amp_w.value())
            s.setMaximum(cap)                 # also lowers the value -> sent to the radio
            s.setValue(cap)
            self.radio.set_level("PWR", cap)
            self.statusBar().showMessage(f"AMP: radio held at {self.amp_w.value()} W drive", 5000)
        else:
            s.setMaximum(255)
            before = getattr(self, "_pwr_before_amp", None)
            if before is not None:
                s.setValue(before)
        self.settings.setValue("tx/amp_on", on)

    def _amp_watts_changed(self, w: int) -> None:
        self.settings.setValue("tx/amp_watts", w)
        if self.amp_btn.isChecked():
            cap = self.watts_to_level(w)
            s = self.sliders["PWR"]
            s.setMaximum(cap)
            s.setValue(cap)
            self.radio.set_level("PWR", cap)

    # ------------------------------------------------------------ actions
    def set_active_rx(self, rx: int, send: bool = True) -> None:
        """Make MAIN or SUB the operating band. send=False when the radio told us
        (its MAIN/SUB key was pressed), so we only follow it."""
        if rx != getattr(self, "active_rx", rx) and self.radio.transport:
            # for the log: was there receive audio on the band we're leaving? (one LAN audio
            # stream; an empty audio scope usually means a closed squelch or AF/LAN settings)
            log.info("leaving %s: rx audio peak %.3f, mode %s, scope %s",
                     "SUB" if self.active_rx else "MAIN", getattr(self.audio, "rx_peak", 0.0),
                     self.radio.mode[self.active_rx], self.radio.scope_stats)
        self.active_rx = rx
        for i, v in enumerate(self.vfo):
            v.set_active(i == rx)
        if send:
            if rx == SUB and not self.radio.sub_rx:
                self.radio.set_sub_rx(True)     # activating SUB also switches its receiver on
            self.radio.select_receiver(rx)
        self._sync_mode_buttons()
        if hasattr(self, "band_bar"):
            self.band_bar.show_freq(self.radio.freq[rx])
        if not self.model.dual_scope and hasattr(self, "scope_panels"):
            # one scope on the radio: one panel, showing the selected band
            self.scope_panels[MAIN].set_receiver(rx, "MAIN" if rx == MAIN else "SUB",
                                                 ACCENT if rx == MAIN else SUB_ACCENT)
            self.scope[MAIN].set_rx_freq(self.radio.freq[rx])
            self._update_passband(rx)
        if not self.model.cmd29 and hasattr(self, "strips"):
            # IC-9700: receive controls only reach the selected band
            for i, s in enumerate(self.strips):
                s.setEnabled(i == rx)
                s.setToolTip("" if i == rx else
                             f"The {self.model.key} adjusts only the selected band: click this "
                             "receiver's frequency display to select it first")
        if hasattr(self, "memories_panel"):
            self.memories_panel.refresh()      # the active receiver's band's channels
        strip = self.docks.get("SUB receiver" if rx else "MAIN receiver")
        if strip is not None and self.tabifiedDockWidgets(strip):
            strip.raise_()           # side layout: show the active receiver's tab

    def paintEvent(self, e) -> None:
        """The display background (map) spans the whole window; panels are see-through
        except the scopes, which paint their own dark display."""
        p = QPainter(self)
        p.fillRect(self.rect(), WINDOW)
        background().paint(p, QRectF(self.rect()), ACCENT)
        p.end()
        super().paintEvent(e)

    def _toggle_mute(self, rx: int) -> None:
        """MUTE: remember the AF level exactly as it is (0 included) and set AF to 0.
        Unmute: put that remembered level back. If AF is moved while muted - on the
        radio's knob or the app's slider - that level wins and the mute just clears
        (see _on_rx_func), so unmute never overrides the radio's control."""
        if not self.muted[rx]:
            af = self.radio.rx_funcs[rx].get("AF")
            self._saved_af[rx] = af if af is not None else self.strips[rx].ctl["AF"].value()
            self.muted[rx] = True
            self.radio.set_rx(rx, "AF", 0)
        else:
            self.muted[rx] = False
            self.radio.set_rx(rx, "AF", self._saved_af[rx])
        self.vfo[rx].set_muted(self.muted[rx])

    def _on_rx_func(self, rx: int, name: str, value: int) -> None:
        if name == "AF" and value > 0 and self.muted[rx]:
            self.muted[rx] = False          # AF turned up elsewhere: that level stands
            self.vfo[rx].set_muted(False)

    def _toggle_sub_power(self) -> None:
        on = not self.radio.sub_rx
        self.radio.set_sub_rx(on)
        if not on and self.active_rx == SUB:
            self.set_active_rx(MAIN)

    def _on_sub_rx(self, on: bool) -> None:
        self.vfo[SUB].set_rx_on(on)
        _quiet(self.subrx_btn, lambda: self.subrx_btn.setChecked(on))

    def _sync_audio_buttons(self) -> None:
        on = self.docks["Audio scope"].isVisible()
        b = self.audio_bar.scope_btn
        _quiet(b, lambda: b.setChecked(on))

    # ------------------------------------------------------------ digital modes / CAT
    def _digital_settings(self) -> None:
        dlg = DigitalDialog(self.audio, self._cat_port, self)
        if dlg.exec() != DigitalDialog.Accepted:
            return
        enabled, port, rx_to_apps, tx_from_apps = dlg.values()
        self._cat_port = port
        self.settings.setValue("digital/cat_port", port)
        self.audio.set_digital(enabled, rx_to_apps, tx_from_apps)
        if enabled:
            err = self.cat.start(port)
            if err:
                QMessageBox.warning(self, "CAT server", err)
        else:
            self.cat.stop()
        self._update_cat_label()

    def _update_cat_label(self) -> None:
        if not self.cat.running:
            text = "CAT off"
        else:
            n = len(self.cat.clients)
            text = f"CAT :{self.cat.port} · {n} program{'s' if n != 1 else ''}"
        self.audio_bar.cat_lbl.setText(text)

    def _cat_ptt(self, on: bool) -> None:
        """PTT from WSJT-X etc. Honours the TX enable interlock; the transmit audio
        then comes from the digital program, not the microphone."""
        if on and not self.tx_enable.isChecked():
            self.statusBar().showMessage("A CAT program asked to transmit, but TX enable is off", 8000)
            log.warning("CAT PTT refused: TX enable is off")
            return
        self.audio.digital_tx = on
        self.radio.set_ptt(on)

    def _show_diagnostics(self) -> None:
        d = self.docks["Diagnostics"]
        d.show()
        d.raise_()
        d.activateWindow()

    def _sync_mode_buttons(self) -> None:
        rx = self.active_rx
        m = self.radio.mode[rx]
        if m in self.mode_btns:
            self.mode_btns[m].setChecked(True)
        f = self.radio.filter[rx]
        if 1 <= f <= 3:
            self.fil_btns[f - 1].setChecked(True)
        self.data_btn.setChecked(self.radio.data[rx])
        self.data_btn.setEnabled(m in ("LSB", "USB", "AM", "FM"))

    def _start_capture(self) -> None:
        if not self.radio.is_connected:
            self.statusBar().showMessage("Connect to the radio first", 3000)
            return
        # Documents\IC-9700 Control\captures - writable even when installed under Program Files
        from .. import DOCS_FOLDER
        folder = DOCS_FOLDER() / "captures"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"civ-{datetime.now():%Y%m%d-%H%M%S}.txt"
        self.radio.start_capture(str(path), 10)
        self.capture_btn.setEnabled(False)
        self.statusBar().showMessage(f"Capturing radio data for 10 s → {path}", 11000)

    def _capture_done(self, path: str) -> None:
        self.capture_btn.setEnabled(True)
        self.statusBar().showMessage(f"Capture saved: {path}", 15000)

    def _set_step(self, _i) -> None:
        for sc in self.scope:
            sc.tune_step = self.step.currentData()

    def _load_band_memory(self) -> None:
        """Last frequency used on each band; one outside the region's band edges goes
        back to the band's default."""
        plan = bandplan.region().plan
        for name in bandplan.band_names():
            lo, hi, default = plan[name]
            try:
                hz = int(self.settings.value(f"band/{name}", default))
            except (TypeError, ValueError):
                hz = default
            self.band_memory[name] = hz if lo <= hz <= hi else default

    def _region_changed(self, region: int) -> None:
        self._load_band_memory()
        _quiet(self.region_combo, lambda: self.region_combo.setCurrentIndex(self.region_combo.findData(region)))
        self.band_bar.show_freq(self.radio.freq[self.active_rx])
        self.statusBar().showMessage(f"Band plan: {bandplan.REGION_NAMES[region]}", 5000)

    def _goto_band(self, name: str, rx: int | None = None) -> None:
        rx = self.active_rx if rx is None else rx
        cur = self.radio.freq[rx]
        cb = bandplan.band_of(cur)
        if cb:
            self.band_memory[cb] = cur
            self.settings.setValue(f"band/{cb}", cur)
        self.radio.set_freq(rx, self.band_memory[name])
        # SSB convention: LSB below 10 MHz (except 60 m), USB above
        if self.radio.mode[rx] in ("LSB", "USB"):
            want = "LSB" if bandplan.lsb_band(name) else "USB"
            if want != self.radio.mode[rx]:
                self.radio.set_mode(rx, want)

    def _ptt_toggled(self, on: bool) -> None:
        if on and not self.tx_enable.isChecked():
            _quiet(self.ptt, lambda: self.ptt.setChecked(False))
            self.statusBar().showMessage("Tick 'TX enable' first", 3000)
            return
        self.radio.set_ptt(on)

    def _toggle_connection(self) -> None:
        if self._reconnect.isActive():         # user takes over: stop retrying
            self._reconnect.stop()
            self.status_lbl.setText("Not connected")
            return
        if self.radio.is_connected:
            self.radio.disconnect_radio()
            return
        dlg = ConnectDialog(self)
        if dlg.exec() != ConnectDialog.Accepted:
            return
        self._connect_with(dlg)

    def start_demo(self) -> None:
        """Connect to the built-in simulated radio (moving signals, both scopes, decoder test
        signals). Leaves any real radio connection first."""
        if self.radio.is_connected:
            if self.radio.transport and self.radio.transport.name == "simulator":
                return
            if QMessageBox.question(self, "Demo mode",
                                    "Disconnect from the radio and start demo mode?") != QMessageBox.Yes:
                return
            self.radio.disconnect_radio()
        self._reconnect.stop()
        from ..simulator import SimulatorTransport
        t = SimulatorTransport()
        self.radio.connect_radio(t, t.addr)

    def try_autoconnect(self) -> None:
        """Startup: connect with the saved settings if 'connect automatically' is on."""
        dlg = ConnectDialog(self)
        if dlg.can_autoconnect():
            self._connect_with(dlg)

    def _connect_with(self, dlg: ConnectDialog) -> None:
        self.status_lbl.setText("Connecting…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            self.radio.connect_radio(dlg.build_transport(), dlg.radio_addr())
        except Exception as e:
            self.status_lbl.setText("Not connected")
            QMessageBox.warning(self, "Connection failed", str(e))
        finally:
            QApplication.restoreOverrideCursor()

    # ------------------------------------------------------------ radio events
    def _on_connected(self, desc: str) -> None:
        demo = bool(self.radio.transport and self.radio.transport.name == "simulator")
        self._was_demo = demo
        self._reconnect.stop()
        self._model_warned = False
        self.set_active_rx(self.radio.selected, send=False)
        self.status_lbl.setText(f"DEMO MODE - simulated radio, nothing is sent to a real {self.model.key}"
                                if demo else f"Connected: {desc}")
        self.conn_btn.setText("Disconnect")
        self.demo_btn.setEnabled(not demo)
        self.clock.set_demo(demo)
        self.setWindowTitle(f"{self.model.app_name} - DEMO" if demo else self.model.app_name)
        if self.settings.value("tx/amp_on", False) in (True, "true") and not self.amp_btn.isChecked():
            self.amp_btn.setChecked(True)     # amplifier mode was on last time: re-apply the limit

    def _try_reconnect(self) -> None:
        """The link to the radio was lost: connect again with the saved settings, quietly,
        retrying less often each time (10 s, 20 s ... every 60 s) until it works."""
        if self.radio.is_connected:
            return
        dlg = ConnectDialog(self)
        if dlg.kind.currentIndex() == 3 and not dlg.lan_pass.text():
            self.status_lbl.setText("Connection lost - press Connect… (no saved password)")
            return
        self._reconnect_n += 1
        self.status_lbl.setText(f"Reconnecting (attempt {self._reconnect_n})…")
        QApplication.processEvents()
        try:
            self.radio.connect_radio(dlg.build_transport(), dlg.radio_addr())
        except Exception as e:
            wait = min(60, 10 * (self._reconnect_n + 1))
            log.warning("reconnect attempt %d failed: %s", self._reconnect_n, e)
            self.status_lbl.setText(f"Connection lost - retrying in {wait} s ({e})")
            self._reconnect.start(wait * 1000)

    def _on_disconnected(self, reason: str) -> None:
        self.status_lbl.setText(reason)
        if self.radio.lost and not self._was_demo:
            log.info("connection lost (%s): reconnecting in 10 s", reason)
            self.status_lbl.setText(f"{reason} - reconnecting in 10 s")
            self._reconnect_n = 0
            self._reconnect.start(10_000)
        self.conn_btn.setText("Connect…")
        self.demo_btn.setEnabled(True)
        self.clock.set_demo(False)
        self.setWindowTitle(self.model.app_name)
        self._on_tx(False)

    def _on_freq(self, rx: int, hz: int) -> None:
        if rx in (0, 1):
            self.vfo[rx].set_freq(hz)
            if rx == self.active_rx:
                self.band_bar.show_freq(hz)
            if self._scope_view(rx) is not None:
                self._scope_view(rx).set_rx_freq(hz)
            self.meters["S" if rx == MAIN else "S-SUB"].freq_hz = hz   # S9 reference: 30 MHz up differs

    def _on_level(self, name: str, value: int) -> None:
        s = self.sliders.get(name)
        if name == "PWR" and self.amp_btn.isChecked():
            cap = self.watts_to_level(self.amp_w.value())
            if value > cap:
                # power raised on the radio itself while driving the amplifier: hold the limit
                self.radio.set_level("PWR", cap)
                self.statusBar().showMessage(
                    f"AMP is on: radio power held at {self.amp_w.value()} W to protect the amplifier", 6000)
                value = cap
        if s and not s.isSliderDown():
            _quiet(s, lambda: s.setValue(value))
        if name == "PWR":
            self.pwr_lbl.setText(f"{self.level_to_watts(value):.0f} W")

    def _on_meter(self, name: str, raw: int) -> None:
        m = self.meters.get(name)
        if m is not None and not getattr(m, "tx_power", False):   # S reading left over from receive
            m.set_raw(raw)
        if name == "Po":
            # the transmitting receiver's S-meter shows TX power while transmitting
            s = self.meters.get("S" if self.active_rx == MAIN else "S-SUB")
            if s is not None and getattr(s, "tx_power", False):
                s.set_raw(raw)

    def _on_tx(self, on: bool) -> None:
        self.vfo[self.active_rx].set_tx(on)
        self.vfo[1 - self.active_rx].set_tx(False)
        _quiet(self.ptt, lambda: self.ptt.setChecked(on))
        for rx, name in ((MAIN, "S"), (SUB, "S-SUB")):
            if name in self.meters:
                show_tx_power(self.meters[name], on and rx == self.active_rx)

    def _on_mode(self, rx: int, mode: str, filt: int, data: bool) -> None:
        if rx not in (0, 1):
            return
        self.vfo[rx].set_mode(f"{mode}-D" if data else mode, filt)
        self._update_passband(rx)
        if rx == self.active_rx:
            self._sync_mode_buttons()

    def _on_width(self, rx: int, _hz: int) -> None:
        self._update_passband(rx)

    def _update_passband(self, rx: int) -> None:
        r = self.radio
        width = r.width[rx] or default_width(r.mode[rx], r.filter[rx])
        if r.mode[rx] == "FM":
            width = default_width("FM", r.filter[rx])
        view = self._scope_view(rx)
        if view is not None:
            view.set_passband(*passband(r.mode[rx], width))

    def _scope_view(self, rx: int):
        """The spectrum showing this receiver, or None (one-scope radio, other band selected)."""
        if rx not in (MAIN, SUB):
            return None
        if self.model.dual_scope:
            return self.scope[rx]
        p = self.scope_panels[MAIN]
        return p.view if p.rx == rx else None

    def _on_rit(self, name: str, value: int) -> None:
        if name == "RIT":
            _quiet(self.rit_btn, lambda: self.rit_btn.setChecked(bool(value)))
        elif name == "DTX":
            _quiet(self.dtx_btn, lambda: self.dtx_btn.setChecked(bool(value)))
        elif name == "OFFSET":
            _quiet(self.rit_hz, lambda: self.rit_hz.setValue(value))

    def closeEvent(self, e) -> None:
        self._save_layout()
        if self.radio.tx:
            self.radio.set_ptt(False)
        self.radio.disconnect_radio()
        super().closeEvent(e)
