# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Light and dark themes.

The named colours below are shared QColor objects: painted widgets keep references
to them, and switching theme rewrites them in place and repaints, so nothing has to
be rebuilt. Status colours (red TX, green/amber/red meter zones) and the waterfall
colour maps are the same in both themes.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

THEMES = {
    "Dark": {
        "window": "#0b1120", "panel": "#0f172a", "raised": "#1e293b", "border": "#334155",
        "text": "#e2e8f0", "dim": "#94a3b8", "bright": "#f8fafc", "scope_bg": "#020617",
        "grid": (255, 255, 255, 28), "accent": "#38bdf8", "sub": "#fbbf24",
        "hover": "#273449", "checked": "#0369a1", "checked_border": "#38bdf8",
        "title": "#111827", "menu": "#0f172a",
    },
    "Light": {
        "window": "#e8edf3", "panel": "#ffffff", "raised": "#dde4ec", "border": "#b6c2d1",
        "text": "#0f172a", "dim": "#526077", "bright": "#020617", "scope_bg": "#f7f9fc",
        "grid": (15, 23, 42, 34), "accent": "#0369a1", "sub": "#b45309",
        "hover": "#cfd8e3", "checked": "#0284c7", "checked_border": "#0369a1",
        "title": "#d3dbe5", "menu": "#ffffff",
    },
}

# shared colour objects (updated in place by Theme.apply)
WINDOW, PANEL, RAISED, BORDER = QColor(), QColor(), QColor(), QColor()
TEXT, DIM, BRIGHT, SCOPE_BG, GRID = QColor(), QColor(), QColor(), QColor(), QColor()
ACCENT, SUB_ACCENT = QColor(), QColor()
_NAMED = {"window": WINDOW, "panel": PANEL, "raised": RAISED, "border": BORDER, "text": TEXT,
          "dim": DIM, "bright": BRIGHT, "scope_bg": SCOPE_BG, "grid": GRID, "accent": ACCENT,
          "sub": SUB_ACCENT}

STYLE = """
QWidget {{ font-size: 13px; }}
QGroupBox {{ border: 1px solid {raised}; border-radius: 6px; margin-top: 14px; padding: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {dim}; }}
QPushButton {{ background: {raised}; border: 1px solid {border}; border-radius: 4px; padding: 5px 8px; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:checked {{ background: {checked}; border-color: {checked_border}; color: #ffffff; }}
QPushButton:disabled {{ color: {dim}; }}
QPushButton#ptt {{ font-weight: bold; font-size: 16px; }}
QDockWidget {{ color: {dim}; }}
QDockWidget::title {{ background: {title}; padding: 3px 8px; border-bottom: 1px solid {raised}; }}
QMainWindow::separator {{ background: {window}; width: 4px; height: 4px; }}
QMainWindow::separator:hover {{ background: {accent}; }}
QMenuBar {{ background: {window}; }} QMenuBar::item:selected {{ background: {raised}; }}
QMenu {{ background: {menu}; border: 1px solid {border}; }} QMenu::item:selected {{ background: {checked}; color: #ffffff; }}
QToolBar {{ background: transparent; border: none; spacing: 4px; padding: 2px 4px; }}
QPushButton#ptt:checked {{ background: #b91c1c; border-color: #ef4444; }}
QSlider::groove:horizontal {{ height: 4px; background: {border}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; margin: -6px 0; border-radius: 7px; background: {accent}; }}
"""


def _set(c: QColor, v) -> None:
    c.setRgba(QColor(*v).rgba() if isinstance(v, tuple) else QColor(v).rgba())


for _k, _c in _NAMED.items():       # valid colours from import time (dark until a theme loads)
    _set(_c, THEMES["Dark"][_k])


class Theme(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        name = QSettings().value("ui/theme", "Dark")
        self.name = name if name in THEMES else "Dark"
        self._load_colours()

    def _load_colours(self) -> None:
        t = THEMES[self.name]
        for key, c in _NAMED.items():
            _set(c, t[key])

    @property
    def is_dark(self) -> bool:
        return self.name == "Dark"

    def apply(self, app: QApplication | None = None) -> None:
        """Colours, Qt palette and style sheet for the current theme."""
        app = app or QApplication.instance()
        self._load_colours()
        t = THEMES[self.name]
        app.setStyle("Fusion")
        pal = QPalette()
        for role, key in [(QPalette.Window, "window"), (QPalette.WindowText, "text"),
                          (QPalette.Base, "panel"), (QPalette.AlternateBase, "raised"),
                          (QPalette.Text, "text"), (QPalette.Button, "raised"),
                          (QPalette.ButtonText, "text"), (QPalette.Highlight, "checked"),
                          (QPalette.ToolTipBase, "raised"), (QPalette.ToolTipText, "text"),
                          (QPalette.PlaceholderText, "dim")]:
            pal.setColor(role, QColor(t[key]))
        pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
        pal.setColor(QPalette.Disabled, QPalette.Text, QColor(t["dim"]))
        pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(t["dim"]))
        pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(t["dim"]))
        app.setPalette(pal)
        app.setStyleSheet(STYLE.format(**{k: v for k, v in t.items() if isinstance(v, str)}))

    def set(self, name: str) -> None:
        if name not in THEMES or name == self.name:
            return
        self.name = name
        QSettings().setValue("ui/theme", name)
        self.apply()
        for w in QApplication.allWidgets():
            w.update()
        self.changed.emit()


_instance: Theme | None = None


def theme() -> Theme:
    global _instance
    if _instance is None:
        _instance = Theme()
    return _instance
