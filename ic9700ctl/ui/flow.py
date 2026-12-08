# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""FlowLayout: lays widgets out left-to-right and wraps onto new rows when the panel
is narrow, so panels can be made small without hiding controls. (After the Qt
'Flow Layout' example.)"""
from __future__ import annotations

from PySide6.QtCore import QMargins, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QFrame, QLayout, QScrollArea, QWidget


class FlowLayout(QLayout):
    def __init__(self, parent: QWidget | None = None, margin: int = 4, hspacing: int = 4,
                 vspacing: int = 4) -> None:
        super().__init__(parent)
        self.setContentsMargins(QMargins(margin, margin, margin, margin))
        self._h, self._v = hspacing, vspacing
        self._items = []

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._layout(QRect(0, 0, width, 0), test=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._layout(rect, test=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _layout(self, rect: QRect, test: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = r.x(), r.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            nx = x + hint.width() + self._h
            if nx - self._h > r.right() + 1 and line_h > 0:
                x = r.x()
                y += line_h + self._v
                nx = x + hint.width() + self._h
                line_h = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x = nx
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


class _PanelScroll(QScrollArea):
    """Asks for the panel's natural size (so default layouts look right), but may be
    shrunk far below it - the contents then scroll."""

    def sizeHint(self) -> QSize:
        w = self.widget()
        return (w.sizeHint() + QSize(4, 4)) if w is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return QSize(60, 40)


def scrollable(widget: QWidget) -> QScrollArea:
    """Wrap a panel so it can be shrunk below its natural size (it scrolls instead)."""
    sa = _PanelScroll()
    sa.setWidget(widget)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    sa.setMinimumSize(60, 40)
    # transparent, so the window's map background shows through
    sa.setStyleSheet("QScrollArea { background: transparent; }")
    sa.viewport().setAutoFillBackground(False)
    widget.setAutoFillBackground(False)
    return sa
