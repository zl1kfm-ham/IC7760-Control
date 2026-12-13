# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding the other radio's program on Windows, macOS and Linux (both directions)."""
import sys

import pytest

import ic9700ctl.other_program as from_9700
import icomctl.other_program as from_7760

# (module, this program's Windows/macOS name, Linux name, AppImage prefix)
SIDES = [(from_7760, "IC7760 Control", "ic7760-control", "IC7760-Control-"),
         (from_9700, "IC-9700 Control", "ic9700-control", "IC-9700-Control-")]


def _file(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"")
    p.chmod(0o755)              # a real program is runnable
    return p


def _run(mod, platform, exe, home, env=None, demo=False):
    return mod.command(demo, frozen=True, platform=platform, executable=str(exe),
                       env=env or {"PATH": ""}, home=home)


@pytest.mark.parametrize("mod,me,_l,_p", SIDES)
def test_macos_side_by_side(tmp_path, mod, me, _l, _p):
    exe = _file(tmp_path / "Apps" / f"{me}.app" / "Contents" / "MacOS" / me)
    other = mod.NAME
    _file(tmp_path / "Apps" / f"{other}.app" / "Contents" / "MacOS" / other)
    prog, args = _run(mod, "darwin", exe, tmp_path / "home", demo=True)
    assert prog == "/usr/bin/open"
    assert args == ["-n", str(tmp_path / "Apps" / f"{other}.app"), "--args", "--demo"]


@pytest.mark.parametrize("mod,me,_l,_p", SIDES)
def test_macos_home_applications(tmp_path, mod, me, _l, _p):
    exe = _file(tmp_path / "Downloads" / f"{me}.app" / "Contents" / "MacOS" / me)
    home = tmp_path / "home"
    _file(home / "Applications" / f"{mod.NAME}.app" / "Contents" / "MacOS" / mod.NAME)
    prog, args = _run(mod, "darwin", exe, home)
    assert args == ["-n", str(home / "Applications" / f"{mod.NAME}.app"), "--args"]


@pytest.mark.parametrize("mod,me,_l,_p", SIDES)
def test_macos_missing(tmp_path, mod, me, _l, _p):
    exe = _file(tmp_path / f"{me}.app" / "Contents" / "MacOS" / me)
    assert _run(mod, "darwin", exe, tmp_path / "home") is None


@pytest.mark.parametrize("mod,_m,lname,_p", SIDES)
def test_linux_unpacked_side_by_side(tmp_path, mod, _m, lname, _p):
    exe = _file(tmp_path / lname / lname)
    other = _file(tmp_path / mod.LINUX_NAME / mod.LINUX_NAME)
    assert _run(mod, "linux", exe, tmp_path / "home", demo=True) == (str(other), ["--demo"])


@pytest.mark.parametrize("mod,_m,lname,prefix", SIDES)
def test_linux_appimage_beside_appimage(tmp_path, mod, _m, lname, prefix):
    mount = _file(tmp_path / "mnt" / "opt" / lname / lname)        # inside the AppImage
    mine = _file(tmp_path / "Apps" / f"{prefix}1.0-Linux-x86_64.AppImage")
    other = _file(tmp_path / "Apps" / f"{mod.APPIMAGE_PREFIX}0.5-Linux-x86_64.AppImage")
    env = {"APPIMAGE": str(mine), "PATH": ""}
    assert _run(mod, "linux", mount, tmp_path / "home", env) == (str(other), [])


@pytest.mark.parametrize("mod,_m,lname,_p", SIDES)
def test_linux_home_applications_and_path(tmp_path, mod, _m, lname, _p):
    exe = _file(tmp_path / "a" / lname / lname)
    home = tmp_path / "home"
    assert _run(mod, "linux", exe, home) is None
    img = _file(home / "Applications" / f"{mod.APPIMAGE_PREFIX}9-Linux-x86_64.AppImage")
    assert _run(mod, "linux", exe, home) == (str(img), [])


def test_linux_child_environment_drops_bundle_settings():
    env = {"LD_LIBRARY_PATH": "/tmp/_MEI/x", "LD_LIBRARY_PATH_ORIG": "/usr/local/lib",
           "APPIMAGE": "/a/x.AppImage", "APPDIR": "/tmp/.mount", "HOME": "/home/u"}
    out = from_7760.child_env(env, frozen=True, platform="linux")
    assert out == {"LD_LIBRARY_PATH": "/usr/local/lib", "HOME": "/home/u"}
    out = from_9700.child_env({"LD_LIBRARY_PATH": "/tmp/_MEI/x"}, frozen=True, platform="linux")
    assert out == {}
    # Windows, macOS and running from source: unchanged
    assert from_7760.child_env(env, frozen=True, platform="win32") == env
    assert from_9700.child_env(env, frozen=False, platform="linux") == env


@pytest.mark.parametrize("mod,me,_l,_p", SIDES)
def test_windows_unchanged(tmp_path, mod, me, _l, _p):
    if mod is from_7760:      # installed: IC-9700 Control in a subfolder
        exe = _file(tmp_path / f"{me}.exe")
        other = _file(tmp_path / mod.NAME / f"{mod.NAME}.exe")
    else:                     # installed: IC7760 Control.exe one folder up
        exe = _file(tmp_path / me / f"{me}.exe")
        other = _file(tmp_path / f"{mod.NAME}.exe")
    assert _run(mod, "win32", exe, tmp_path / "home") == (str(other), [])


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no 'runnable' file flag")
def test_linux_skips_files_that_cannot_run(tmp_path):
    exe = _file(tmp_path / "ic7760-control" / "ic7760-control")
    other = _file(tmp_path / "ic9700-control" / "ic9700-control")
    other.chmod(0o644)          # e.g. an AppImage downloaded without chmod +x
    assert _run(from_7760, "linux", exe, tmp_path / "home") is None
