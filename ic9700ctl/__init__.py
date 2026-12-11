# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""ic9700ctl - IC-9700 Control: cross-platform control software for the Icom IC-9700.

A separate program from IC7760 Control (package icomctl), so work on one radio can never
break the other. It started as a copy of the 0.9.0 two-radio code."""
from pathlib import Path

__version__ = "0.4.0"
APP_TITLE = "IC-9700 Control"


def DOCS_FOLDER() -> Path:
    """Documents\\IC-9700 Control: logs, captures (apart from IC7760 Control's)."""
    from PySide6.QtCore import QStandardPaths
    docs = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or str(Path.home())
    return Path(docs) / APP_TITLE
