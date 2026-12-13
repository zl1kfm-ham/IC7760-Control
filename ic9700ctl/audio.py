# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""PC audio: receive-audio playback, microphone capture, and the radio-side switches
that go with them.

RX routing
  Radio : PC playback off, radio speaker as set.
  PC    : PC playback on, radio speaker muted (AF gain of both receivers saved, then 0).
  Both  : PC playback on, radio speaker as set.
  The radio's LAN/USB audio output does not follow the AF knob, so muting the speaker
  this way leaves the PC feed alone. VERIFY on the IC-7760.

TX source
  Radio mic : DATA OFF MOD = MIC.
  PC mic    : DATA OFF MOD = LAN (network) or USB (USB cable); the PC microphone is
              sent to the radio while transmitting.
  The radio's original DATA OFF MOD is read on connect and put back on disconnect.

Where the audio comes from
  LAN / simulator : the transport's audio stream (RadioController.audioFrame).
  USB             : the radio's own USB sound card ("USB Audio CODEC"), opened here.
"""
from __future__ import annotations

import collections
import logging
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QSettings, QStandardPaths, Qt, QTimer, Signal

from . import audiofx

RATE = 48_000
BLOCK = 960                 # 20 ms
PREFILL = RATE * 60 // 1000      # start/restart playback with 60 ms buffered
MAX_BUFFER = RATE * 400 // 1000  # never hold more than 400 ms (latency cap)

log = logging.getLogger("icomctl.audio")

ROUTES = ("radio", "pc", "both")
TX_SOURCES = ("radio", "pc")
BUFFER_CHOICES = (60, 100, 200, 400, 1000)   # ms of audio held before playing (jitter cushion)
BOOST_CHOICES = (0, 6, 12, 18)               # dB of extra PC speaker gain
def _mod(name: str) -> int:
    """MIC / USB / LAN value for the DATA (OFF) MOD menu items - differs per radio model."""
    from . import models
    return models.current().mod_values[name]


def tx_inputs() -> dict:
    """The radio's transmit audio inputs (DATA OFF MOD / DATA MOD values) for this model."""
    from . import models
    return models.current().mod_inputs


def recordings_folder() -> Path:
    from . import DOCS_FOLDER
    return DOCS_FOLDER() / "recordings"


def _sd():
    import sounddevice as sd
    return sd


def host_api_index() -> int | None:
    """One host API to list devices from (Windows: MME, which resamples for us)."""
    try:
        for i, api in enumerate(_sd().query_hostapis()):
            if api["name"] == "MME":
                return i
    except Exception:
        return None
    return None


def list_devices(kind: str) -> list[str]:
    """Device names for 'input' or 'output'."""
    try:
        sd = _sd()
        api = host_api_index()
        key = "max_input_channels" if kind == "input" else "max_output_channels"
        names = []
        for d in sd.query_devices():
            if d[key] > 0 and (api is None or d["hostapi"] == api) and d["name"] not in names:
                names.append(d["name"])
        return names
    except Exception as e:
        log.warning("cannot list audio devices: %s", e)
        return []


def find_device(name: str | None, kind: str) -> int | None:
    if not name:
        return None
    try:
        sd = _sd()
        api = host_api_index()
        key = "max_input_channels" if kind == "input" else "max_output_channels"
        for i, d in enumerate(sd.query_devices()):
            if d["name"] == name and d[key] > 0 and (api is None or d["hostapi"] == api):
                return i
    except Exception:
        pass
    return None


def guess_usb_codec(kind: str) -> str:
    for n in list_devices(kind):
        if "USB Audio CODEC" in n:
            return n
    return ""


