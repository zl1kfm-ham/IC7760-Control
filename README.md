# IC-7760 Control (icomctl)

Cross-platform (Windows / Linux / macOS) control software for the Icom IC-7760,
written in Python with Qt (PySide6).

## Two programs: IC7760 Control and IC-9700 Control

The IC-7760 and the IC-9700 each have their own program, so work on one radio can't break the
other. The Windows installer (`IC7760-IC9700-Control-Setup-<version>.exe`) installs both; untick
either one on the *Select Components* page.

- **IC7760 Control** (`icomctl`, version 0.8.x): the IC-7760 program. It's the 0.8.5 code plus the
  S-meter showing TX power while transmitting, and no longer re-reading settings the radio refuses.
  Its settings, logs and captures are where they always were (`Documents\IC7760 Control`).
  - **Radio memory channels** (Radio > *Radio memory channels…*, or *Radio channels…* in the
    Memories panel): reads the IC-7760's own 99 channels and the P1/P2 scan edges over CI-V
    (`1A 00`), lets you edit name (10 characters), frequency, mode, DATA1-3, filter, FM tone/TSQL and
    the SEL mark in a table, and writes back only the changed channels, reading each one back.
    *To program list* copies selected channels into the program's own Memories list;
    *From program list…* puts the program's memories into empty channels. CSV export/import too.
    The record layout comes from the IC-7760 CI-V reference; which half of the DATA/tone byte
    holds which hasn't been checked on a radio yet, so test with a spare channel first.
- **IC-9700 Control** (`ic9700ctl`, version 0.1.x): the IC-9700 program, installed in the
  `IC-9700 Control` subfolder. It has its own settings and `Documents\IC-9700 Control`.
  - **One scope**, which follows the selected band.
  - **Receive controls** act on the selected band.
  - **SUB band:** the program changes only the selected band, as the radio's own panel does, using the
    classic commands `03`/`04`/`05`/`06` and `1A 06` (DATA). It doesn't use `25`/`26`: on the radio, `25 00`
    stayed on MAIN after SUB was selected, and `25 01` was refused. To tune or change the mode of the other
    band, the program selects that band first. When it connects, it reads the unselected band once by selecting
    it briefly. MAIN and SUB can't be on the same band; the program says so instead of exchanging them,
    and M⇄S swaps them.
  - **Memory channels** (Radio > *Memory channels (program the radio)*): reads each band's 99
    channels from the radio over CI-V (`1A 00`, the same format CHIRP uses). You edit them in a table and
    write only the changed ones back, and each written channel is read back to confirm. It edits name,
    frequency, mode, DATA, filter, duplex/offset, tone/TSQL/DTCS and the D-STAR UR/R1/R2 calls, with CSV
    export and import. Each band also has its scan edges (1A/1B, 2A/2B, 3A/3B) and call channels
    (C1/C2) after channel 99, and a Scan column marks channels for select-memory scan. A frequency
    typed into the wrong band's table is offered a channel in the right band. Satellite memories
    aren't covered.
  - **Scan** in each receiver's panel (CI-V `0E`): programmed, fine programmed and ΔF scans (VFO
    mode, ΔF span ±5 kHz-±1 MHz), memory and select-memory scans (memory mode), resume on/off, and
    STOP. Tuning, recalling a channel or VFO/MEM stops a scan. The radio chooses the edge pair.
  - **VFO / MEM** in each receiver's panel (CI-V `07` / `08 <channel>`, on that receiver's band), with
    ◀ ▶ to step through the programmed channels. The **Memories** panel lists the radio's channels for
    the active receiver's band; double-click one to recall it.
  - MAIN and SUB can't be on the same band: the radio itself doesn't allow it.
- **Station banner:** the top row of both programs shows your callsign, name, grid locator and QTH,
  with the LOCAL / UTC clocks on the right. Click it (or Radio > *Station details…*) to change them;
  they are shared, so entering them in one program fills in the other. Hovering shows the grid
  square's latitude and longitude. View > *Station and clocks* hides the row.
