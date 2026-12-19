"""Transparent, click-through layer over the whole desktop for highlights, arrows and labels.

Shapes use physical screen pixels (what UI Automation reports); they're converted to Qt's
logical pixels here. Each shape can expire on its own (ttl seconds).
"""

from __future__ import annotations

import math
import time
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from hallflame.overlay.shapes import Shape  # noqa: F401  (re-exported)

FLAME = QColor(255, 122, 26)       # hallflame orange
FLAME_FILL = QColor(255, 122, 26, 40)
LABEL_BG = QColor(24, 24, 28, 235)


class DrawLayer(QWidget):
    shapes_changed = Signal(list)   # list[Shape], thread-safe via Qt queued connection

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._shapes: list[Shape] = []
        geo = QGuiApplication.primaryScreen().virtualGeometry()
        self.setGeometry(geo)
        self._dpr = QGuiApplication.primaryScreen().devicePixelRatio() or 1.0
        self.shapes_changed.connect(self._set)
        self._timer = QTimer(self, interval=150, timeout=self._expire)
        self._timer.start()

    def _set(self, shapes: list) -> None:
        self._shapes = list(shapes)
        self.setVisible(bool(self._shapes))
        self.update()

    def _expire(self) -> None:
        now = time.monotonic()
        alive = [s for s in self._shapes if not s.expires or s.expires > now]
        if len(alive) != len(self._shapes):
            self._set(alive)

    def _pt(self, x: float, y: float) -> QPointF:
        g = self.geometry()
        return QPointF(x / self._dpr - g.x(), y / self._dpr - g.y())

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for s in self._shapes:
            if s.kind == "box":
                tl = self._pt(s.x, s.y)
                rect = QRectF(tl.x() - 6, tl.y() - 6, s.w / self._dpr + 12, s.h / self._dpr + 12)
                p.setPen(QPen(FLAME, 3))
                p.setBrush(FLAME_FILL)
                p.drawRoundedRect(rect, 10, 10)
                if s.text:
                    self._label(p, QPointF(rect.left(), rect.bottom() + 8), s.text)
            elif s.kind == "pointer":
                tip = self._pt(s.x, s.y)
                self._arrow(p, tip)
                if s.text:
                    self._label(p, QPointF(tip.x() + 28, tip.y() + 28), s.text)
            elif s.kind == "label":
                self._label(p, self._pt(s.x, s.y), s.text)
        p.end()

    @staticmethod
    def _arrow(p: QPainter, tip: QPointF) -> None:
        # arrow coming from the lower-right, pointing at `tip`
        tail = QPointF(tip.x() + 46, tip.y() + 46)
        p.setPen(QPen(FLAME, 5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(tail, tip)
        ang = math.atan2(tip.y() - tail.y(), tip.x() - tail.x())
        head = QPainterPath(tip)
        for da in (2.6, -2.6):
            head.lineTo(QPointF(tip.x() + 18 * math.cos(ang + da), tip.y() + 18 * math.sin(ang + da)))
            head.moveTo(tip)
        p.drawPath(head)

    @staticmethod
    def _label(p: QPainter, at: QPointF, text: str) -> None:
        font = QFont("Segoe UI", 11)
        font.setBold(True)
        p.setFont(font)
        fm = p.fontMetrics()
        w = min(fm.horizontalAdvance(text), 420) + 20
        lines = max(1, math.ceil(fm.horizontalAdvance(text) / 400))
        rect = QRectF(at.x(), at.y(), w, fm.height() * lines + 12)
        p.setPen(Qt.NoPen)
        p.setBrush(LABEL_BG)
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(QColor(255, 255, 255))
        p.drawText(rect.adjusted(10, 6, -10, -6), Qt.TextWordWrap, text)
