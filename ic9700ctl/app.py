# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Application entry point."""
from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

def apply_theme(app: QApplication) -> None:
    from .ui.theme import theme
    theme().apply(app)

def setup_logging() -> Path | None:
    """Log to Documents\\IC-9700 Control\\logs (one file per run, last 10 kept). The log records
    connection steps and every command the radio rejects or ignores - it's the first place
    to look when something on the radio doesn't respond. It never contains passwords."""
    from . import DOCS_FOLDER
    folder = DOCS_FOLDER() / "logs"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        from . import models
        model = models.current()
        old = sorted(folder.glob("ic9700ctl-*.log"), key=lambda p: p.stat().st_mtime)
        for f in old[:-9]:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
        path = folder / f"ic9700ctl-{datetime.now():%Y%m%d-%H%M%S}.log"
        logging.basicConfig(filename=path, level=logging.INFO, encoding="utf-8",
                            format="%(asctime)s.%(msecs)03d %(levelname)s %(name)s: %(message)s",
                            datefmt="%H:%M:%S")
        from . import __version__
        lg = logging.getLogger("icomctl")
        lg.info("IC-9700 Control %s starting", __version__)
        try:
            import sounddevice as sd
            lg.info("audio: %d devices, default in/out %s", len(sd.query_devices()), sd.default.device)
        except Exception as e:
            lg.warning("audio unavailable: %s", e)
        from . import credentials
        lg.info("password store: %s", "available" if credentials.available() else "NOT available")
        return path
    except OSError:
        return None


def main() -> int:
    from . import models
    app = QApplication(sys.argv)
    app.setOrganizationName("icomctl")
    # IC-9700 Control is its own program: always the IC-9700, with its own settings
    # ("IC-9700 Control", the same ones the 0.9.0 test builds used)
    models.set_current(models.IC9700)
    app.setApplicationName(models.IC9700.app_name)
    setup_logging()
    apply_theme(app)
    icon = Path(__file__).parent / "resources" / "icon.png"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))

    from .ui.main_window import MainWindow
    w = MainWindow()
    w.show()
    if "--sim" in sys.argv or "--demo" in sys.argv:
        w.start_demo()
    else:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(300, w.try_autoconnect)   # after the window has painted
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
