# IC7760 Control: roadmap

This plan draws on a review of AetherSDR (an open-source Qt/C++ workstation for FlexRadio, which also
supports Icom radios on the LAN; its IC-7760 support is experimental). AetherSDR is GPL-3.0. This project
became **GPL-3.0-or-later** on 2026-12-05, so we can study AetherSDR's source and adapt from it. Anything
adapted must be credited in the file it's used in.

---

## What AetherSDR does that we don't (yet)

| Area | AetherSDR | Us today | Worth adopting |
|---|---|---|---|
| Radio command handling | A CI-V scheduler with priorities, merging of repeated commands, and rejection of stale replies. Built after a late "PTT off" reply cut off transmit audio. | Fire-and-forget polling | **Yes, first.** It's the foundation for audio and PTT safety. |
| CI-V address | Asks the radio (broadcast 19 00) | Done the same way | — |
| Layout | Resizable panels that can be popped out, saved layouts and workspaces | Fixed grid | **Yes**: Qt dock widgets do most of this for us |
| Panadapter | GPU rendering at 60 fps, smoothing, drag to pan and scroll to zoom, filter edges, lock view, spots and memory markers on the pan, SCROLL-F mode for Icom, band/segment zoom | Painted in software, click/scroll to tune, span only | Passband shading, scope modes, ref level and speed, averaging, colour maps, spot markers. GPU later, only if needed. |
| Per-receiver controls | Per-slice tabs: mode, filter presets, RIT/XIT, squelch, NR, AF gain and pan, lock, antenna | Basic mode/filter, global sliders | Per-receiver MAIN/SUB control strips |
| Meters | S-meter, PA temp, fan, Vd, waveform scope, network diagnostics | S/Po/SWR/ALC/COMP/Vd/Id | Network diagnostics panel (packet loss, data rates) |
| Controllers | One action list mapped to keyboard and MIDI; supports the Icom RC-28 knob, PowerMate, Shuttle, Stream Deck | None | Keyboard shortcuts, then the **RC-28** (a natural fit for an Icom user) |
| Memories | Band stack, memory channels with CSV/JSON import and export | Last frequency per band | Yes |
| Spots | DX cluster, RBN, POTA, WSJT-X spots drawn on the pan | None | Yes, in phase 4 |
| CAT for other apps | rigctld-compatible TCP server for each receiver (port 4532 upward), TCI | None | **Yes.** This is how WSJT-X, fldigi and loggers will share the radio. |
| Audio | Choice of PC audio devices; mic source MIC/ACC/USB/LAN/PC; PC-side DSP chains (EQ, compressor, limiter, several noise-reduction options); recording | None | Routing first, then a modest PC-side DSP chain |
| Digital | Virtual audio channels for WSJT-X/fldigi/VARA; built-in CW and RTTY decoders; FreeDV; packet | None | External apps first, then built-in CW/RTTY decoding |
| Polish | Demo mode, diagnostics, in-app updater, offline help, "what's new" | Simulator, capture tool, installer | Updater and diagnostics later |

---

## Audio design (your requirements)

### Where audio can travel on the IC-7760
- **Radio speaker/phones**: controlled by the radio's AF gain.
- **USB audio**: the radio appears on the PC as a USB sound card when USB is connected.
- **LAN audio stream**: UDP 50003, using the same session as our LAN connection. Codecs range from 8-bit μ-law to 16-bit PCM, at 8–48 kHz.

The level of the USB/LAN audio output does not depend on the AF gain knob. This is what makes the "radio, PC or both" choice possible.

### RX audio routing: Radio / PC / Both
| Setting | Radio speaker | PC speakers |
|---|---|---|
| **Radio** | on (AF gain as set) | stream stopped |
| **PC** | muted (AF gain remembered, set to 0) | stream played to the chosen PC output device |
| **Both** | on | on |

Each receiver (MAIN/SUB) can be panned left and right on the PC, like listening to both receivers in stereo on the radio.

### TX audio source: PC audio / Radio microphone
The IC-7760 picks the transmit audio source with two settings, **DATA OFF MOD** and **DATA MOD**. We set them over CI-V (command 1A 05 xx; the exact item numbers still need checking against the IC-7760 CI-V reference).
- **Radio mic**: DATA OFF MOD = MIC
- **PC audio**: DATA OFF MOD = USB or LAN (whichever connection is in use), with the PC microphone captured by the app and sent to the radio
- **Digital modes**: DATA MOD = USB/LAN, so selecting a data mode (USB-D, etc.) switches to PC audio automatically. Voice stays on the radio mic.

The app restores the radio's original settings when it disconnects.

---

## Phases

### Phase 1: foundations and look
Done in v0.3.0: item 1 (the scheduler), item 3 (dock layout, with View > Lock/Reset layout), and passband shading from item 4.
Done in v0.4.0: items 4–6 (scope toolbar, per-receiver strips, diagnostics); the real filter width is now read back (1A 03); a DATA mode button; RIT/ΔTX; the scope amplitude limit corrected to 200 for the IC-7760; the project licensed GPL-3.0.
Still to check on the radio: whether replies to MAIN/SUB-addressed (0x29) commands come back wrapped, the encoding of the scope ref level, and the ATT steps. Phase 1 is otherwise complete.

