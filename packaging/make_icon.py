# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Draw the app icon (a small spectrum + waterfall) and save packaging/icon.ico and icon.png."""
import math
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen

app = QGuiApplication(sys.argv)
out = Path(__file__).parent
S = 256
img = QImage(S, S, QImage.Format_ARGB32)
img.fill(Qt.transparent)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setBrush(QColor("#0b1120"))
p.setPen(QPen(QColor("#38bdf8"), 8))
p.drawRoundedRect(QRectF(6, 6, S - 12, S - 12), 44, 44)

# waterfall bands
p.setClipRect(QRectF(20, 130, S - 40, S - 150))
for i, x in enumerate((70, 128, 190)):
    g = QLinearGradient(x - 18, 0, x + 18, 0)
    g.setColorAt(0, QColor(0, 60, 180, 0)); g.setColorAt(0.5, QColor(["#fde047", "#22d3ee", "#a3e635"][i]))
    g.setColorAt(1, QColor(0, 60, 180, 0))
    p.fillRect(QRectF(x - 18, 130, 36, 120), g)
p.setClipping(False)

# spectrum trace
path = QPainterPath(QPointF(24, 120))
for x in range(24, S - 23, 2):
    y = 118 - 70 * math.exp(-((x - 70) / 10) ** 2) - 92 * math.exp(-((x - 128) / 9) ** 2) \
        - 55 * math.exp(-((x - 190) / 11) ** 2) - 4 * math.sin(x * 0.9)
    path.lineTo(x, y)
p.setPen(QPen(QColor("#38bdf8"), 7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
p.setBrush(Qt.NoBrush)
p.drawPath(path)
p.end()

img.save(str(out / "icon.png"))
img.save(str(out / "icon.ico"))  # Qt's ICO writer
print("wrote", out / "icon.ico")
