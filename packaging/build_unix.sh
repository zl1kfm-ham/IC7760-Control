#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds IC7760 Control on macOS or Linux. Run from anywhere:  bash packaging/build_unix.sh
#   macOS -> dist/release/IC7760-Control-<version>-macOS-arm64.dmg (or -x86_64)
#   Linux -> dist/release/IC7760-Control-<version>-Linux-x86_64.AppImage and .tar.gz
# Linux needs PortAudio and the Qt xcb libraries on the build machine, e.g. on Ubuntu:
#   sudo apt install libportaudio2 libxcb-cursor0 libxkbcommon-x11-0 libegl1 fuse3
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
if [ ! -x .venv-build/bin/python ]; then
    "$PY" -m venv .venv-build
fi
VPY=.venv-build/bin/python
"$VPY" -m pip install --upgrade pip >/dev/null
"$VPY" -m pip install -r requirements.txt pyinstaller pillow

VERSION=$("$VPY" -c "import icomctl; print(icomctl.__version__)")
ARCH=$(uname -m)
echo "Building IC7760 Control $VERSION for $(uname -s) $ARCH"

"$VPY" -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging/ic7760.spec
mkdir -p dist/release

case "$(uname -s)" in
Darwin)
    STAGE=dist/dmg
    rm -rf "$STAGE"; mkdir -p "$STAGE"
    cp -R "dist/IC7760 Control.app" "$STAGE/"
    ln -s /Applications "$STAGE/Applications"          # drag-to-install target
    OUT="dist/release/IC7760-Control-$VERSION-macOS-$ARCH.dmg"
    rm -f "$OUT"
    hdiutil create -volname "IC7760 Control $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$OUT"
    ;;
Linux)
    # plain archive
    tar -C dist -czf "dist/release/IC7760-Control-$VERSION-Linux-$ARCH.tar.gz" ic7760-control
    # AppImage: one file that runs on most distributions
    APPDIR=dist/AppDir
    rm -rf "$APPDIR"; mkdir -p "$APPDIR/opt"
    cp -R dist/ic7760-control "$APPDIR/opt/"
    cp packaging/icon.png "$APPDIR/ic7760-control.png"
    cat > "$APPDIR/ic7760-control.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=IC7760 Control
Comment=Control software for the Icom IC-7760
Exec=ic7760-control
Icon=ic7760-control
Categories=Utility;HamRadio;
Terminal=false
EOF
    cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/opt/ic7760-control/ic7760-control" "$@"
EOF
    chmod +x "$APPDIR/AppRun"
    TOOL=build/appimagetool
    if [ ! -x "$TOOL" ]; then
        mkdir -p build
        curl -fsSL -o "$TOOL" \
            "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"
        chmod +x "$TOOL"
    fi
    APPIMAGE_EXTRACT_AND_RUN=1 ARCH="$ARCH" "$TOOL" --no-appstream "$APPDIR" \
        "dist/release/IC7760-Control-$VERSION-Linux-$ARCH.AppImage"
    ;;
*)
    echo "Use packaging/build.ps1 on Windows"; exit 1 ;;
esac

ls -l dist/release
