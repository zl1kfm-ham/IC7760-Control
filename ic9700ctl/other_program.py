# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Start the other radio's program (IC7760 Control) from IC-9700 Control.

Windows, installed: IC7760 Control.exe sits in the install folder, IC-9700 Control in its
"IC-9700 Control" subfolder; built (dist\\): the two program folders sit side by side.
macOS: IC7760 Control.app next to this app, or in /Applications or ~/Applications.
Linux: the IC7760 Control AppImage or ic7760-control folder next to this one, in
~/Applications or ~/Downloads, or ic7760-control on the PATH.
From source: python -m icomctl."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

NAME = "IC7760 Control"
PACKAGE = "icomctl"
LINUX_NAME = "ic7760-control"  # Linux program folder and file name
APPIMAGE_PREFIX = "IC7760-Control-"  # e.g. IC7760-Control-0.9.1-Linux-x86_64.AppImage
# variables a bundled (AppImage / PyInstaller) parent sets for itself only
_PARENT_ONLY = ("APPIMAGE", "APPDIR", "ARGV0", "OWD")


def _windows(exe: Path) -> Path | None:
    here = exe.parent
    name = NAME + ".exe"
    for p in (here.parent / name,                     # installed: one folder up
              here.parent / NAME / name,              # dist\: side by side
              here / NAME / name):
        if p.exists():
            return p
    return None


def _macos(exe: Path, home: Path) -> Path | None:
    """The other .app: next to this one, then in /Applications and ~/Applications."""
    dirs = []
    if exe.parent.name == "MacOS" and exe.parent.parent.name == "Contents":
        dirs.append(exe.parents[2].parent)          # folder holding this .app
    dirs += [Path("/Applications"), home / "Applications"]
    for d in dirs:
        app = d / (NAME + ".app")
        if (app / "Contents" / "MacOS" / NAME).exists():
            return app
    return None


def _runnable(p: Path) -> bool:
    return p.is_file() and os.access(p, os.X_OK)


def _linux(exe: Path, env: dict, home: Path) -> Path | None:
    """The other program as an AppImage or an unpacked .tar.gz folder: beside this one's
    AppImage or folder, in ~/Applications, or on the PATH."""
    dirs = []
    if env.get("APPIMAGE"):                          # running from an AppImage
        dirs.append(Path(env["APPIMAGE"]).parent)
    else:                                            # unpacked: <dir>/<name>/<name>
        dirs.append(exe.parent.parent)
    dirs += [home / "Applications", home / "Downloads"]
    for d in dirs:
        p = d / LINUX_NAME / LINUX_NAME
        if _runnable(p):
            return p
        try:
            images = sorted(d.glob(APPIMAGE_PREFIX + "*.AppImage"),
                            key=lambda q: q.stat().st_mtime, reverse=True)
        except OSError:
            images = []
        for p in images:
            if _runnable(p):
                return p
    found = shutil.which(LINUX_NAME, path=env.get("PATH"))
    return Path(found) if found else None


def command(demo: bool = False, *, frozen: bool | None = None, platform: str | None = None,
            executable: str | None = None, env: dict | None = None,
            home: Path | None = None) -> tuple[str, list[str]] | None:
    """(program, arguments) that start the other program, or None if it isn't installed."""
    args = ["--demo"] if demo else []
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    platform = sys.platform if platform is None else platform
    executable = sys.executable if executable is None else executable
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if not frozen:
        return executable, ["-m", PACKAGE, *args]
    exe = Path(executable).resolve()
    if platform == "win32":
        p = _windows(exe)
        return (str(p), args) if p else None
    if platform == "darwin":
        app = _macos(exe, home)
        # through LaunchServices, so macOS treats it as a normal app start
        return ("/usr/bin/open", ["-n", str(app), "--args", *args]) if app else None
    p = _linux(exe, env, home)
    return (str(p), args) if p else None


def child_env(env: dict | None = None, *, frozen: bool | None = None,
              platform: str | None = None) -> dict:
    """Environment for the other program: this one's own, minus what the bundle set up
    only for itself (its private library path, its AppImage details)."""
    env = dict(os.environ if env is None else env)
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    platform = sys.platform if platform is None else platform
    if frozen and platform.startswith("linux"):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig is not None:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
        for k in _PARENT_ONLY:
            env.pop(k, None)
    return env


def start(demo: bool = False) -> bool:
    from PySide6.QtCore import QProcess, QProcessEnvironment
    cmd = command(demo)
    if not cmd:
        return False
    proc = QProcess()
    proc.setProgram(cmd[0])
    proc.setArguments(cmd[1])
    qenv = QProcessEnvironment()
    for k, v in child_env().items():
        qenv.insert(k, v)
    proc.setProcessEnvironment(qenv)
    ok = proc.startDetached()
    return bool(ok[0] if isinstance(ok, tuple) else ok)
