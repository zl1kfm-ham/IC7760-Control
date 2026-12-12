# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""RadioController: owns a transport, polls the radio, decodes CI-V into Qt signals."""
from __future__ import annotations

import logging
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from . import civ, models, radio_memory
from .scheduler import PRIO_POLL, PRIO_PTT, PRIO_READ, PRIO_SET, CivScheduler, Command
from .transports import Transport

MAIN, SUB = 0, 1
log = logging.getLogger("icomctl.radio")

NO_REPLY_LIMIT = 15.0   # seconds without any frame from the radio before reconnecting

METER_NAMES = {
    civ.MTR_S: "S", civ.MTR_PO: "Po", civ.MTR_SWR: "SWR", civ.MTR_ALC: "ALC",
    civ.MTR_COMP: "COMP", civ.MTR_VD: "Vd", civ.MTR_ID: "Id",
}
# Transmit-side levels: one setting for the whole radio
LEVEL_NAMES = {civ.LVL_RFPOWER: "PWR", civ.LVL_MICGAIN: "MIC"}
LEVEL_CODES = {v: k for k, v in LEVEL_NAMES.items()}

# Receive functions that exist separately for MAIN and SUB; sent as 29 <rx> <cmd> [sub] <data>.
# kind: "level" = 2-byte BCD 0-255, "func" = 1 raw byte, "bcd1" = 1-byte BCD.
RX_FUNCS: dict[str, tuple[str, int, int | None]] = {
    "AF": ("level", civ.CMD_LEVEL, civ.LVL_AF),
    "RF": ("level", civ.CMD_LEVEL, civ.LVL_RF),
    "SQL": ("level", civ.CMD_LEVEL, civ.LVL_SQL),
    "NR_LVL": ("level", civ.CMD_LEVEL, civ.LVL_NR),
    "NB_LVL": ("level", civ.CMD_LEVEL, civ.LVL_NB),
    "PBT_IN": ("level", civ.CMD_LEVEL, civ.LVL_PBT_IN),
    "PBT_OUT": ("level", civ.CMD_LEVEL, civ.LVL_PBT_OUT),
    "NOTCH_POS": ("level", civ.CMD_LEVEL, civ.LVL_NOTCH_POS),
    "PREAMP": ("func", civ.CMD_FUNC, civ.FN_PREAMP),
    "AGC": ("func", civ.CMD_FUNC, civ.FN_AGC),
    "NB": ("func", civ.CMD_FUNC, civ.FN_NB),
    "NR": ("func", civ.CMD_FUNC, civ.FN_NR),
    "ANF": ("func", civ.CMD_FUNC, civ.FN_ANF),
    "MNF": ("func", civ.CMD_FUNC, civ.FN_MNF),
    "ATT": ("bcd1", civ.CMD_ATT, None),
    "WIDTH": ("bcd1", civ.CMD_EXT, civ.EXT_FILTER_WIDTH),
}
RX_FUNC_BY_CODE = {(cmd, sub): name for name, (_k, cmd, sub) in RX_FUNCS.items()}

# Functions that apply to the whole radio (transmit side, keyer, ATU, lock).
GLOBAL_FUNCS: dict[str, tuple[str, int, int]] = {
    "ATU": ("func", civ.CMD_TX, 0x01),          # 1C 01: 00 off, 01 on, 02 start tune
    "VOX": ("func", civ.CMD_FUNC, 0x46),
    "VOX_GAIN": ("level", civ.CMD_LEVEL, 0x16),
    "COMP": ("func", civ.CMD_FUNC, 0x44),       # speech compressor
    "COMP_LVL": ("level", civ.CMD_LEVEL, 0x0E),
    "MON": ("func", civ.CMD_FUNC, 0x45),        # transmit monitor
    "MON_LVL": ("level", civ.CMD_LEVEL, 0x15),
    "BKIN": ("func", civ.CMD_FUNC, 0x47),       # 00 off, 01 semi, 02 full
    "KEY_SPEED": ("level", civ.CMD_LEVEL, 0x0C),
    "CW_PITCH": ("level", civ.CMD_LEVEL, 0x09),
    "LOCK": ("func", civ.CMD_FUNC, 0x50),       # dial lock
}
GLOBAL_BY_CODE = {(cmd, sub): name for name, (_k, cmd, sub) in GLOBAL_FUNCS.items()}


def _encode_value(kind: str, value: int) -> bytes:
    if kind == "level":
        return civ.int_to_bcd_be(max(0, min(255, value)), 2)
    if kind == "bcd1":
        return civ.int_to_bcd_be(max(0, min(99, value)), 1)
    return bytes([value & 0xFF])


def _decode_value(kind: str, data: bytes) -> int | None:
    if not data:
        return None
    if kind == "level":
        return civ.bcd_be_to_int(data[:2]) if len(data) >= 2 else None
    if kind == "bcd1":
        return civ.bcd_be_to_int(data[:1])
    return data[0]


