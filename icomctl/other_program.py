# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Start the other radio's program (IC-9700 Control) from IC7760 Control.

Installed: IC-9700 Control sits in the "IC-9700 Control" subfolder of the install folder.
Built (dist\\): the two program folders sit side by side. From source: python -m ic9700ctl."""
from __future__ import annotations

import sys
from pathlib import Path

NAME = "IC-9700 Control"
PACKAGE = "ic9700ctl"


def command(demo: bool = False) -> tuple[str, list[str]] | None:
    """(program, arguments) that start the other program, or None if it isn't installed."""
    args = ["--demo"] if demo else []
    if not getattr(sys, "frozen", False):
        return sys.executable, ["-m", PACKAGE, *args]
    here = Path(sys.executable).resolve().parent
    exe = NAME + (".exe" if sys.platform == "win32" else "")
    for p in (here / NAME / exe,                      # installed: in a subfolder
              here.parent / NAME / exe):              # dist\: side by side
        if p.exists():
            return str(p), args
    return None


def start(demo: bool = False) -> bool:
    from PySide6.QtCore import QProcess
    cmd = command(demo)
    return bool(cmd) and QProcess.startDetached(cmd[0], cmd[1])