1. CI-V scheduler: a priority queue where PTT and tuning come first, then meters and the scope. It merges repeated set commands, rejects stale replies, and never lets a late reply undo a newer command.
2. IC-7760 capability record: modes, filters, scope spans and meter scales in one place, checked against the CI-V reference.
3. Dockable layout: VFOs, each scope, meters, controls and the log become panels that can be moved, resized and popped out. The layout is saved and can be reset.
4. Scope: filter passband shading, scope modes (center/fixed/scroll-C/scroll-F), ref level, sweep speed, averaging, colour map choice, and drag to pan the fixed-mode edges.
5. Per-receiver control strips: RIT/ΔTX, filter width, twin PBT, IF shift, NB, NR, notch, AGC, preamp/ATT, antenna.
6. Network diagnostics panel: packets, loss, late and duplicate packets, round-trip time.

### Phase 2: audio
Done in v0.5.0: items 1–3 (LAN audio receive and transmit, USB sound card path, Radio/PC/Both routing,
PC/radio mic switching via DATA OFF MOD with restore on disconnect), plus a jitter buffer, the audio scope
feed, and a saved password with auto-connect.
Still to check on the radio: whether the LAN audio level is independent of the AF knob (it should be), and
that DATA OFF MOD item 129 takes LAN = 09.
Next: stereo MAIN/SUB with L/R pan (codec 0x10), PC-side DSP, recording, voice keyer.
1. Receive the LAN audio stream (50003) and support USB audio. Audio device selection for output and mic.
2. RX routing Radio / PC / Both, with per-receiver PC volume and L/R pan.
3. TX source PC / radio mic, using DATA OFF MOD / DATA MOD switching and the PC mic sent to the radio.
4. Low-latency playback with a jitter buffer that adapts to the link (LAN vs internet). Choice of codec and bandwidth.
5. Optional PC-side TX chain: EQ, compressor, limiter, and an RX noise reducer (RNNoise).
6. Record RX/TX to WAV, and a voice keyer (F1–F12).

### Phase 3: digital modes through the PC
Started in v0.6.0: item 1 (rigctld-compatible CAT server, MAIN on port 4532 and SUB on 4533), audio
routing to and from digital programs through virtual-cable devices, and DATA MOD set to LAN/USB
(restored on disconnect). CAT PTT honours the TX enable interlock. Not yet tested with real WSJT-X.
Also in v0.6.0: control panels at the bottom, left or right; dial meters; the AMP drive limit.
Later: a link to the amplifier, so the drive limit switches on when the amp is put into operate.
1. **CAT server**: a rigctld-compatible TCP server (port 4532 for MAIN, 4533 for SUB). WSJT-X, JS8Call, fldigi and loggers connect using "Hamlib NET rigctl" and share the radio through this app.
2. **Audio for external apps**:
   - On USB, they can use the radio's USB sound card directly.
   - On LAN, the app feeds a virtual audio cable: VB-CABLE on Windows, BlackHole on macOS, a PipeWire virtual device on Linux.
3. Automatic DATA mode: when an external app keys PTT, the TX source is PC audio.
4. Listen for WSJT-X's network messages: show RX/TX offset markers on the waterfall and decoded calls as spots.
5. Built-in decoders: CW first (with confidence colouring), then RTTY. FT8 and PSK later, possibly built on ft8_lib (MIT).

Done in v0.8.0: built-in **CW** (auto tone and speed decoder, keyboard sending through the radio's keyer),
**RTTY** (AFSK decoder and encoder, ATC, auto tune, USOS) and **FT8/FT4** (multi-pass decoder with signal
subtraction, encoder, double-click to answer, auto sequencing, NTP clock correction, RX delay trim). All
three have programmable F1–F8 memory keys. The protocol tables come from ft8_lib (MIT).
Still to check on the radio: CW via CI-V 17 (including ^ prosigns), RTTY AFSK in LSB-D, FT8 over LAN audio
(TX level, DT offset).
Next: FT2 once its protocol is published; a QSO log with ADIF export; showing FT decodes on the waterfall;
PSK31.

### Phase 4: station features
Started in v0.7.0: a Memories panel (store, recall, rename, notes, delete, CSV import/export, saved in
app data) and a Functions panel (ATU on and TUNE, VOX and gain, compressor and level, monitor and
level, break-in, keyer speed, CW pitch, dial lock). Also new: an S-meter for each receiver in its own
panel, and View > Show meters.
Still to check on the radio: whether per-receiver S-meter reads (29 xx 15 02) work (there's a fallback
if not), the keyer/pitch scaling, and BK-IN values.
Next: the radio's own memory channels, DX cluster spots, keyboard shortcuts, the RC-28 knob, CW macros.
Memories and band stack, band plan overlay, DX cluster / RBN / POTA spots on the pan, keyboard shortcuts, RC-28 and MIDI knobs, CW macros, ATU tune, an update checker, and macOS/Linux packages.
