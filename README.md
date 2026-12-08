# IC-7760 Control (icomctl)

Cross-platform (Windows / Linux / macOS) control software for the Icom IC-7760 and IC-9700,
written in Python with Qt (PySide6).

## Two radios: IC-7760 and IC-9700 (v0.9)

Each window controls one radio. To run both radios at once, open a second window. Each window
keeps its own settings, layout, band memory and connection.

- **Start menu:** *IC7760 Control* opens the IC-7760, and *IC-9700 Control* opens the IC-9700. Each also
  has a demo shortcut.
- **Radio > Open another radio window:** opens the other radio (or its demo) in a new window.
- **Radio > This window's radio:** switches this window to the other model.
- **Command line:** `--radio IC-9700` or `--radio IC-7760` (add `--demo` for no radio). Without
  `--radio`, the program opens the radio used last.
- If the radio that answers is not the one the window is set up for (for example, an IC-9700 on an
  IC-7760 window), the program offers to open the right window.

How the IC-9700 differs from the IC-7760. These details come from wfview's IC-9700 model file and are not yet checked on a real radio:
- Bands are 2 m, 70 cm and 23 cm, and DV and DD modes are added. Power is shown as 100 / 75 / 10 W per band.
- **The receive controls (AF, RF, SQL, NB, NR, preamp, ATT, width and so on) work on the selected band only.** The IC-9700 has no
  per-receiver commands, so the other receiver's controls are greyed out until you click its frequency display.
- **One scope.** The window shows one full-width scope for the selected band. Click the MAIN or SUB frequency display to switch it.
- SUB is always on, so there's no SUB RX switch. There is also no ΔTX and no ATU, and RIT goes up to ±999 Hz.
- PC mic / PC audio uses the IC-9700's own DATA OFF MOD and DATA MOD menu items.
- CI-V address A2 (the IC-7760 is B2). The CAT ports for WSJT-X etc. default to 4534 (MAIN) and 4535 (SUB), so they don't clash with
  the IC-7760 window on 4532/4533.

A copy of the last IC-7760-only version (0.8.5) is kept on the `ic7760-only-0.8.5` branch and in
release v0.8.5.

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
- **TX audio, Radio mic / PC mic.** The app sets the radio's **DATA OFF MOD** to MIC, or to LAN (USB on a
  USB cable). The radio's original value is restored on disconnect. The PC mic is only sent while PTT is on.
- **Audio scope** shows or hides the FFT and oscilloscope. **Audio devices…** picks the PC speakers and
  microphone, and the radio's "USB Audio CODEC" when you connect by USB.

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