class RadioController(QObject):
    connected = Signal(str)
    disconnected = Signal(str)
    freqChanged = Signal(int, int)            # receiver, Hz
    modeChanged = Signal(int, str, int, bool)  # receiver, mode name, filter 1-3, data mode
    rxFuncChanged = Signal(int, str, int)     # receiver, RX_FUNCS name, value
    funcChanged = Signal(str, int)            # GLOBAL_FUNCS name, value
    filterWidthChanged = Signal(int, int)     # receiver, passband width Hz
    ritChanged = Signal(str, int)             # "RIT" on/off, "DTX" on/off, "OFFSET" Hz
    scopeSettingChanged = Signal(int, str, object)  # receiver, "mode"/"span"/"ref"/"speed"/"hold", value
    meterChanged = Signal(str, int)           # name, raw 0-255
    levelChanged = Signal(str, int)           # name, raw 0-255
    txChanged = Signal(bool)
    splitChanged = Signal(bool)
    scopeFrame = Signal(int, int, int, object)  # receiver, low Hz, high Hz, np.ndarray[uint8]
    log = Signal(str)
    selectedChanged = Signal(int)             # radio's MAIN/SUB operating band changed
    subRxChanged = Signal(bool)               # SUB receiver (dual watch) on/off
    addressDetected = Signal(int)
    captureFinished = Signal(str)             # path

    audioFrame = Signal(object, int)          # receive audio: np.float32 samples, sample rate
    dataOffModChanged = Signal(int)           # DATA OFF MOD value read from the radio
    dataModChanged = Signal(int)              # DATA MOD value read from the radio
    memoryChannel = Signal(object)            # radio_memory.RadioMemory read from the radio (1A 00)
    memModeChanged = Signal(int, bool, int)   # rx, memory mode?, channel (0 = not known)
    memoryFailed = Signal(int, int, str)      # bank, channel, why: a 1A 00 read/write refused or lost
    scanChanged = Signal(int, str)            # rx, "" (stopped) or the scan running
    scopeStatus = Signal(int, str)            # rx, "" or a reason the scope has no sweep
    aboutToDisconnect = Signal()              # last chance to queue "put it back" commands

    _rx_bytes = Signal(bytes)                 # thread -> Qt marshalling
    _rx_error = Signal(str)
    _rx_audio = Signal(object, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.transport: Transport | None = None
        self.model = models.current()
        self.radio_addr = self.model.civ_addr
        self.detected_model: models.RadioModel | None = None   # what 19 00 says is connected
        self.ctrl_addr = civ.DEFAULT_CONTROLLER_ADDR
        self.parser = civ.FrameParser()
        self.freq = [0, 0]
        self.mode = ["", ""]
        self.filter = [1, 1]
        self.data = [False, False]
        self.width = [0, 0]
        self.rx_funcs: list[dict[str, int]] = [{}, {}]
        self.tx = False
        self.selected = MAIN
        self.sub_rx = True
        self._scope_buf: dict[int, dict] = {}
        self._scope_len: dict[int, int] = {}
        self.scope_center: dict[int, bool] = {}   # receiver -> last sweep was centre mode
        self.scope_stats = {"ok": 0, "dropped": 0, "bad": 0, "resized": 0}
        self.capture_file = None
        self.capture_until = 0.0
        self._tick = 0
        self.sched = CivScheduler(self._write_cmd)
        self.sched.on_problem = self._on_problem
        self._rx_meters_ok = True         # per-receiver S-meter reads (29 xx 15 02) accepted?
        self._rx_meter_fails = 0
        self.func_values: dict[str, int] = {}
        # latest readings, for anything that asks (CAT server, etc.)
        self.meter_values: dict[str, int] = {}
        self.level_values: dict[str, int] = {}
        self.split = False
        self.meterChanged.connect(self.meter_values.__setitem__)
        self.levelChanged.connect(self.level_values.__setitem__)
        self.splitChanged.connect(lambda on: setattr(self, "split", on))
        self._problem_counts: dict[bytes, int] = {}
        # reads the radio keeps refusing (NG) in the current mode, e.g. filter width or twin
        # PBT in FM on the IC-9700: after 3 refusals they are not polled again until the mode
        # or the selected band changes
        self._refused: dict[tuple, int] = {}
        self._radio_sel = MAIN
        self._sel_pending = 0       # IC-9700: our MAIN/SUB switches queued but not yet sent
        self._other_synced = False  # IC-9700: unselected band read once after connecting
        self.mem_mode = [False, False]          # VFO / memory mode per band, as set from here
        self.mem_channel = [0, 0]
        self.mem_cache: dict = {}               # (bank, channel) -> RadioMemory read from the radio
        self._recall_check: list = [None, None]  # frequency before a memory recall, for the log
        self.scanning = ["", ""]                 # the scan running per band, as started here
        self.delta_span = 0xA2
        self.scan_resume = True
        self._scope_oor = [False, False]
        self._band_conflicts = 0
        self.halted = False   # connected to a different model than this window's: send nothing
        self.lost = False     # the link died (not a user disconnect): the window reconnects
        self._last_reply = 0.0
        self.log.connect(lambda m: log.info("%s", m))

        self._poll = QTimer(self)
        self._poll.setInterval(100)
        self._poll.timeout.connect(self._poll_once)
        self._pump_timer = QTimer(self)      # catches reply timeouts between polls
        self._pump_timer.setInterval(25)
        self._pump_timer.timeout.connect(self.sched.pump)
        self._rx_bytes.connect(self._on_bytes)
        self._rx_error.connect(self._on_error)
        self._rx_audio.connect(self.audioFrame)

    # ------------------------------------------------------------ connection
    def connect_radio(self, transport: Transport, radio_addr: int) -> None:
        self.disconnect_radio()
        self.radio_addr = radio_addr
        self.parser = civ.FrameParser()
        self.sched.clear()
        self.detected_model = None
        # without command 29 there is one S-meter: the selected receiver's
        self._rx_meters_ok = self.model.cmd29
        self._rx_meter_fails = 0
        self._refused.clear()
        self._radio_sel = self.selected   # MAIN/SUB as the radio has it (vs. what we asked for)
        self._sel_pending = 0
        self._other_synced = False
        self.mem_cache.clear()
        self._scope_oor = [False, False]
        self.halted = False
        if not self.model.sub_onoff:
            self.sub_rx = True             # IC-9700: MAIN and SUB bands are always both on
        transport.on_data = self._rx_bytes.emit
        transport.on_error = self._rx_error.emit
        transport.on_audio = self._rx_audio.emit
        transport.open()
        self.lost = False
        self._last_reply = time.monotonic()
        self.transport = transport
        # Ask "who is there" on the broadcast address; the reply carries the radio's real CI-V address
        transport.write(civ.encode(0x00, civ.CMD_READ_ID, 0x00, ctrl=self.ctrl_addr))
        self._start_scope()
        self.read_scope_settings()
        self._poll.start()
        self._pump_timer.start()
        log.info("connected via %s, CI-V address %02Xh", transport.name, radio_addr)
        self.connected.emit(f"{transport.name} @ CI-V {radio_addr:02X}h")

    def disconnect_radio(self, reason: str = "Disconnected") -> None:
        self._poll.stop()
        self._pump_timer.stop()
        self.stop_capture()
        if self.transport:
            self.aboutToDisconnect.emit()
            # send queued settings now (e.g. restoring AF and DATA OFF MOD) - no waiting for replies
            for c in self.sched.drain_sets():
                try:
                    self._write_cmd(c)
                except Exception:
                    pass
        self.sched.clear()
        if self.transport:
            try:   # sent directly: the queue is about to go away
                self.transport.write(civ.encode(self.radio_addr, civ.CMD_SCOPE, civ.SCOPE_OUTPUT, 0x00,
                                                ctrl=self.ctrl_addr))
            except Exception:
                pass
            self.transport.close()
            self.transport = None
            log.info("disconnected: %s; scheduler %s; scope %s", reason, self.sched.stats, self.scope_stats)
            self.disconnected.emit(reason)

    @property
    def is_connected(self) -> bool:
        return self.transport is not None

    def _on_error(self, msg: str) -> None:
        self.lost = True
        self.log.emit(msg)
        self.disconnect_radio(msg)

    def _on_problem(self, what: str, c: Command) -> None:
        if (self._rx_meters_ok and c.cmd == civ.CMD_RX and len(c.payload) >= 2
                and c.payload[1] == civ.CMD_METER):
            self._rx_meter_fails += 1
            if self._rx_meter_fails >= 3:
                self._rx_meters_ok = False
                log.warning("radio won't read S-meters per receiver; using one S-meter "
                            "for the selected receiver")
                self.log.emit("This radio reads one S-meter (the selected receiver)")
        if isinstance(c.key, tuple) and c.key[:1] in (("rmem",), ("rmem-w",)):
            self.memoryFailed.emit(c.key[1], c.key[2], what)   # NG or no answer
        if what.startswith("rejected"):
            if c.is_read:
                k = (c.cmd, c.payload)
                self._refused[k] = self._refused.get(k, 0) + 1
            else:
                # only commands the user sent are worth a status message; refused
                # background reads are logged and then no longer polled
                self.log.emit("Radio rejected a command (NG)")
        self._log_problem(what, c)

    # -- global (not per-receiver) functions: ATU, VOX, compressor, monitor, break-in, keyer...
    def set_func(self, name: str, value: int) -> None:
        kind, cmd, sub = GLOBAL_FUNCS[name]
        self.send(cmd, sub, _encode_value(kind, value), key=("g", name))
        if name != "ATU" or value != 2:          # TUNE is an action, not a state
            self.func_values[name] = value
            self.funcChanged.emit(name, value)

    def read_func(self, name: str, prio: int = PRIO_POLL) -> None:
        _kind, cmd, sub = GLOBAL_FUNCS[name]
        self.read(cmd, sub, key=("g", name), prio=prio)

    def _log_problem(self, what: str, c: Command) -> None:
        """Log commands the radio refuses or ignores (first 3 of each, then every 50th)."""
        frame = civ.encode(self.radio_addr, c.cmd, *c.payload, ctrl=self.ctrl_addr)
        sig = frame[4:8]   # command + first bytes identifies "the same" command
        n = self._problem_counts.get(sig, 0) + 1
        self._problem_counts[sig] = n
        if n <= 3 or n % 50 == 0:
            log.warning("%s: %s (x%d)", what, frame.hex(" "), n)

    # ------------------------------------------------------------ sending
    def _write_cmd(self, c: Command) -> None:
        if not self.transport:
            return
        payload = c.payload
        if c.cmd == civ.CMD_VFO and payload and payload[0] in (0xD0, 0xD1):
            self._radio_sel = payload[0] - 0xD0       # the band the radio has selected from now on
            if self.model.sel_unsel and self._sel_pending:
                self._sel_pending -= 1
        elif (self.model.sel_unsel and isinstance(c.key, tuple) and len(c.key) == 2
              and c.key[0] in ("freq", "mode", "data", "vfomem", "memch", "scan") and c.key[1] != self._radio_sel):
            # IC-9700: 03-06 and 1A 06 act on the selected band. The band was selected first
            # (see _select_for_change); if it somehow isn't, don't touch the wrong band.
            log.warning("not sent: %s for the unselected band", c.key[0])
            c.done = True
            self.sched.in_flight = None
            return
        self.transport.write(civ.encode(self.radio_addr, c.cmd, *payload, ctrl=self.ctrl_addr))

    def send(self, cmd: int, *payload, key=None, prio: int = PRIO_SET) -> None:
        """Queue a set command (see scheduler.py for ordering/coalescing rules)."""
        if not self.transport or self.halted:
            return
        self.sched.submit_set(cmd, *payload, key=key, prio=prio)
        self.sched.pump()

    def read(self, cmd: int, *payload, key=None, prio: int = PRIO_POLL) -> None:
        if not self.transport or self.halted or self._refused.get((cmd, payload), 0) >= 3:
            return
        self.sched.submit_read(cmd, *payload, key=key, prio=prio)

    def set_freq(self, rx: int, hz: int) -> None:
        hz = self.model.clamp_freq(int(hz))
        if self.scanning[rx]:
            self.stop_scan(rx)          # tuning by hand ends a scan, as on the radio
        if self.model.sel_unsel:
            # IC-9700: select the band, then 05 sets the selected band's frequency
            b = self._band_index(hz)
            if b is not None and b == self._band_index(self.freq[1 - rx]):
                # MAIN and SUB can't share a band: say so, change nothing (M<>S swaps them)
                name = self.model.band_names[b] if b < len(self.model.band_names) else "that band"
                msg = (f"{'MAIN' if rx else 'SUB'} is on {name}: the IC-9700 can't have MAIN and "
                       f"SUB on the same band. Use M⇄S to swap them.")
                log.info("%s", msg)
                self.log.emit(msg)
                self.freqChanged.emit(rx, self.freq[rx])      # put the display back
                return
            self._select_for_change(rx)
            self.send(civ.CMD_SET_FREQ, civ.freq_to_bcd(hz), key=("freq", rx))
        else:
            self.send(civ.CMD_SEL_FREQ, rx, civ.freq_to_bcd(hz), key=("freq", rx))
        self.freq[rx] = hz
        self.freqChanged.emit(rx, hz)

    def set_mode(self, rx: int, mode: str, filt: int | None = None, data: bool | None = None) -> None:
        """Mode, DATA flag and filter go in one 26 frame: writing them separately can clear DATA."""
        code = civ.MODE_CODES[mode]
        self._select_for_change(rx)
        f = filt or self.filter[rx]
        d = self.data[rx] if data is None else data
        if mode not in ("LSB", "USB", "AM", "FM"):
            d = False                       # DATA only exists for SSB/AM/FM
        if self.model.sel_unsel:
            # IC-9700: 06 mode + filter, then 1A 06 DATA + filter, on the selected band
            self.send(civ.CMD_SET_MODE, code, f, key=("mode", rx))
            if mode in ("LSB", "USB", "AM", "FM"):
                self.send(civ.CMD_EXT, 0x06, 0x01 if d else 0x00, f if d else 0x00, key=("data", rx))
        else:
            self.send(civ.CMD_SEL_MODE, rx, code, 0x01 if d else 0x00, f, key=("mode", rx))
        self.mode[rx], self.filter[rx], self.data[rx] = mode, f, d
        self.modeChanged.emit(rx, mode, f, d)
        self.read_rx(rx, "WIDTH", prio=PRIO_READ)   # width depends on mode + FIL

    # -- per-receiver functions (29 prefix) --
    # Radios without command 29 (IC-9700) apply these to the selected band only, so the
    # other receiver's controls send nothing until that receiver is selected.
    def can_set_rx(self, rx: int) -> bool:
        return self.model.cmd29 or rx == self.selected

    def set_rx(self, rx: int, name: str, value: int) -> None:
        kind, cmd, sub = RX_FUNCS[name]
        if self.model.cmd29:
            head = (rx, cmd) if sub is None else (rx, cmd, sub)
            self.send(civ.CMD_RX, *head, _encode_value(kind, value), key=("rx", rx, name))
        elif rx == self.selected:
            head = (cmd,) if sub is None else (cmd, sub)
            self.send(*head, _encode_value(kind, value), key=("rx", rx, name))
        else:
            return                       # not the selected band: the radio can't set it
        self.rx_funcs[rx][name] = value
        self.rxFuncChanged.emit(rx, name, value)     # keep every control showing it in step
        if name == "WIDTH":
            hz = civ.filter_width_hz(self.mode[rx], value)
            if hz:
                self.width[rx] = hz
                self.filterWidthChanged.emit(rx, hz)

    def read_rx(self, rx: int, name: str, prio: int = PRIO_POLL) -> None:
        _kind, cmd, sub = RX_FUNCS[name]
        if self.model.cmd29:
            head = (rx, cmd) if sub is None else (rx, cmd, sub)
            self.read(civ.CMD_RX, *head, key=("rx", rx, name), prio=prio)
        elif rx == self.selected:
            head = (cmd,) if sub is None else (cmd, sub)
            self.read(*head, key=("rx", rx, name), prio=prio)

    def set_width_hz(self, rx: int, hz: int) -> None:
        self.set_rx(rx, "WIDTH", civ.filter_width_index(self.mode[rx], hz))

    # -- transmit audio source: DATA OFF MOD menu item (IC-7760 1A 05 01 29, IC-9700 01 15);
    #    the values (MIC/USB/LAN) differ per model too, see models.py --
    def read_data_off_mod(self) -> None:
        self.read(civ.CMD_EXT, 0x05, self.model.menu_data_off_mod, key="data-off-mod", prio=PRIO_READ)

    def set_data_off_mod(self, value: int) -> None:
        self.send(civ.CMD_EXT, 0x05, self.model.menu_data_off_mod, value, key="data-off-mod")
        log.info("DATA OFF MOD -> %02X", value)

    # DATA MOD (IC-7760 01 30, IC-9700 01 16): the audio input used in data modes (USB-D etc.)
    def read_data_mod(self) -> None:
        self.read(civ.CMD_EXT, 0x05, self.model.menu_data_mod, key="data-mod", prio=PRIO_READ)

    def set_data_mod(self, value: int) -> None:
        self.send(civ.CMD_EXT, 0x05, self.model.menu_data_mod, value, key="data-mod")
        log.info("DATA MOD -> %02X", value)

    # -- RIT / delta-TX (act on the selected receiver) --
    def set_rit(self, on: bool) -> None:
        self.send(civ.CMD_RIT, 0x01, 0x01 if on else 0x00, key="rit-on")

    def set_dtx(self, on: bool) -> None:
        self.send(civ.CMD_RIT, 0x02, 0x01 if on else 0x00, key="dtx-on")

    def set_rit_offset(self, hz: int) -> None:
        hz = max(-self.model.rit_max, min(self.model.rit_max, int(hz)))
        self.send(civ.CMD_RIT, 0x00, civ.freq_to_bcd(abs(hz), 2), 0x01 if hz < 0 else 0x00, key="rit-hz")

    # -- scope --
    def set_scope(self, rx: int, name: str, value) -> None:
        if name == "mode":
            self.send(civ.CMD_SCOPE, civ.SCOPE_MODE, rx, int(value), key=("scope", rx, name))
        elif name == "speed":
            self.send(civ.CMD_SCOPE, civ.SCOPE_SPEED, rx, int(value), key=("scope", rx, name))
        elif name == "hold":
            self.send(civ.CMD_SCOPE, civ.SCOPE_HOLD, rx, 0x01 if value else 0x00, key=("scope", rx, name))
        elif name == "ref":
            self.send(civ.CMD_SCOPE, civ.SCOPE_REF, rx, civ.scope_ref_bytes(float(value)), key=("scope", rx, name))
        elif name == "edge":
            self.send(civ.CMD_SCOPE, civ.SCOPE_EDGE, rx, civ.int_to_bcd_be(int(value), 1), key=("scope", rx, name))
        elif name == "span":
            self.set_scope_span(rx, int(value))

    def _start_scope(self) -> None:
        """Scope on, waveform data out over CI-V, and DUAL scope: the IC-7760 only streams
        the scope(s) it is showing, so in single-scope mode SUB never sends a sweep."""
        self.send(civ.CMD_SCOPE, civ.SCOPE_ONOFF, 0x01)
        self.send(civ.CMD_SCOPE, civ.SCOPE_OUTPUT, 0x01)
        if self.model.dual_scope:
            self.set_scope_dual(True)
        else:
            self._scope_follow(self.selected)

    def set_scope_dual(self, on: bool) -> None:
        if self.model.dual_scope:
            self.send(civ.CMD_SCOPE, civ.SCOPE_SINGLE_DUAL, 0x01 if on else 0x00, key="scope-dual")

    def _scope_follow(self, rx: int) -> None:
        """Single-scope radios (IC-9700): 27 12 shows the scope of the selected band."""
        self.send(civ.CMD_SCOPE, civ.SCOPE_MAINSUB, rx, key="scope-mainsub")

    def read_scope_settings(self) -> None:
        for rx in (MAIN, SUB):
            for sub in (civ.SCOPE_MODE, civ.SCOPE_SPAN, civ.SCOPE_REF, civ.SCOPE_SPEED, civ.SCOPE_HOLD):
                self.read(civ.CMD_SCOPE, sub, rx, key=("scope-read", rx, sub), prio=PRIO_READ)

    def select_receiver(self, rx: int) -> None:
        """Make MAIN (07 D0) or SUB (07 D1) the operating band; read back with 07 D2."""
        self.selected = rx
        if not self.model.cmd29:
            self._refused.clear()         # plain reads now reach the other band, in its own mode
        if self.model.sel_unsel:
            # never merged with another queued switch: each frequency/mode change queued
            # after a switch must stay behind it (see _write_cmd)
            if self.transport and not self.halted:
                self._sel_pending += 1
            self.send(civ.CMD_VFO, 0xD0 + rx)
        else:
            self.send(civ.CMD_VFO, 0xD0 + rx, key="vfo-select")
        if not self.model.dual_scope:
            self._scope_follow(rx)
        self.read(civ.CMD_VFO, 0xD2, key="vfo-select", prio=PRIO_READ)
        log.info("select %s (scope so far: %s)", "SUB" if rx else "MAIN", self.scope_stats)

    def set_sub_rx(self, on: bool) -> None:
        """SUB receiver on/off (dual watch): 07 C1 on, 07 C0 off, read with 07 C2."""
        if not self.model.sub_onoff:      # IC-9700: SUB band is always on
            self.sub_rx = True
            self.subRxChanged.emit(True)
            return
        self.send(civ.CMD_VFO, 0xC1 if on else 0xC0, key="sub-rx")
        if on:
            self.set_scope_dual(True)     # so the SUB scope streams too
        self.read(civ.CMD_VFO, 0xC2, key="sub-rx", prio=PRIO_READ)
        self.sub_rx = on
        self.subRxChanged.emit(on)
        log.info("SUB receiver %s", "on" if on else "off")

    # -- the radio's own memory channels (1A 00), for programming them from the PC
    def read_memory_channel(self, bank: int, channel: int, prio: int = PRIO_POLL) -> None:
        """Read one channel; the answer arrives as memoryChannel. Bulk reads go in with the
        background polling so the display keeps updating."""
        # as separate ints, so the scheduler matches the reply on its 00 sub-command
        self.read(civ.CMD_EXT, *radio_memory.read_payload(bank, channel), key=("rmem", bank, channel),
                  prio=prio)

    def memory_bank(self, rx: int) -> int | None:
        """The memory bank (1 = 2 m, 2 = 70 cm, 3 = 23 cm) of the band this receiver is on."""
        return radio_memory.band_of(self.freq[rx])

    def set_vfo_mode(self, rx: int) -> None:
        """07: VFO mode on this receiver's band (selected first)."""
        if self.scanning[rx]:
            self.stop_scan(rx)
        self._select_for_change(rx)
        self.send(civ.CMD_VFO, key=("vfomem", rx))
        self.mem_mode[rx] = False
        self.memModeChanged.emit(rx, False, self.mem_channel[rx])
        log.info("%s: VFO mode", "SUB" if rx else "MAIN")
        self._read_selected_band(rx, prio=PRIO_READ)

    def set_memory_channel(self, rx: int, channel: int | None = None) -> None:
        """08 [channel]: memory mode on this receiver's band, on a channel if given
        (channels 1-99 of the band the receiver is on)."""
        if self.scanning[rx]:
            self.stop_scan(rx)
        self._select_for_change(rx)
        if channel:
            # 08 <ch> only picks the channel (the radio accepted it and stayed in VFO mode,
            # log 2026-12-11); a bare 08 then switches to memory mode. Separate keys, so the
            # second doesn't replace the first in the queue.
            self.send(civ.CMD_MEM, civ.int_to_bcd_be(channel, 2), key=("memch", rx))
            self.mem_channel[rx] = channel
        self.send(civ.CMD_MEM, key=("vfomem", rx))
        self._recall_check[rx] = self.freq[rx]
        self._recall_reads = [0, 0]
        self.mem_mode[rx] = True
        self.memModeChanged.emit(rx, True, self.mem_channel[rx])
        log.info("%s: memory mode%s", "SUB" if rx else "MAIN", f", channel {channel}" if channel else "")
        self._read_selected_band(rx, prio=PRIO_READ)

    # -- scanning (CI-V 0E), on the selected band. Programmed and ΔF scans run in VFO mode,
    #    memory and select-memory scans in memory mode: the mode is switched first.
    SCANS = {
        "prog": ("Programmed scan", False, 0x01),     # between the band's scan edges (1A/1B...)
        "fine": ("Fine programmed scan", False, 0x12),
        "delta": ("ΔF scan", False, 0x03),            # around the VFO frequency, ±span
        "mem": ("Memory scan", True, 0x01),
        "sel": ("Select memory scan", True, 0x23),    # only channels marked SEL
    }
    DELTA_SPANS = {0xA1: "±5 kHz", 0xA2: "±10 kHz", 0xA3: "±20 kHz", 0xA4: "±50 kHz",
                   0xA5: "±100 kHz", 0xA6: "±500 kHz", 0xA7: "±1 MHz"}

    def start_scan(self, rx: int, kind: str) -> None:
        name, in_mem, sub = self.SCANS[kind]
        self._select_for_change(rx)
        if in_mem and not self.mem_mode[rx]:
            self.send(civ.CMD_MEM, key=("vfomem", rx))
            self.mem_mode[rx] = True
            self.memModeChanged.emit(rx, True, self.mem_channel[rx])
        elif not in_mem and self.mem_mode[rx]:
            self.send(civ.CMD_VFO, key=("vfomem", rx))
            self.mem_mode[rx] = False
            self.memModeChanged.emit(rx, False, self.mem_channel[rx])
        self.send(civ.CMD_SCAN, sub, key=("scan", rx))
        self.scanning[rx] = name
        self.scanChanged.emit(rx, name)
        log.info("%s: %s", "SUB" if rx else "MAIN", name)

    def stop_scan(self, rx: int) -> None:
        self._select_for_change(rx)
        self.send(civ.CMD_SCAN, 0x00, key=("scan", rx))
        if self.scanning[rx]:
            log.info("%s: scan stopped", "SUB" if rx else "MAIN")
        self.scanning[rx] = ""
        self.scanChanged.emit(rx, "")
        self._read_selected_band(rx, prio=PRIO_READ)

    def set_delta_span(self, code: int) -> None:
        self.send(civ.CMD_SCAN, code, key="scan-span")
        self.delta_span = code

    def set_scan_resume(self, on: bool) -> None:
        self.send(civ.CMD_SCAN, 0xD3 if on else 0xD0, key="scan-resume")
        self.scan_resume = on

    def write_memory_channel(self, m) -> None:
        """Write (or clear, if m.empty) one channel, then read it back to show what the radio kept."""
        self.send(civ.CMD_EXT, 0x00, radio_memory.encode(m), key=("rmem-w", m.bank, m.channel))
        log.info("memory %s ch %d: %s", m.band_name, m.channel,
                 "clear" if m.empty else f"{m.freq} Hz {m.mode} '{m.name}'")
        self.read_memory_channel(m.bank, m.channel, prio=PRIO_READ)

    def swap_main_sub(self) -> None:
        self.send(civ.CMD_VFO, 0xB0)
        if self.model.sel_unsel:
            # IC-9700: the bands change sides; ours follow, then read the selected one
            self._swap_bands()
            self._read_selected_band(self.selected)
            return
        for rx in (MAIN, SUB):   # refresh both readouts promptly after the swap
            self.read(civ.CMD_SEL_FREQ, rx, key=("freq", rx), prio=PRIO_READ)
            self.read(civ.CMD_SEL_MODE, rx, key=("mode", rx), prio=PRIO_READ)

    def set_level(self, name: str, value: int) -> None:
        code = LEVEL_CODES[name]
        self.send(civ.CMD_LEVEL, code, civ.int_to_bcd_be(max(0, min(255, value))), key=("lvl", code))

    def set_ptt(self, on: bool) -> None:
        self.send(civ.CMD_TX, 0x00, 0x01 if on else 0x00, key="ptt", prio=PRIO_PTT)
        self.tx = on
        self.txChanged.emit(on)

    # -- CW keyer: 17 <text> sends up to 30 characters with the radio's own keyer
    #    (key speed and break-in as set on the radio); 17 FF stops sending
    def send_cw(self, text: str) -> None:
        data = text.encode("ascii", "ignore")
        for i in range(0, len(data), 30):
            self.send(civ.CMD_SEND_CW, data[i:i + 30])
        log.info("CW send %r", text)

    def stop_cw(self) -> None:
        self.send(civ.CMD_SEND_CW, 0xFF, prio=PRIO_PTT)

    def set_split(self, on: bool) -> None:
        self.send(civ.CMD_SPLIT, 0x01 if on else 0x00, key="split")

    def set_scope_span(self, rx: int, half_span_hz: int) -> None:
        self.send(civ.CMD_SCOPE, civ.SCOPE_SPAN, rx, civ.freq_to_bcd(half_span_hz), key=("span", rx))

    # ------------------------------------------------------------ polling
    def _poll_once(self) -> None:
        if self.transport and time.monotonic() - self._last_reply > NO_REPLY_LIMIT:
            # the network session can look alive (keepalives still arrive) while the radio
            # has stopped answering CI-V: without this every reading would freeze for good
            log.warning("no reply from the radio for %.0f s: reconnecting", NO_REPLY_LIMIT)
            self._on_error(f"Radio stopped answering (no reply for {NO_REPLY_LIMIT:.0f} s)")
            return
        self._tick += 1
        t = self._tick
        if self.tx:
            for m in (civ.MTR_PO, civ.MTR_SWR, civ.MTR_ALC, civ.MTR_COMP):
                self.read(civ.CMD_METER, m, key=("mtr", m))
        elif self._rx_meters_ok:
            # one S-meter per receiver: 29 <rx> 15 02
            self.read(civ.CMD_RX, MAIN, civ.CMD_METER, civ.MTR_S, key=("smtr", MAIN))
            if self.sub_rx:
                self.read(civ.CMD_RX, SUB, civ.CMD_METER, civ.MTR_S, key=("smtr", SUB))
        else:
            # radio refused per-receiver meter reads: plain 15 02 = the selected receiver
            self.read(civ.CMD_METER, civ.MTR_S, key=("mtr", civ.MTR_S))
        if t % 20 == 15:
            for name in GLOBAL_FUNCS:
                if name != "ATU" or self.model.has_atu:
                    self.read_func(name)
        # IC-9700: only the selected band can be read (see _sync_other_band); which band is
        # selected is read just before, so a MAIN/SUB press on the radio is seen first
        live = (self.selected,) if self.model.sel_unsel else (MAIN, SUB)
        if self.model.sel_unsel:
            if t % 3 == 0:
                self.read(civ.CMD_VFO, 0xD2, key="vfo-select", prio=PRIO_READ)
                self._read_selected_band(self.selected, mode=(t % 6 == 0))
        elif t % 3 == 0:
            for rx in live:
                self.read(civ.CMD_SEL_FREQ, rx, key=("freq", rx), prio=PRIO_READ)
        if t % 6 == 0:
            if not self.model.sel_unsel:
                for rx in live:
                    self.read(civ.CMD_SEL_MODE, rx, key=("mode", rx), prio=PRIO_READ)
            self.read(civ.CMD_TX, 0x00, key="ptt", prio=PRIO_READ)
            if not self.model.sel_unsel:
                self.read(civ.CMD_VFO, 0xD2, key="vfo-select")  # follow the radio's MAIN/SUB key
            if self.model.sub_onoff:
                self.read(civ.CMD_VFO, 0xC2, key="sub-rx")     # and its SUB receiver on/off
        if t % 10 == 0:
            self.read(civ.CMD_METER, civ.MTR_VD, key=("mtr", civ.MTR_VD))
            self.read(civ.CMD_METER, civ.MTR_ID, key=("mtr", civ.MTR_ID))
        if t % 10 == 5:
            for rx in (MAIN, SUB):
                self.read_rx(rx, "WIDTH")
        if t % 20 == 1:
            for code in LEVEL_NAMES:
                self.read(civ.CMD_LEVEL, code, key=("lvl", code))
            self.read(civ.CMD_SPLIT, key="split")
            for sub in ((0x00, 0x01, 0x02) if self.model.has_dtx else (0x00, 0x01)):
                self.read(civ.CMD_RIT, sub, key=("rit-read", sub))
        if t % 20 == 11:
            for rx in (MAIN, SUB):
                for name in RX_FUNCS:
                    if name != "WIDTH":
                        self.read_rx(rx, name)
        self.sched.pump()   # also expires a timed-out command

    # ------------------------------------------------------------ receiving
    # ------------------------------------------------------------ diagnostics
    def start_capture(self, path: str, seconds: float = 10.0) -> None:
        """Record every CI-V frame received (hex, timestamped) for diagnosis."""
        self.stop_capture()
        self.capture_file = open(path, "w", encoding="utf-8")
        self.capture_file.write(f"# icomctl CI-V capture, radio address {self.radio_addr:02X}h, "
                                f"transport {self.transport.name if self.transport else '-'}\n")
        self.capture_until = time.monotonic() + seconds
        self._capture_t0 = time.monotonic()
        self._capture_scope0 = dict(self.scope_stats)
        QTimer.singleShot(int(seconds * 1000) + 50, self.stop_capture)

    def stop_capture(self) -> None:
        f = self.capture_file
        if not f:
            return
        self.capture_file = None
        scope = {k: v - self._capture_scope0.get(k, 0) for k, v in self.scope_stats.items()}
        f.write(f"# scope sweeps during capture: {scope}\n")
        f.write(f"# scope lengths (points): {self._scope_len}\n")
        stats = getattr(self.transport, "stats", None)
        if stats:
            f.write(f"# network packet stats (whole session): {stats}\n")
        f.close()
        self.log.emit("Capture saved")
        self.captureFinished.emit(f.name)

    def _on_bytes(self, data: bytes) -> None:
        if self.capture_file:
            self.capture_file.write(f"{time.monotonic() - self._capture_t0:8.3f} RAW {data.hex(' ')}\n")
        for f in self.parser.feed(data):
            if f.src == self.ctrl_addr:      # our own echo
                continue
            self._last_reply = time.monotonic()
            if f.cmd == civ.CMD_READ_ID and len(f.body) >= 2 and f.body[0] == 0x00:
                # the reply carries the model ID (B2 = IC-7760, A2 = IC-9700)
                self.detected_model = models.BY_ADDR.get(f.body[1])
                if self.detected_model and self.detected_model is not self.model:
                    log.warning("connected radio reports model %s, this window is set up for %s"
                                " - sending nothing more to it", self.detected_model.key, self.model.key)
                    # this window's commands mean different things on that radio (MAIN/SUB
                    # frequency, menu numbers...): stop at once, before anything is changed
                    self.halted = True
                    self._poll.stop()
                    self._pump_timer.stop()
                    self.sched.clear()
                    self.addressDetected.emit(f.src)
                    return
                if f.src != self.radio_addr:
                    self.log.emit(f"Radio reports CI-V address {f.src:02X}h (was set to "
                                  f"{self.radio_addr:02X}h) - using {f.src:02X}h")
                    self.radio_addr = f.src
                    self._start_scope()
                self.addressDetected.emit(f.src)
                continue
            if f.src != self.radio_addr:
                continue
            c = self.sched.in_flight
            if self.model.sel_unsel and f.cmd in (civ.CMD_SEL_FREQ, civ.CMD_SEL_MODE) and f.body:
                # IC-9700: we only send 00 = the band the radio has selected right now, so the
                # reply is for that band; turned into MAIN/SUB before the scheduler matches it
                if f.body[0] != 0x00:
                    continue           # 01 = the selected band's VFO B: not shown
                f = civ.Frame(f.dst, f.src, f.cmd, bytes([self._radio_sel]) + f.body[1:])
            if not self.sched.on_frame(f):
                continue          # stale poll reply superseded by a newer user change
            if (c is not None and c.cmd == civ.CMD_RX and f.cmd != civ.CMD_RX
                    and self.sched.in_flight is None and c.is_read):
                # reply to a 29-addressed read came back without the wrapper: restore it
                f = civ.Frame(f.dst, f.src, civ.CMD_RX, bytes([c.payload[0], f.cmd]) + f.body)
            try:
                self._dispatch(f)
            except (IndexError, KeyError, ValueError) as e:
                self.log.emit(f"Bad frame {f}: {e}")
        self.sched.pump()

    # ------------------------------------------------------------ IC-9700 bands
    # On the IC-9700, 25/26 00 is the selected band and 25/26 01 is that band's VFO B, *not*
    # the other band (every 25 01 set was refused on the radio, and its reads showed a 2 m
    # frequency for SUB). So, like the radio's own panel, the program only ever touches the
    # selected band: to change the other band it selects that band first (07 D0/D1). The
    # unselected band's readout keeps its last value: at connect it is read once by selecting
    # it briefly, and after that it can only change while it is selected.
    def _band_index(self, hz: int) -> int | None:
        return next((i for i, (lo, hi) in enumerate(self.model.coverage) if lo <= hz <= hi), None)

    def _swap_bands(self) -> None:
        """Our copy of 07 B0: MAIN and SUB exchange frequency and mode."""
        self.freq.reverse(); self.mode.reverse(); self.filter.reverse(); self.data.reverse()
        for rx in (MAIN, SUB):
            self.freqChanged.emit(rx, self.freq[rx])
            self.modeChanged.emit(rx, self.mode[rx], self.filter[rx], self.data[rx])

    def _select_for_change(self, rx: int) -> None:
        """Before changing a band's frequency or mode: make it the selected band."""
        if self.model.sel_unsel and rx != self.selected:
            self.select_receiver(rx)
            self.selectedChanged.emit(rx)

    def _on_band_select_reply(self, rx: int) -> None:
        """07 D2 reply on the IC-9700."""
        if self._sel_pending:
            return            # our own MAIN/SUB switch is still queued: that decides
        if rx != self._radio_sel or rx != self.selected:
            # the MAIN/SUB key (or a touch on the display) on the radio itself
            self._radio_sel = rx
            if rx != self.selected:
                self.selected = rx
                log.info("radio reports %s selected", "SUB" if rx else "MAIN")
                self._scope_follow(rx)
                self._refused.clear()
                for name in RX_FUNCS:
                    self.read_rx(rx, name, prio=PRIO_READ)
                self.selectedChanged.emit(rx)
        if not self._other_synced:
            self._other_synced = True
            self._sync_other_band(rx)

    def _sync_other_band(self, cur: int) -> None:
        """Read the unselected band once: select it, read frequency and mode, select back."""
        other = 1 - cur
        log.info("reading the %s band (selecting it briefly)", "SUB" if other else "MAIN")
        # all four in the user-settings queue, in order: a control moved meanwhile waits
        # until the original band is selected again
        self._sel_pending += 2
        self.send(civ.CMD_VFO, 0xD0 + other)
        self._read_selected_band(other, prio=PRIO_SET)
        self.send(civ.CMD_VFO, 0xD0 + cur)
        self._scope_follow(cur)

    def _read_selected_band(self, rx: int, prio: int = PRIO_READ, freq=True, mode=True) -> None:
        """IC-9700: frequency (03), mode + filter (04) and DATA (1A 06) of the selected band;
        rx is which band that is (the replies are filed under it)."""
        if freq:
            self.read(civ.CMD_READ_FREQ, key=("freq", rx), prio=prio)
        if mode:
            self.read(civ.CMD_READ_MODE, key=("mode", rx), prio=prio)
            self.read(civ.CMD_EXT, 0x06, key=("data", rx), prio=prio)

    def _dispatch(self, f: civ.Frame) -> None:
        b = f.body
        # 00/01 transceive broadcasts and 03/04 refer to the band the radio has selected
        # (_radio_sel: it can differ from self.selected for a moment while we switch)
        sel = self._radio_sel
        if f.cmd in (civ.CMD_TRX_FREQ, civ.CMD_READ_FREQ) and len(b) >= 5:
            self._update_freq(sel, civ.bcd_to_freq(b[:5]))
        elif f.cmd in (civ.CMD_TRX_MODE, civ.CMD_READ_MODE) and b:
            self._update_mode(sel, b[0], b[1] if len(b) > 1 else self.filter[sel])
        elif f.cmd == civ.CMD_SEL_FREQ and len(b) >= 6:
            self._update_freq(b[0], civ.bcd_to_freq(b[1:6]))
        elif f.cmd == civ.CMD_SEL_MODE and len(b) >= 4:
            self._update_mode(b[0], b[1], b[3], bool(b[2]))
        elif f.cmd == civ.CMD_RX and len(b) >= 3:
            self._rx_reply(b[0], b[1], b[2:])
        elif f.cmd == civ.CMD_EXT and len(b) >= 4 and b[0] == 0x00:
            m = radio_memory.decode(b[1:])
            if m is not None:
                self.mem_cache[(m.bank, m.channel)] = m
                self.memoryChannel.emit(m)
        elif f.cmd == civ.CMD_EXT and len(b) >= 3 and b[0] == 0x06 and self.model.sel_unsel:
            # 1A 06 <data> <filter>: DATA mode of the selected band
            if self.mode[sel] in civ.MODE_CODES:
                self._update_mode(sel, civ.MODE_CODES[self.mode[sel]], self.filter[sel], bool(b[1]))
        elif f.cmd == civ.CMD_EXT and len(b) >= 4 and b[0] == 0x05 and b[1:3] == self.model.menu_data_off_mod:
            self.dataOffModChanged.emit(b[3])
        elif f.cmd == civ.CMD_EXT and len(b) >= 4 and b[0] == 0x05 and b[1:3] == self.model.menu_data_mod:
            self.dataModChanged.emit(b[3])
        elif (not self.model.cmd29 and b
              and ((f.cmd, b[0]) in RX_FUNC_BY_CODE or (f.cmd, None) in RX_FUNC_BY_CODE)
              and (f.cmd, b[0]) not in GLOBAL_BY_CODE
              and not (f.cmd == civ.CMD_LEVEL and b[0] in LEVEL_NAMES)):
            # no command 29: a plain receive-function reply is for the selected band
            self._rx_reply(sel, f.cmd, b)
        elif f.cmd == civ.CMD_VFO and len(b) >= 2 and b[0] == 0xD2 and b[1] in (MAIN, SUB) \
                and self.model.sel_unsel:
            self._on_band_select_reply(b[1])
        elif f.cmd == civ.CMD_VFO and len(b) >= 2:
            if b[0] == 0xD2 and b[1] in (MAIN, SUB):
                self._radio_sel = b[1]
            if b[0] == 0xD2 and b[1] in (MAIN, SUB) and b[1] != self.selected:
                self.selected = b[1]
                log.info("radio reports %s selected", "SUB" if b[1] else "MAIN")
                if not self.model.dual_scope:
                    self._scope_follow(b[1])
                if not self.model.cmd29:          # controls now act on the other band: read it
                    self._refused.clear()
                    for name in RX_FUNCS:
                        self.read_rx(b[1], name, prio=PRIO_READ)
                self.selectedChanged.emit(b[1])
            elif b[0] == 0xC2 and bool(b[1]) != self.sub_rx:
                self.sub_rx = bool(b[1])
                self.subRxChanged.emit(self.sub_rx)
        elif f.cmd == civ.CMD_RIT and len(b) >= 2:
            if b[0] == 0x00 and len(b) >= 4:
                hz = civ.bcd_to_freq(b[1:3])
                self.ritChanged.emit("OFFSET", -hz if b[3] == 0x01 else hz)
            elif b[0] == 0x01:
                self.ritChanged.emit("RIT", b[1])
            elif b[0] == 0x02:
                self.ritChanged.emit("DTX", b[1])
        elif f.cmd == civ.CMD_SCOPE and len(b) >= 3 and b[0] in (
                civ.SCOPE_MODE, civ.SCOPE_SPAN, civ.SCOPE_REF, civ.SCOPE_SPEED, civ.SCOPE_HOLD):
            rx, d = b[1], b[2:]
            if b[0] == civ.SCOPE_MODE:
                self.scopeSettingChanged.emit(rx, "mode", d[0])
            elif b[0] == civ.SCOPE_SPAN and len(d) >= 5:
                self.scopeSettingChanged.emit(rx, "span", civ.bcd_to_freq(d[:5]))
            elif b[0] == civ.SCOPE_REF and len(d) >= 3:
                self.scopeSettingChanged.emit(rx, "ref", civ.scope_ref_db(d))
            elif b[0] == civ.SCOPE_SPEED:
                self.scopeSettingChanged.emit(rx, "speed", d[0])
            elif b[0] == civ.SCOPE_HOLD:
                self.scopeSettingChanged.emit(rx, "hold", bool(d[0]))
        elif f.cmd == civ.CMD_METER and len(b) >= 3:
            name = METER_NAMES.get(b[0])
            if name == "S" and self.selected == SUB:
                name = "S-SUB"            # plain 15 02 reads the selected receiver
            if name:
                self.meterChanged.emit(name, civ.bcd_be_to_int(b[1:3]))
        elif f.cmd == civ.CMD_LEVEL and len(b) >= 3 and b[0] in LEVEL_NAMES:
            self.levelChanged.emit(LEVEL_NAMES[b[0]], civ.bcd_be_to_int(b[1:3]))
        elif (f.cmd, b[0] if b else None) in GLOBAL_BY_CODE and len(b) >= 2:
            name = GLOBAL_BY_CODE[(f.cmd, b[0])]
            value = _decode_value(GLOBAL_FUNCS[name][0], b[1:])
            if value is not None:
                self.func_values[name] = value
                self.funcChanged.emit(name, value)
        elif f.cmd == civ.CMD_TX and len(b) >= 2 and b[0] == 0x00:
            on = bool(b[1])
            if on != self.tx:
                self.tx = on
                self.txChanged.emit(on)
        elif f.cmd == civ.CMD_SPLIT and b:
            self.splitChanged.emit(bool(b[0]))
        elif f.cmd == civ.CMD_SCOPE and b and b[0] == civ.SCOPE_WAVE:
            self._scope_packet(b[1:])

    def _update_freq(self, rx: int, hz: int) -> None:
        if rx in (0, 1) and self.model.sel_unsel and hz != self.freq[rx]:
            # IC-9700: MAIN and SUB are always on different bands, so a reading on the other
            # side's band means the radio switched MAIN/SUB (or exchanged the bands) since we
            # last looked. Check the selection before believing it; if it keeps coming, the
            # bands were exchanged on the radio: take it and read the other band again.
            b, mine, theirs = (self._band_index(hz), self._band_index(self.freq[rx]),
                               self._band_index(self.freq[1 - rx]))
            if b is not None and b == theirs and b != mine:
                self._band_conflicts += 1
                if self._band_conflicts < 3:
                    self.read(civ.CMD_VFO, 0xD2, key="vfo-select", prio=PRIO_SET)
                    return
                # (bands exchanged on the radio itself: take it; the other side's readout
                # updates when that band is next selected - no automatic re-reading, which
                # switched the radio's MAIN/SUB back and forth)
                log.info("%s now on another band than expected: taking the radio's reading",
                         "SUB" if rx else "MAIN")
            self._band_conflicts = 0
        if rx in (0, 1) and self._recall_check[rx] is not None:
            # for the log: did the memory recall move the frequency?
            before = self._recall_check[rx]
            if hz != before:
                log.info("%s after memory recall: %d Hz (was %d)", "SUB" if rx else "MAIN", hz, before)
                self._recall_check[rx] = None
            else:
                n = getattr(self, "_recall_reads", [0, 0])
                n[rx] += 1
                self._recall_reads = n
                if n[rx] >= 8:
                    log.info("%s after memory recall: frequency unchanged (%d Hz)",
                             "SUB" if rx else "MAIN", hz)
                    self._recall_check[rx] = None
                    n[rx] = 0
        if rx in (0, 1) and hz != self.freq[rx]:
            self.freq[rx] = hz
            self.freqChanged.emit(rx, hz)

    def _update_mode(self, rx: int, code: int, filt: int, data: bool | None = None) -> None:
        name = civ.MODES.get(code, f"?{code:02X}")
        if rx not in (0, 1):
            return
        d = self.data[rx] if data is None else data
        if (name, filt, d) != (self.mode[rx], self.filter[rx], self.data[rx]):
            if name != self.mode[rx]:
                self._refused.clear()     # e.g. FM -> USB: filter width and PBT work again
            self.mode[rx], self.filter[rx], self.data[rx] = name, filt, d
            self.modeChanged.emit(rx, name, filt, d)

    def _rx_reply(self, rx: int, cmd: int, rest: bytes) -> None:
        if rx not in (0, 1):
            return
        sub = rest[0] if rest else None
        if cmd == civ.CMD_METER and sub == civ.MTR_S and len(rest) >= 3:
            self.meterChanged.emit("S" if rx == MAIN else "S-SUB", civ.bcd_be_to_int(rest[1:3]))
            return
        name = RX_FUNC_BY_CODE.get((cmd, sub))
        data = rest[1:]
        if name is None:
            name = RX_FUNC_BY_CODE.get((cmd, None))   # no sub-command (attenuator)
            data = rest
        if name is None:
            return
        value = _decode_value(RX_FUNCS[name][0], data)
        if value is None:
            return
        self.rx_funcs[rx][name] = value
        self.rxFuncChanged.emit(rx, name, value)
        if name == "WIDTH":
            hz = civ.filter_width_hz(self.mode[rx], value)
            if hz and hz != self.width[rx]:
                self.width[rx] = hz
                self.filterWidthChanged.emit(rx, hz)

    def _scope_packet(self, b: bytes) -> None:
        """27 00 <rx> <seq> <seqmax> ...
        seq 1 header: <mode> <freq1 5B> <freq2 5B> <out-of-range> [data if seqmax==1]
        mode 0 (center): freq1 = center, freq2 = half span; otherwise low/high edges."""
        rx = b[0]
        seq = civ.bcd_be_to_int(b[1:2])
        seqmax = civ.bcd_be_to_int(b[2:3])
        data = b[3:]
        if seq == 1:
            mode = data[0]
            f1 = civ.bcd_to_freq(data[1:6])
            f2 = civ.bcd_to_freq(data[6:11])
            lo, hi = (f1 - f2, f1 + f2) if mode == 0 else (f1, f2)
            oor = len(data) > 11 and data[11] == 0x01
            if not self.model.dual_scope:
                self._set_scope_oor(self.selected, oor)
            self._scope_buf[rx] = {"lo": lo, "hi": hi, "center": mode == 0, "max": seqmax, "next": 2,
                                   "parts": [data[12:]] if seqmax == 1 else []}
            if seqmax == 1:
                self._emit_scope(rx)
            return
        buf = self._scope_buf.get(rx)
        if buf is None:
            return
        if seq != buf["next"] or seqmax != buf["max"]:
            # a packet went missing or arrived out of order: drop the whole sweep
            self._scope_buf.pop(rx, None)
            self.scope_stats["dropped"] += 1
            return
        buf["next"] += 1
        buf["parts"].append(data)
        if seq == seqmax:
            self._emit_scope(rx)

    def _set_scope_oor(self, rx: int, oor: bool) -> None:
        """Fixed-edge scope with the frequency outside the edges: the radio sends no sweep."""
        if oor != self._scope_oor[rx]:
            self._scope_oor[rx] = oor
            if oor:
                log.info("scope (%s): out of range - frequency outside the fixed scope edges",
                         "SUB" if rx else "MAIN")
            self.scopeStatus.emit(rx, "OUT OF RANGE: frequency outside the scope's fixed edges "
                                      "(use Center mode)" if oor else "")

    def _emit_scope(self, rx: int) -> None:
        buf = self._scope_buf.pop(rx, None)
        if not buf:
            return
        arr = np.frombuffer(b"".join(buf["parts"]), dtype=np.uint8)
        if not arr.size:
            return
        if arr.max() > self.model.scope_amp_max:
            # IC-9700 amplitudes are nominally 0-160; a strong signal or a high noise floor can
            # go above that. Dropping those sweeps blanked the whole scope on one band, so
            # clip them instead (counted, and logged once)
            if not self.scope_stats.get("clipped"):
                log.info("scope: amplitudes up to %d (above %d): clipping", int(arr.max()),
                         self.model.scope_amp_max)
            self.scope_stats["clipped"] = self.scope_stats.get("clipped", 0) + 1
            arr = np.minimum(arr, self.model.scope_amp_max)
        if not self.model.dual_scope:
            rx = self.selected        # one scope, showing the selected band (27 12 follows it)
        if self._scope_len.get(rx) not in (None, arr.size):
            self.scope_stats["resized"] += 1
        self._scope_len[rx] = arr.size
        self.scope_stats["ok"] += 1
        side = "SUB" if rx else "MAIN"
        self.scope_stats[side] = self.scope_stats.get(side, 0) + 1
        if self._scope_oor[rx]:
            self._set_scope_oor(rx, False)
        self.scope_center[rx] = buf["center"]
        self.scopeFrame.emit(rx, buf["lo"], buf["hi"], arr)