class SampleFifo:
    """Thread-safe float32 FIFO between the network/UI thread and PortAudio's thread."""

    def __init__(self, max_len: int) -> None:
        self._chunks: collections.deque[np.ndarray] = collections.deque()
        self._len = 0
        self._max = max_len
        self._lock = threading.Lock()
        self.priming = True
        self.underruns = 0

    def push(self, s: np.ndarray) -> None:
        with self._lock:
            self._chunks.append(s)
            self._len += len(s)
            while self._len > self._max and self._chunks:      # too much latency: drop oldest
                self._len -= len(self._chunks.popleft())

    def pull(self, n: int, prefill: int) -> np.ndarray:
        out = np.zeros(n, dtype=np.float32)
        with self._lock:
            if self.priming:
                if self._len < prefill:
                    return out
                self.priming = False
            if self._len < n:
                self.underruns += 1
                self.priming = True       # ran dry: wait for a cushion again
                return out
            i = 0
            while i < n:
                c = self._chunks[0]
                take = min(n - i, len(c))
                out[i:i + take] = c[:take]
                if take == len(c):
                    self._chunks.popleft()
                else:
                    self._chunks[0] = c[take:]
                i += take
            self._len -= n
        return out

    def set_max(self, max_len: int) -> None:
        with self._lock:
            self._max = max_len

    @property
    def level_ms(self) -> float:
        return 1000 * self._len / RATE

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._len = 0
            self.priming = True


