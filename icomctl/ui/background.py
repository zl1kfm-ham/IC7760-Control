# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Panel backgrounds: a subtle world map (with an optional live grey line), plain, or a
user-chosen image. One shared instance; panels repaint when it changes.

The map is drawn from simplified continent outlines written for this project
(equirectangular, a few dozen points per continent) - deliberately coarse so it
stays a quiet backdrop behind the readouts rather than a cartographic map.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF

STYLES = ["World map + grey line", "World map", "Plain", "Custom image"]
INTENSITY = {"Subtle": 1.0, "Medium": 1.6, "Strong": 2.4}

# (lon, lat) outlines
CONTINENTS = [
    # North America
    [(-168, 65), (-162, 70), (-140, 70), (-125, 70), (-110, 73), (-95, 72), (-82, 73), (-80, 63),
     (-90, 60), (-94, 58), (-85, 55), (-79, 52), (-77, 58), (-65, 60), (-62, 55), (-56, 52), (-60, 46),
     (-66, 44), (-70, 42), (-75, 38), (-76, 35), (-81, 31), (-80, 25), (-82, 27), (-84, 30), (-90, 29),
     (-97, 27), (-97, 22), (-92, 18), (-87, 21), (-88, 16), (-83, 10), (-79, 9), (-80, 7), (-85, 10),
     (-92, 14), (-100, 17), (-106, 23), (-110, 30), (-112, 24), (-117, 32), (-121, 35), (-124, 40),
     (-124, 48), (-130, 55), (-138, 59), (-150, 60), (-158, 57), (-165, 55), (-160, 58), (-165, 62)],
    # South America
    [(-80, 8), (-75, 11), (-62, 11), (-52, 5), (-50, 0), (-35, -5), (-38, -13), (-40, -22), (-48, -26),
     (-53, -34), (-58, -38), (-62, -40), (-65, -45), (-68, -50), (-69, -55), (-74, -52), (-73, -45),
     (-72, -35), (-71, -25), (-70, -18), (-76, -14), (-81, -5), (-80, 0), (-77, 4)],
    # Eurasia
    [(-10, 36), (-9, 43), (-2, 44), (-5, 48), (2, 51), (5, 53), (8, 57), (5, 62), (14, 66), (20, 70),
     (28, 71), (40, 67), (44, 68), (60, 69), (70, 73), (80, 73), (100, 77), (110, 76), (130, 72),
     (140, 72), (160, 70), (170, 70), (180, 68), (180, 65), (170, 60), (163, 58), (162, 54), (156, 51),
     (155, 58), (143, 59), (140, 54), (135, 44), (130, 42), (129, 35), (127, 38), (122, 40), (119, 38),
     (122, 31), (120, 26), (110, 21), (108, 16), (109, 12), (105, 9), (102, 13), (100, 8), (103, 1),
     (98, 8), (98, 16), (94, 17), (92, 22), (87, 22), (80, 15), (77, 8), (73, 17), (70, 22), (66, 25),
     (57, 25), (56, 27), (50, 30), (48, 29), (51, 24), (56, 24), (59, 22), (55, 17), (52, 16), (44, 12),
     (42, 15), (39, 21), (35, 28), (32, 31), (35, 36), (28, 37), (26, 40), (23, 40), (23, 37), (20, 40),
     (19, 42), (14, 45), (12, 44), (16, 41), (18, 40), (16, 38), (12, 38), (10, 44), (5, 43), (3, 43),
     (-1, 37), (-6, 36)],
    # Africa
    [(-17, 21), (-17, 15), (-15, 10), (-8, 4), (5, 4), (9, 4), (10, -1), (13, -6), (12, -17), (15, -27),
     (18, -34), (25, -34), (32, -29), (35, -24), (40, -15), (40, -10), (42, -1), (51, 11), (43, 12),
     (38, 18), (33, 28), (32, 31), (25, 32), (20, 31), (10, 35), (11, 37), (3, 37), (-6, 36), (-10, 30),
     (-13, 27)],
    # Australia
    [(114, -22), (114, -34), (118, -35), (124, -33), (131, -31), (138, -35), (141, -38), (147, -39),
     (150, -37), (153, -31), (153, -25), (146, -19), (142, -11), (141, -17), (136, -12), (130, -12),
     (126, -14), (122, -18)],
    # Greenland, Iceland, UK, Ireland
    [(-73, 78), (-60, 82), (-30, 83), (-20, 80), (-20, 72), (-25, 68), (-40, 65), (-43, 60), (-50, 62),
     (-55, 67), (-60, 75)],
    [(-24, 64), (-14, 64), (-14, 66.5), (-22, 66.5)],
    [(-5, 50), (1, 51), (2, 53), (-2, 56), (-2, 58), (-5, 58.5), (-6, 56), (-3, 54), (-5, 52)],
    [(-10, 52), (-6, 52), (-6, 55), (-8, 55), (-10, 54)],
    # Japan, Madagascar, New Zealand, Sumatra, Borneo, New Guinea
    [(130, 31), (132, 34), (136, 34), (140, 35), (142, 40), (141, 45), (144, 44), (140, 41), (139, 38),
     (136, 36), (133, 35), (130, 33)],
    [(44, -25), (47, -25), (50, -15), (49, -12), (44, -17)],
    [(167, -46), (172, -41), (174, -41), (178, -38), (173, -35), (175, -40), (171, -44)],
    [(95, 5), (98, 4), (106, -6), (102, -4)],
    [(109, 1), (117, 7), (119, 1), (116, -4), (110, -3)],
    [(131, -1), (141, -3), (150, -10), (141, -9), (134, -4)],
    # Antarctica
    [(-180, -70), (-120, -73), (-60, -64), (0, -70), (60, -67), (120, -66), (180, -70), (180, -90),
     (-180, -90)],
]


