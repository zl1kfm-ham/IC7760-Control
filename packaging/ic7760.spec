# -*- mode: python ; coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# PyInstaller build for macOS and Linux (Windows uses packaging/build.ps1).
#   pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/ic7760.spec
# macOS -> dist/IC7760 Control.app      Linux -> dist/ic7760-control/ic7760-control
import glob
import os
import sys

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, ROOT)
from icomctl import __version__  # noqa: E402

MAC = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")
NAME = "IC7760 Control" if MAC else "ic7760-control"

datas = [(os.path.join(ROOT, "icomctl", "resources"), "icomctl/resources"),
         (os.path.join(ROOT, "LICENSE"), ".")]
binaries = []
hiddenimports = ["keyring.backends.macOS", "keyring.backends.SecretService"]
for pkg in ("sounddevice", "_sounddevice_data"):
    try:
        d, b, h = collect_all(pkg)
        datas += d; binaries += b; hiddenimports += h
    except Exception:
        pass        # _sounddevice_data only exists on macOS/Windows

if LINUX:
    # sounddevice has no bundled PortAudio on Linux: ship the build machine's copy
    # (its libjack/libasound dependencies come along); launcher.py points sounddevice at it
    # (no recursive glob of /usr/lib: symlink loops there make it run forever)
    import subprocess
    libs = []
    try:
        out = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, timeout=30).stdout
        libs = [ln.split("=>")[-1].strip() for ln in out.splitlines()
                if "libportaudio.so.2 " in ln and "=>" in ln]
    except Exception:
        pass
    libs += [p for d in ("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu",
                         "/usr/lib64", "/usr/lib", "/lib/x86_64-linux-gnu")
             for p in glob.glob(os.path.join(d, "libportaudio.so.2"))]
    libs = [p for p in libs if os.path.exists(p)]
    if not libs:
        raise SystemExit("libportaudio.so.2 not found - install libportaudio2 first")
    binaries.append((libs[0], "."))

a = Analysis(
    [os.path.join(ROOT, "packaging", "launcher.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    # macOS: PNG converted to .icns (needs Pillow); Linux uses the .desktop icon instead
    icon=os.path.join(ROOT, "packaging", "icon.png") if MAC else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME)

if MAC:
    app = BUNDLE(
        coll,
        name="IC7760 Control.app",
        icon=os.path.join(ROOT, "packaging", "icon.png"),
        bundle_identifier="io.github.zl1kfm-ham.ic7760control",
        version=__version__,
        info_plist={
            "CFBundleName": "IC7760 Control",
            "CFBundleDisplayName": "IC7760 Control",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            # without these macOS silently blocks the radio connection and the PC mic
            "NSLocalNetworkUsageDescription":
                "IC7760 Control connects to your Icom IC-7760 over your local network.",
            "NSMicrophoneUsageDescription":
                "IC7760 Control sends your microphone audio to the radio when you transmit "
                "with the PC microphone.",
        },
    )