- Each program's **Radio** menu can open the other one, and each disconnects without changing anything if
  it finds itself connected to the other radio.

From source: `python -m icomctl` (IC-7760) or `python -m ic9700ctl` (IC-9700); tests are in `tests` and
`tests9700`. The macOS/Linux builds (GitHub Actions) still build only IC7760 Control.

## Licence

GPL-3.0-or-later; the full text is in [LICENSE](LICENSE). Using GPL means we can study and adapt ideas
from other GPL radio software such as AetherSDR and wfview. Any code adapted from them must keep their
copyright notices, and must be credited in the file it's used in and below.

Credits: protocol knowledge from kappanhang (MIT), wfview (GPL-3.0) and AetherSDR (GPL-3.0).

## Run

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m icomctl          # then click "Connect…"
.\.venv\Scripts\python -m icomctl --sim    # start straight into the built-in simulator
```

Linux/macOS: same, with `.venv/bin/python`. On Linux, add yourself to the `dialout` group for USB serial access.

## Build the installed program (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

- `dist\IC7760 Control\IC7760 Control.exe`: the standalone program. It runs without Python installed, and you can copy the whole folder anywhere.
- `dist\installer\IC7760-Control-Setup-<version>.exe`: the installer, built only if
  Inno Setup 6 is installed (`winget install JRSoftware.InnoSetup`). It adds Start Menu shortcuts (normal and demo), an optional desktop shortcut and an uninstaller, and installs per-user without an admin prompt.

Settings are stored per user by Qt. Captures go to `Documents\IC7760 Control\captures`.

## macOS and Linux

Ready-made downloads are on the [Releases](../../releases) page. GitHub builds them automatically for every release (`.github/workflows/build.yml`).

**macOS** (Apple Silicon, macOS 11 or later): open `IC7760-Control-<version>-macOS-arm64.dmg` and drag
*IC7760 Control* into Applications. The app isn't signed with an Apple Developer ID, so the first
time you open it macOS says it can't verify the developer. To allow it, go to **System Settings → Privacy &
Security** and click **Open Anyway**. When asked, allow **Local Network** (needed to reach the radio) and,
if you transmit with the PC microphone, **Microphone**. If *Find radio* doesn't find the radio, type its IP address instead.

**Linux** (x86-64, Ubuntu 22.04 or newer and similar distributions): make the AppImage executable and run it:
```bash
chmod +x IC7760-Control-<version>-Linux-x86_64.AppImage
./IC7760-Control-<version>-Linux-x86_64.AppImage
```
The `.tar.gz` contains the same program as a plain folder. For the USB cable to the radio, add yourself to the
`dialout` group (`sudo usermod -aG dialout $USER`, then log out and back in). Saving the radio password
needs a keyring service such as GNOME Keyring or KWallet; without one, the program asks for the password each time.

To build on a Mac or a Linux PC yourself, run `bash packaging/build_unix.sh` (see the comments at the top of the script for the packages Linux needs).

## Audio (v0.5)

The toolbar at the top of the window:
- **RX audio, Radio / PC / Both.** In *PC* mode the radio speaker is muted by setting both receivers' AF
  gain to 0. Your levels are remembered and put back when you switch modes or disconnect.
- **TX audio** chooses where voice-mode transmit audio comes from: one of the radio's inputs, or the
  PC mic. The app sets the radio's **DATA OFF MOD** to match (PC mic = LAN, or USB on a USB cable), and
  puts the original value back on disconnect. The PC mic is only sent while PTT is on.
  - IC-9700: MIC, ACC, MIC+ACC, USB, MIC+USB, LAN.
  - IC-7760: MIC, USB, LAN. ACC isn't offered yet because its menu value isn't known.
- **Processing…** is PC-side audio processing, like AetherSDR's client audio chain:
  - Receive (what you hear on the PC): equaliser (low cut, high cut, six bands), noise gate, AGC.
  - Transmit (the PC mic): equaliser, noise gate, compressor.
  - Each side has a **BYPASS** that turns every stage off at once.
  - Only the PC speakers and PC mic are processed. Digital programs, decoders and the audio scope
    always get the radio's audio unchanged.
- **● REC** records what you hear on receive and what is sent on transmit to one WAV file in
  Documents\<program>\recordings. Right-click it to open the folder.
- **Audio scope** shows or hides the FFT and oscilloscope.
- **Audio settings…** has:
  - the PC speakers and microphone, and the radio's "USB Audio CODEC" when you connect by USB;
  - the **audio buffer** (60 ms on a LAN; more for Wi-Fi or internet links);
  - **audio boost** (+6 to +18 dB for quiet audio, with peaks rounded off instead of clipping);
  - the **data-mode input** (DATA MOD) for USB-D and the like.

Over the network, audio is the radio's LAN stream: 48 kHz, 16-bit mono.

**Password:** tick *Save password* in the connect dialog. It's stored in Windows Credential Manager
(Keychain on macOS), never in the settings file. *Connect automatically when the program starts*
connects on launch.

## Built-in digital modes (v0.8)

The **Digital** menu opens three panels. Each opens as its own window and can be docked anywhere.
A closed panel doesn't decode, and each has its own **Decode** on/off switch. Set your callsign, grid,
name and QTH first under **Radio > Station details**. Every transmit needs **TX enable** ticked in the
Transmit panel.

- **CW.** The decoder finds the tone itself (*Auto tone*), measures the sending speed as it copies, and has
  a squelch so noise doesn't print. To send, type in the box and press Enter, or tick *As I type* to send
  each word as you finish it. Esc stops. The text goes to the radio's own keyer (CI-V 17) at the speed set
  in the panel, which is the radio's keyer speed. The radio must be in CW. If break-in is off, the app turns
  on semi break-in.
- **RTTY.** 45.45 baud and 170 Hz shift by default; 50/75 baud and other shifts are selectable. *Auto tune*
  finds the two tones. *Rev* swaps mark and space; USB is mirrored automatically. Transmit is AFSK from the
  PC: put the radio in **LSB-D** (there's a button for it). Ctrl+Enter sends the typed text.
- **FT8 / FT4.** Decodes every slot, several passes deep, subtracting each decoded signal so weaker ones
  underneath can be found. Double-click a CQ, or a station calling you, to answer. Tx1–Tx6 are filled in,
  the right T/R period is chosen, and *Enable TX* arms the transmitter. *Auto seq* steps through the QSO
  and stops after 73. A 6-minute watchdog stops a message that never changes.
  - **Clock:** *Sync clock* asks an NTP server how far off the PC clock is and corrects the app's timing.
    Windows' own clock isn't changed. It syncs when the panel opens and every 30 minutes.
  - **RX delay:** *Auto* trims out the radio/network delay so stations show DT ≈ 0.
- **Memory keys F1–F8** in every panel. Click a key or press F1–F8 while the panel has focus. Right-click a
  key to edit it. Fields: `{MYCALL} {MYGRID} {MYNAME} {MYQTH} {CALL} {NAME} {RST} {DXGRID} {UTC}`.
- **TX level** (RTTY, FT): set it so the ALC meter barely moves.
- **FT2** is not included. Its protocol hasn't been published yet: no tone layout, sync pattern or coding
  details. The FT engine is built so it can be added once that's documented.

With the simulator, putting the receiver in CW, LSB-D or USB-D plays demo Morse, RTTY or FT8 signals.

## Logs and troubleshooting

Each run writes a log to `Documents\IC7760 Control\logs` (the last 10 runs are kept). It records the
connection steps, MAIN/SUB changes, and every command the radio rejected (NG) or didn't answer,
as raw CI-V bytes. Passwords are never logged. **Diagnostics** (status bar) shows live link health.

## Display background

View > Display background: world map with a live grey line (the default), world map, plain, or your own
image, each at Subtle, Medium or Strong.

## Connecting the radio

**USB:** connect a USB cable to the IC-7760. The radio shows up as two virtual COM ports; pick the CI-V one.
On the radio, check MENU > SET > Connectors:
- CI-V USB Port: *Unlink from [REMOTE]*
- CI-V USB Baud Rate: 115200
- CI-V Transceive: ON
- CI-V address: must match the app's address field (default `B2`, **check this on your radio**)
- USB SEND/Keying: make sure RTS/DTR are not set to key the transmitter

**Network (TCP bridge):** a PC or Raspberry Pi connected to the radio over USB exposes
the CI-V port over TCP (for example with `ser2net`). This works on a LAN, or over the internet through a VPN.

**Network (Icom LAN, native):** a direct connection to the radio's Ethernet port using Icom's
RS-BA1 UDP protocol (control on 50001, CI-V on 50002). On the radio, set MENU > SET > Network >
Network Control to ON and set up a Network User (name and password). In the app, choose
"Network: Icom LAN", click **Find radio** to search the local network, then enter the user name and password.
The app never stores the password. The CI-V address is detected automatically on connect.
For use over the internet, reach the radio through a VPN rather than opening UDP ports on your router.
Audio streaming (port 50003) is not built yet.

## What's there (v0.1)

| Area | Status |
|---|---|
| CI-V framing / BCD codec, unit tests | done |
| USB serial, TCP bridge, simulator transports | done |
| Icom LAN: radio discovery (Find radio) | done, tested on a real IC-7760 |
| Icom LAN: login + CI-V stream | built and tested against a fake radio; not yet tested on the real radio |
| CI-V address auto-detect (command 19 00) | done |
| Dual MAIN/SUB frequency readouts (scroll a digit to tune it, double-click to type a frequency, click to select the receiver) | done |
| Mode (LSB/USB/CW/CW-R/RTTY/AM/FM) and FIL1–3 | done |
| Dual spectrum + waterfall (CI-V 27 00); click or scroll to tune; span selector | done |
| Meters: S, Po, SWR, ALC, COMP, Vd, Id with peak hold | done |
| AF / RF / SQL / NR / RF power / MIC gain | done |
| Band buttons with per-band memory, SPLIT, M⇄S, PTT with a TX-enable interlock | done |
| The radio's own memory channels: read, edit, write, copy to/from the program's list (1A 00) | done; not yet tested on the radio |

## Roadmap

1. Check the command set against the IC-7760 CI-V Reference Guide (the items marked `VERIFY` in `icomctl/civ.py`), and set the meter calibration from the reference tables.
2. Scope controls: reference level, speed, fixed/scroll mode and edges, hold, and a waterfall colour and contrast menu.
3. Receive functions: NB, NR, notch (auto and manual), twin PBT, IF shift, AGC, preamp/attenuator, digital selector, APF, filter width, VFO A/B within each receiver, RIT/ΔTX, and dual watch.
4. Transmit functions: keyer and CW memories, VOX, compression, monitor, ATU tune, and TX bandwidth.
5. Memory channels, the band stacking register, and a frequency/memory editor.
6. LAN audio streaming (UDP 50003) for remote receive and transmit audio.
7. Packaging is done for Windows (installer), macOS (.dmg) and Linux (AppImage). The macOS and Linux builds still need testing on real machines.

## Layout

```
icomctl/civ.py          protocol, constants, BCD
icomctl/transports.py   Serial / TCP
icomctl/icomlan.py      Icom LAN protocol: discovery, login, CI-V stream
icomctl/simulator.py    fake IC-7760 for development
icomctl/radio.py        RadioController (polling, decoding, Qt signals)
icomctl/ui/             widgets, main window, connection dialog
tests/                  pytest
```
