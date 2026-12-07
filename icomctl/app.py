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
    """Log to Documents\\IC7760 Control\\logs (one file per run, last 10 kept). The log records
    connection steps and every command the radio rejects or ignores - it's the first place
    to look when something on the radio doesn't respond. It never contains passwords."""
    from PySide6.QtCore import QStandardPaths
    docs = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or str(Path.home())
    folder = Path(docs) / "IC7760 Control" / "logs"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        from . import models
        model = models.current()
        old = sorted(folder.glob("icomctl-*.log"), key=lambda p: p.stat().st_mtime)
        for f in old[:-9]:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass        # still open in another window (the other radio)
        path = folder / f"icomctl-{model.key}-{datetime.now():%Y%m%d-%H%M%S}.log"
        logging.basicConfig(filename=path, level=logging.INFO, encoding="utf-8",
                            format="%(asctime)s.%(msecs)03d %(levelname)s %(name)s: %(message)s",
                            datefmt="%H:%M:%S")
        from . import __version__
        lg = logging.getLogger("icomctl")
        lg.info("IC7760 Control %s starting, radio model %s", __version__, model.key)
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
    from PySide6.QtCore import QSettings
    from . import models
    app = QApplication(sys.argv)
    app.setOrganizationName("icomctl")
    # Which radio this window controls: --radio 9700 on the command line (the shortcuts and
    # "Open another radio window" use it), otherwise the one used last (IC-7760 at first).
    shared = QSettings("icomctl", "IC7760 Control - all radios")
    model = models.from_argv(sys.argv) or models.find(shared.value("last_model", "IC-7760")) or models.IC7760
    models.set_current(model)
    shared.setValue("last_model", model.key)
    # each model keeps its own settings (connection, layout, band memory ...); the IC-7760
    # keeps the name it always had, so existing settings carry on
    app.setApplicationName(model.app_name)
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
