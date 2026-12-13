#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds IC7760 Control and IC-9700 Control on macOS or Linux. Run from anywhere:
#   bash packaging/build_unix.sh
#   macOS -> dist/release/IC7760-Control-<version>-macOS-arm64.dmg (or -x86_64)
#            dist/release/IC-9700-Control-<version>-macOS-arm64.dmg
#   Linux -> dist/release/IC7760-Control-<version>-Linux-x86_64.AppImage and .tar.gz
#            dist/release/IC-9700-Control-<version>-Linux-x86_64.AppImage and .tar.gz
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

ARCH=$(uname -m)
case "$(uname -s)" in Darwin|Linux) ;; *) echo "Use packaging/build.ps1 on Windows"; exit 1 ;; esac
mkdir -p dist/release

# build_one <ICOM_APP> <package> <title> <file prefix> <Linux name> <description>
build_one() {
    local APPSEL="$1" PKG="$2" TITLE="$3" PREFIX="$4" LNAME="$5" DESC="$6"
    local VERSION
    VERSION=$("$VPY" -c "import $PKG; print($PKG.__version__)")
    echo "Building $TITLE $VERSION for $(uname -s) $ARCH"
    ICOM_APP="$APPSEL" "$VPY" -m PyInstaller --noconfirm --clean --distpath dist \
        --workpath "build/$LNAME" packaging/ic7760.spec

    case "$(uname -s)" in
    Darwin)
        local STAGE="dist/dmg-$LNAME"
        rm -rf "$STAGE"; mkdir -p "$STAGE"
        cp -R "dist/$TITLE.app" "$STAGE/"
        ln -s /Applications "$STAGE/Applications"          # drag-to-install target
        local OUT="dist/release/$PREFIX-$VERSION-macOS-$ARCH.dmg"
        rm -f "$OUT"
        hdiutil create -volname "$TITLE $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$OUT"
        ;;
    Linux)
        # plain archive
        tar -C dist -czf "dist/release/$PREFIX-$VERSION-Linux-$ARCH.tar.gz" "$LNAME"
        # AppImage: one file that runs on most distributions
        local APPDIR="dist/AppDir-$LNAME"
        rm -rf "$APPDIR"; mkdir -p "$APPDIR/opt"
        cp -R "dist/$LNAME" "$APPDIR/opt/"
        cp packaging/icon.png "$APPDIR/$LNAME.png"
        cat > "$APPDIR/$LNAME.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$TITLE
Comment=$DESC
Exec=$LNAME
Icon=$LNAME
Categories=Utility;HamRadio;
Terminal=false
EOF
        cat > "$APPDIR/AppRun" <<EOF
#!/bin/sh
HERE="\$(dirname "\$(readlink -f "\$0")")"
exec "\$HERE/opt/$LNAME/$LNAME" "\$@"
EOF
        chmod +x "$APPDIR/AppRun"
        local TOOL=build/appimagetool
        if [ ! -x "$TOOL" ]; then
            mkdir -p build
            curl -fsSL -o "$TOOL" \
                "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"
            chmod +x "$TOOL"
        fi
        APPIMAGE_EXTRACT_AND_RUN=1 ARCH="$ARCH" "$TOOL" --no-appstream "$APPDIR" \
            "dist/release/$PREFIX-$VERSION-Linux-$ARCH.AppImage"
        ;;
    esac
}

build_one 7760 icomctl  "IC7760 Control"  IC7760-Control  ic7760-control \
    "Control software for the Icom IC-7760"
build_one 9700 ic9700ctl "IC-9700 Control" IC-9700-Control ic9700-control \
    "Control software for the Icom IC-9700"

ls -l dist/release