class AudioEngine(QObject):
    rxAudio = Signal(object, int)      # every receive block (for the audio scope)
    micLevel = Signal(float)           # 0..1 peak of the PC microphone
    recordingChanged = Signal(str)     # file being recorded, "" when stopped
    status = Signal(str)

    _mic_level = Signal(float)
    _usb_rx = Signal(object, int)

    def __init__(self, radio, parent=None) -> None:
        super().__init__(parent)
        self.radio = radio
        s = QSettings()
        self.route = s.value("audio/route", "radio")
        self.tx_source = s.value("audio/tx_source", "radio")
        self.volume = float(s.value("audio/volume", 0.7))
        self.mic_gain = float(s.value("audio/mic_gain", 1.0))
        self.out_name = s.value("audio/out", "")
        self.in_name = s.value("audio/in", "")
        self.usb_rx_name = s.value("audio/usb_rx", "") or guess_usb_codec("input")
        self.usb_tx_name = s.value("audio/usb_tx", "") or guess_usb_codec("output")
        # digital modes: receive audio copied to a device the digital program listens to
        # (e.g. VB-Audio "CABLE Input"), transmit audio taken from the device it plays into
        self.digital_enabled = s.value("digital/enabled", False) in (True, "true")
        self.dig_out_name = s.value("digital/rx_to_apps", "")
        self.dig_in_name = s.value("digital/tx_from_apps", "")
        self.digital_tx = False           # current transmission is keyed by a CAT program
        # data modes (USB-D...): radio input to use when no digital program is set up here;
        # "" leaves the radio's own DATA MOD setting alone
        self.data_input = s.value("audio/data_input", "")
        self._dm_user = False
        self.buffer_ms = int(s.value("audio/buffer_ms", 60))
        self.rx_fx = audiofx.Chain("rx", audiofx.FxSettings.from_json(s.value("audio/fx_rx", "")))
        self.tx_fx = audiofx.Chain("tx", audiofx.FxSettings.from_json(s.value("audio/fx_tx", "")))
        self.rx_fx.boost_db = float(s.value("audio/boost_db", 0))
        self.recorder: audiofx.Recorder | None = None
        self.fifo = SampleFifo(MAX_BUFFER)
        self.usb_tx_fifo = SampleFifo(MAX_BUFFER)
        self.dig_fifo = SampleFifo(MAX_BUFFER)
        self.set_buffer(self.buffer_ms, save=False)
        self._out = self._mic = self._usb_in = self._usb_out = self._dig_out = self._dig_in = None
        self._orig_data_mod: int | None = None
        self.transmitting = False
        self.mode = None                  # "network" | "usb" | None
        self._saved_af: list[int] | None = None
        self._orig_mod: int | None = None
        self._gen = None                  # generated transmit audio (FT8 / RTTY)
        self._gen_pos = 0
        self._gen_done = None
        self._gen_t0 = 0.0
        self._dm_forced = False           # DATA MOD switched to LAN/USB for a built-in mode
        self._gen_timer = QTimer(self)
        self._gen_timer.setTimerType(Qt.PreciseTimer)
        self._gen_timer.timeout.connect(self._pump_generated)
        self._mic_level.connect(self.micLevel)
        self._usb_rx.connect(self._on_usb_rx)
        radio.audioFrame.connect(self._on_network_rx)
        radio.dataOffModChanged.connect(self._remember_mod)
        radio.dataModChanged.connect(self._remember_data_mod)
        radio.connected.connect(lambda _d: self.start())
        radio.aboutToDisconnect.connect(self.stop)
        radio.disconnected.connect(lambda _r: self._close_all())
        radio.txChanged.connect(self.set_transmitting)
        radio.rxFuncChanged.connect(self._on_rx_func)

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        name = self.radio.transport.name if self.radio.transport else ""
        self.mode = "usb" if name == "serial" else ("network" if name in ("icom-lan", "simulator") else None)
        self._orig_mod = None
        self._orig_data_mod = None
        self._dm_forced = False
        self.radio.read_data_off_mod()
        self.radio.read_data_mod()
        if self.mode == "usb":
            self._open_usb()
        # wait for the first poll so we know the radio's own AF levels and DATA OFF MOD
        # before changing them (otherwise we couldn't put them back on disconnect)
        QTimer.singleShot(2000, self._late_start)
        log.info("audio started: mode=%s route=%s tx=%s", self.mode, self.route, self.tx_source)

    def _late_start(self) -> None:
        if self.mode is None:
            return
        self.apply_route()
        self.apply_tx_source()
        self.apply_digital()
        self.apply_data_input()

    # ------------------------------------------------------------ digital modes
    def set_digital(self, enabled: bool, rx_to_apps: str, tx_from_apps: str) -> None:
        self.digital_enabled, self.dig_out_name, self.dig_in_name = enabled, rx_to_apps, tx_from_apps
        s = QSettings()
        s.setValue("digital/enabled", enabled)
        s.setValue("digital/rx_to_apps", rx_to_apps)
        s.setValue("digital/tx_from_apps", tx_from_apps)
        self._close("_dig_out"); self._close("_dig_in")
        self.apply_digital()

    def apply_digital(self) -> None:
        """Open the digital-program audio devices and point the radio's DATA MOD at the
        PC (LAN, or USB on a USB cable) so data modes (USB-D...) transmit PC audio."""
        if self.mode is None or not self.digital_enabled:
            return
        if self.dig_out_name and self._dig_out is None:
            self._dig_out = self._open_output(self.dig_out_name, self._dig_out_cb, "audio to digital apps")
        if self.dig_in_name and self._dig_in is None:
            self._dig_in = self._open_input(self.dig_in_name, self._dig_in_cb, "audio from digital apps")
        self.radio.set_data_mod(_mod("USB" if self.mode == "usb" else "LAN"))

    def _remember_data_mod(self, value: int) -> None:
        if self._orig_data_mod is None:
            self._orig_data_mod = value
            log.info("radio DATA MOD was %02X", value)

    def _dig_out_cb(self, outdata, frames, _time, _status) -> None:
        outdata[:, 0] = self.dig_fifo.pull(frames, self.prefill)
        if outdata.shape[1] > 1:
            outdata[:, 1] = outdata[:, 0]

    def _dig_in_cb(self, indata, frames, _time, _status) -> None:
        if not (self.transmitting and self.digital_tx) or self._gen is not None:
            return
        s = indata[:, 0].astype(np.float32).copy()
        self._record(s, tx=True)
        if self.mode == "usb":
            self.usb_tx_fifo.push(s)
        elif self.radio.transport is not None and hasattr(self.radio.transport, "send_audio"):
            self.radio.transport.send_audio(s)

    def stop(self) -> None:
        """On disconnect: put the radio back as we found it, close all streams."""
        self._restore_speaker()
        if self._orig_mod is not None and self.radio.is_connected:
            self.radio.set_data_off_mod(self._orig_mod)
        if self._gen is not None:
            self.stop_generated()
        if (self._orig_data_mod is not None and (self.digital_enabled or self._dm_forced or self._dm_user)
                and self.radio.is_connected):
            self.radio.set_data_mod(self._orig_data_mod)
        self._dm_forced = False
        self._dm_user = False
        self._close_all()

    def _close_all(self) -> None:
        self.stop_recording()
        for attr in ("_out", "_mic", "_usb_in", "_usb_out", "_dig_out", "_dig_in"):
            self._close(attr)
        self.fifo.clear()
        self.dig_fifo.clear()
        self.mode = None
        self._saved_af = None

    def _close(self, attr: str) -> None:
        st = getattr(self, attr)
        if st is not None:
            try:
                st.stop(); st.close()
            except Exception:
                pass
            setattr(self, attr, None)

    # ------------------------------------------------------------ settings
    def save(self) -> None:
        s = QSettings()
        for k, v in (("route", self.route), ("tx_source", self.tx_source), ("volume", self.volume),
                     ("mic_gain", self.mic_gain), ("out", self.out_name), ("in", self.in_name),
                     ("usb_rx", self.usb_rx_name), ("usb_tx", self.usb_tx_name)):
            s.setValue(f"audio/{k}", v)
        s.setValue("audio/data_input", self.data_input)
        s.setValue("audio/buffer_ms", self.buffer_ms)
        s.setValue("audio/boost_db", self.rx_fx.boost_db)
        s.setValue("audio/fx_rx", self.rx_fx.settings.to_json())
        s.setValue("audio/fx_tx", self.tx_fx.settings.to_json())

    # ------------------------------------------------------------ buffer, boost, processing
    def set_buffer(self, ms: int, save: bool = True) -> None:
        """Audio held before playing: more rides out network hiccups (Wi-Fi, internet),
        less answers sooner. The FIFO may hold up to 340 ms more than that."""
        self.buffer_ms = max(20, min(1000, int(ms)))
        self.prefill = RATE * self.buffer_ms // 1000
        for f in (self.fifo, self.dig_fifo):
            f.set_max(self.prefill + RATE * 340 // 1000)
            f.clear()
        if save:
            self.save()

    def set_boost(self, db: float) -> None:
        self.rx_fx.boost_db = max(0.0, float(db))
        self.save()

    def set_fx(self, side: str, settings: audiofx.FxSettings) -> None:
        (self.rx_fx if side == "rx" else self.tx_fx).update(settings)
        self.save()

    # ------------------------------------------------------------ recording
    def start_recording(self, folder: Path | None = None) -> Path:
        """Record what you hear on receive and what is sent on transmit, to one WAV file."""
        self.stop_recording()
        folder = Path(folder) if folder else recordings_folder()
        path = folder / datetime.now().strftime("%Y%m%d-%H%M%S.wav")
        self.recorder = audiofx.Recorder(path)
        self.recordingChanged.emit(str(path))
        return path

    def stop_recording(self) -> float:
        rec, self.recorder = self.recorder, None
        if rec is None:
            return 0.0
        secs = rec.close()
        self.recordingChanged.emit("")
        return secs

    def _record(self, x: np.ndarray, tx: bool) -> None:
        rec = self.recorder
        if rec is not None and tx == self.transmitting:
            rec.write(x)

    def set_route(self, route: str) -> None:
        self.route = route
        self.save()
        self.apply_route()

    def set_tx_source(self, src: str) -> None:
        self.tx_source = src
        self.save()
        self.apply_tx_source()

    def set_devices(self, out_name: str, in_name: str, usb_rx: str, usb_tx: str) -> None:
        self.out_name, self.in_name, self.usb_rx_name, self.usb_tx_name = out_name, in_name, usb_rx, usb_tx
        self.save()
        for attr in ("_out", "_mic", "_usb_in", "_usb_out"):
            self._close(attr)
        if self.mode == "usb":
            self._open_usb()
        self.apply_route()
        self.apply_tx_source()

    # ------------------------------------------------------------ RX routing
    def apply_route(self) -> None:
        if self.mode is None:
            return
        pc = self.route in ("pc", "both")
        if pc and self._out is None:
            self._out = self._open_output(self.out_name, self._out_cb, "PC speakers")
        elif not pc:
            self._close("_out")
            self.fifo.clear()
        if self.route == "pc":
            self._mute_speaker()
        else:
            self._restore_speaker()

    def _mute_speaker(self) -> None:
        """PC mode: radio speaker off by AF = 0, remembering each receiver's exact level."""
        if self._saved_af is None:
            self._saved_af = [self.radio.rx_funcs[rx].get("AF") for rx in (0, 1)]
            for rx in (0, 1):
                if self._saved_af[rx] is not None:     # unknown level: leave that receiver alone
                    self.radio.set_rx(rx, "AF", 0)
            log.info("radio speaker muted for PC audio (saved AF %s)", self._saved_af)

    def _restore_speaker(self) -> None:
        """Put back the remembered levels - except where AF was changed meanwhile
        (radio knob or app slider): that receiver keeps the new level."""
        if self._saved_af is not None:
            saved, self._saved_af = self._saved_af, None
            if self.radio.is_connected:
                for rx in (0, 1):
                    if saved[rx] is not None:
                        self.radio.set_rx(rx, "AF", saved[rx])
            log.info("radio speaker restored (AF %s)", saved)

    def _on_rx_func(self, rx: int, name: str, value: int) -> None:
        if name == "AF" and value > 0 and self._saved_af is not None and rx in (0, 1):
            self._saved_af[rx] = None       # user took control of this receiver's AF

    def _on_network_rx(self, samples, rate: int) -> None:
        if self.mode == "network":
            self._feed(samples, rate)

    def _on_usb_rx(self, samples, rate: int) -> None:
        self._feed(samples, rate)

    def _feed(self, samples: np.ndarray, rate: int) -> None:
        if rate != RATE:   # (radio sends 48 kHz; resample anything else crudely)
            n = int(len(samples) * RATE / rate)
            samples = np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)),
                                samples).astype(np.float32)
        self.rxAudio.emit(samples, RATE)
        if len(samples):
            # recent receive level, for the log (is the radio sending audio at all?)
            pk = float(np.max(np.abs(samples)))
            self.rx_peak = max(pk, getattr(self, "rx_peak", 0.0) * 0.995)
        heard = samples
        if self._out is not None:
            heard = self.rx_fx.process(samples)     # PC speaker path only
            self.fifo.push(heard)
        self._record(heard, tx=False)
        if self._dig_out is not None:
            self.dig_fifo.push(samples)

    def _out_cb(self, outdata, frames, _time, _status) -> None:
        outdata[:, 0] = self.fifo.pull(frames, self.prefill) * self.volume
        if outdata.shape[1] > 1:
            outdata[:, 1] = outdata[:, 0]

    # ------------------------------------------------------------ TX source
    def apply_tx_source(self) -> None:
        if self.mode is None:
            return
        if self.tx_source == "pc":
            if self._mic is None:
                self._mic = self._open_input(self.in_name, self._mic_cb, "PC microphone")
            self.radio.set_data_off_mod(_mod("USB" if self.mode == "usb" else "LAN"))
        else:
            self._close("_mic")
            self._mic_level.emit(0.0)
            inputs = tx_inputs()
            name = "MIC" if self.tx_source == "radio" else self.tx_source
            if name in inputs and name != "MIC":
                self.radio.set_data_off_mod(inputs[name])
                return
            self.radio.set_data_off_mod(_mod("MIC"))

    def apply_data_input(self) -> None:
        """Data modes take their audio from the input chosen here (unless a digital program
        set up in Digital / CAT already decides it). Put back on disconnect."""
        if self.mode is None or self.digital_enabled or not self.data_input:
            return
        value = tx_inputs().get(self.data_input)
        if value is not None:
            self._dm_user = True
            self.radio.set_data_mod(value)

    def set_data_input(self, name: str) -> None:
        self.data_input = name
        self.save()
        self.apply_data_input()

    def _remember_mod(self, value: int) -> None:
        if self._orig_mod is None:        # first reading after connect = the user's own setting
            self._orig_mod = value
            log.info("radio DATA OFF MOD was %02X", value)

    def set_transmitting(self, on: bool) -> None:
        self.transmitting = on
        if not on:
            self.usb_tx_fifo.clear()
            self.digital_tx = False
            if self._gen is not None:
                self.stop_generated()          # PTT released mid-message

    # ------------------------------------------------------------ built-in modes (FT8, RTTY)
    def ensure_data_mod(self) -> None:
        """Data modes (USB-D...) must take their audio from the PC: DATA MOD = LAN/USB.
        The radio's own setting is put back on disconnect."""
        if self.mode is None or self.digital_enabled or self._dm_forced:
            return
        self._dm_forced = True
        self.radio.set_data_mod(_mod("USB" if self.mode == "usb" else "LAN"))

    def play_generated(self, wave: np.ndarray, done=None) -> bool:
        """Send generated audio (48 kHz) to the radio in real time. done() is called once
        it has all been played (or it was stopped). The caller keys PTT."""
        if self.mode is None:
            return False
        self.ensure_data_mod()
        self._gen = np.asarray(wave, dtype=np.float32)
        self._gen_pos = 0
        self._gen_done = done
        self._gen_t0 = time.perf_counter()
        self._gen_timer.start(10)
        self._pump_generated()
        return True

    def stop_generated(self) -> None:
        self._gen_timer.stop()
        self._gen = None
        done, self._gen_done = self._gen_done, None
        if done:
            done()

    @property
    def generating(self) -> bool:
        return self._gen is not None

    def _pump_generated(self) -> None:
        g = self._gen
        if g is None:
            return
        elapsed = time.perf_counter() - self._gen_t0
        target = min(len(g), int((elapsed + 0.12) * RATE))     # keep ~120 ms queued at the radio
        if target > self._gen_pos:
            chunk = g[self._gen_pos:target]
            self._gen_pos = target
            self._record(chunk, tx=True)
            if self.mode == "usb":
                self.usb_tx_fifo.push(chunk.copy())
            elif self.radio.transport is not None and hasattr(self.radio.transport, "send_audio"):
                self.radio.transport.send_audio(chunk)
        if self._gen_pos >= len(g) and elapsed > len(g) / RATE + 0.1:
            self.stop_generated()

    def _mic_cb(self, indata, frames, _time, _status) -> None:
        s = indata[:, 0].astype(np.float32) * self.mic_gain
        if self.tx_fx.active:
            s = self.tx_fx.process(s)
        self._mic_level.emit(float(min(1.0, np.max(np.abs(s)) if len(s) else 0.0)))
        if self._gen is not None:
            return     # a built-in mode is sending its own audio
        if not (self.transmitting and self.tx_source == "pc") or self.digital_tx:
            return     # (a CAT-keyed transmission takes its audio from the digital app instead)
        self._record(s, tx=True)
        if self.mode == "usb":
            self.usb_tx_fifo.push(s.copy())
        elif self.radio.transport is not None and hasattr(self.radio.transport, "send_audio"):
            self.radio.transport.send_audio(s)

    # ------------------------------------------------------------ USB sound card
    def _open_usb(self) -> None:
        self._usb_in = self._open_input(self.usb_rx_name, self._usb_in_cb, "radio USB audio (receive)")
        self._usb_out = self._open_output(self.usb_tx_name, self._usb_out_cb, "radio USB audio (transmit)")

    def _usb_in_cb(self, indata, frames, _time, _status) -> None:
        self._usb_rx.emit(indata[:, 0].astype(np.float32).copy(), RATE)

    def _usb_out_cb(self, outdata, frames, _time, _status) -> None:
        outdata[:, 0] = self.usb_tx_fifo.pull(frames, BLOCK)
        if outdata.shape[1] > 1:
            outdata[:, 1] = outdata[:, 0]

    # ------------------------------------------------------------ streams
    def _open_output(self, name: str, cb, what: str):
        try:
            sd = _sd()
            st = sd.OutputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                 device=find_device(name, "output"), callback=cb, latency="low")
            st.start()
            log.info("opened %s: %s", what, name or "default device")
            return st
        except Exception as e:
            msg = f"Cannot open {what} ({name or 'default'}): {e}"
            log.error(msg)
            self.status.emit(msg)
            return None

    def _open_input(self, name: str, cb, what: str):
        try:
            sd = _sd()
            st = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                device=find_device(name, "input"), callback=cb, latency="low")
            st.start()
            log.info("opened %s: %s", what, name or "default device")
            return st
        except Exception as e:
            msg = f"Cannot open {what} ({name or 'default'}): {e}"
            log.error(msg)
            self.status.emit(msg)
            return None
