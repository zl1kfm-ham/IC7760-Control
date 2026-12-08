# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Entry script for the packaged IC-9700 Control (PyInstaller needs a file, not `-m`)."""
import os
import sys


def _use_bundled_portaudio() -> None:
    """Linux: sounddevice finds PortAudio only through the system library search, so a
    copy packed inside the app would be missed. Point it at the bundled copy first;
    a system PortAudio is still used if the bundle lacks one."""
    if not (getattr(sys, "frozen", False) and sys.platform.startswith("linux")):
        return
    base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    bundled = next((os.path.join(base, n) for n in ("libportaudio.so.2", "libportaudio.so")
                    if os.path.exists(os.path.join(base, n))), None)
    if not bundled:
        return
    import ctypes.util
    original = ctypes.util.find_library
    ctypes.util.find_library = lambda name: bundled if name == "portaudio" else original(name)


_use_bundled_portaudio()

from ic9700ctl.app import main  # noqa: E402

sys.exit(main())