def subsolar_point(when: datetime) -> tuple[float, float]:
    """Approximate sun position (lon, lat in degrees) - plenty for a grey line."""
    doy = when.timetuple().tm_yday
    hours = when.hour + when.minute / 60 + when.second / 3600
    decl = 23.44 * math.sin(math.radians(360 * (284 + doy) / 365))
    lon = -15.0 * (hours - 12.0)
    return lon, decl


def night_mask(w: int, h: int, when: datetime) -> np.ndarray:
    """0..1 darkness per pixel of an equirectangular map, with a soft twilight band."""
    slon, sdec = (math.radians(v) for v in subsolar_point(when))
    lon = np.radians(np.linspace(-180, 180, w))[None, :]
    lat = np.radians(np.linspace(90, -90, h))[:, None]
    cosz = np.sin(lat) * math.sin(sdec) + np.cos(lat) * math.cos(sdec) * np.cos(lon - slon)
    return np.clip((0.08 - cosz) / 0.16, 0.0, 1.0)   # ~±9° of twilight


class Background(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        s = QSettings()
        self.style = s.value("background/style", STYLES[0])
        self.intensity = s.value("background/intensity", "Subtle")
        self.custom_path = s.value("background/custom", "")
        self.in_spectrum = s.value("background/in_spectrum", True) in (True, "true")
        self._cache: dict[tuple, QPixmap] = {}
        self._custom: QPixmap | None = None
        self._load_custom()
        t = QTimer(self)            # move the grey line along
        t.timeout.connect(self._tick)
        t.start(60_000)

    def set_style(self, style: str, custom_path: str | None = None) -> None:
        self.style = style
        if custom_path is not None:
            self.custom_path = custom_path
            self._load_custom()
        s = QSettings()
        s.setValue("background/style", style)
        s.setValue("background/custom", self.custom_path)
        self._cache.clear()
        self.changed.emit()

    def set_intensity(self, name: str) -> None:
        self.intensity = name
        QSettings().setValue("background/intensity", name)
        self._cache.clear()
        self.changed.emit()

    def _load_custom(self) -> None:
        self._custom = QPixmap(self.custom_path) if self.custom_path else None
        if self._custom is not None and self._custom.isNull():
            self._custom = None

    def _tick(self) -> None:
        if self.style == STYLES[0]:
            self._cache.clear()
            self.changed.emit()

    # ------------------------------------------------------------ painting
    def paint(self, p: QPainter, rect: QRectF, tint: QColor) -> None:
        """Fill rect with the background, cropped to cover it (centred)."""
        if self.style == "Plain" or (self.style == "Custom image" and self._custom is None):
            return
        size = QSize(max(1, int(rect.width())), max(1, int(rect.height())))
        from .theme import theme
        key = (self.style, self.intensity, size.width(), size.height(), tint.rgb(), theme().name)
        pm = self._cache.get(key)
        if pm is None:
            pm = self._render(size, tint)
            if len(self._cache) > 16:
                self._cache.clear()
            self._cache[key] = pm
        p.drawPixmap(rect.topLeft(), pm)

    def paint_window_aligned(self, p: QPainter, widget, tint: QColor) -> None:
        """Paint the part of the window-wide map that lies under `widget`, so a
        child display (e.g. the spectrum) continues the main window's map seamlessly."""
        win = widget.window()
        off = widget.mapTo(win, widget.rect().topLeft())
        self.paint(p, QRectF(-off.x(), -off.y(), win.width(), win.height()), tint)

    def set_in_spectrum(self, on: bool) -> None:
        self.in_spectrum = on
        QSettings().setValue("background/in_spectrum", on)
        self.changed.emit()

    def _render(self, size: QSize, tint: QColor) -> QPixmap:
        k = INTENSITY.get(self.intensity, 0.45)
        pm = QPixmap(size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        if self.style == "Custom image":
            src = self._custom.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            p.setOpacity(0.35 * k)
            p.drawPixmap((size.width() - src.width()) // 2, (size.height() - src.height()) // 2, src)
            p.end()
            return pm
        # world map: the full 2:1 map scaled to cover the panel width, centred vertically
        mw = size.width()
        mh = mw / 2
        if mh < size.height():       # tall panel: cover height instead
            mh = size.height(); mw = mh * 2
        # wide, short panels show a band of latitudes: centre it on ~20°N, where most
        # of the populated land is, while still covering the panel top to bottom
        oy = size.height() / 2 - (90 - 20) / 180 * mh
        oy = min(0.0, max(size.height() - mh, oy))
        ox = (size.width() - mw) / 2

        def pt(lon, lat):
            return QPointF(ox + (lon + 180) / 360 * mw, oy + (90 - lat) / 180 * mh)

        # graticule every 30 degrees
        grid = QColor(tint); grid.setAlphaF(0.10 * k)
        p.setPen(QPen(grid, 1))
        for lon in range(-180, 181, 30):
            p.drawLine(pt(lon, 90), pt(lon, -90))
        for lat in range(-60, 61, 30):
            p.drawLine(pt(-180, lat), pt(180, lat))
        eq = QColor(tint); eq.setAlphaF(0.16 * k)
        p.setPen(QPen(eq, 1, Qt.DashLine))
        p.drawLine(pt(-180, 0), pt(180, 0))

        # land
        fill = QColor(tint); fill.setAlphaF(0.13 * k)
        edge = QColor(tint); edge.setAlphaF(0.30 * k)
        p.setPen(QPen(edge, 1))
        p.setBrush(fill)
        for poly in CONTINENTS:
            p.drawPolygon(QPolygonF([pt(lon, lat) for lon, lat in poly]))

        # grey line: darken the night side
        if self.style == STYLES[0]:
            gw, gh = 360, 180
            m = night_mask(gw, gh, datetime.now(timezone.utc))
            from .theme import theme
            if theme().is_dark:
                a = np.minimum(m * 110 * k, 220).astype(np.uint32)
                argb = (a << 24) | (2 << 16) | (6 << 8) | 23      # near-black navy
            else:                                                  # light theme: soft slate shade
                a = np.minimum(m * 38 * k, 90).astype(np.uint32)
                argb = (a << 24) | (51 << 16) | (65 << 8) | 85
            img = QImage(argb.astype(np.uint32).tobytes(), gw, gh, gw * 4, QImage.Format_ARGB32).copy()
            p.drawImage(QRectF(ox, oy, mw, mh), img)
        p.end()
        return pm


_instance: Background | None = None


def background() -> Background:
    global _instance
    if _instance is None:
        _instance = Background()
    return _instance
