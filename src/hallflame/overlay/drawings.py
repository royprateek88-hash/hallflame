"""Transparent, click-through layer over the whole desktop.

- Screen-edge glow while hallflame is in control (so you always know when it's driving).
- Click ripple where hallflame clicks, and a soft halo that follows its cursor as it glides.
- Guide mode: highlight boxes, arrows and labels.

Shapes use physical screen pixels (what UI Automation reports); they're converted to Qt's
logical pixels here. Each shape can expire on its own (ttl seconds).
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from hallflame.overlay.shapes import Shape  # noqa: F401  (re-exported)

FLAME = QColor(255, 122, 26)       # hallflame orange
FLAME_FILL = QColor(255, 122, 26, 40)
LABEL_BG = QColor(255, 255, 255, 245)  # light mode labels
RIPPLE_SECONDS = 0.45
GLOW_WIDTH = 7


class DrawLayer(QWidget):
    shapes_changed = Signal(list)   # list[Shape], thread-safe via Qt queued connection
    glow_changed = Signal(bool)     # hallflame is (not) in control
    cursor_moved = Signal(float, float)  # physical px, while hallflame glides the cursor

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._shapes: list[Shape] = []
        self._glow = False
        self._glow_t0 = 0.0
        self._halo: tuple[float, float, float] | None = None  # x, y, time
        screen = QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self._dpr = screen.devicePixelRatio() or 1.0
        self.shapes_changed.connect(self._set)
        self.glow_changed.connect(self._set_glow)
        self.cursor_moved.connect(self._move_halo)
        self._timer = QTimer(self, interval=16, timeout=self._tick)  # ~60 fps while something animates

    # ---------------------------------------------------------------- state

    def _set(self, shapes: list) -> None:
        self._shapes = list(shapes)
        self._refresh()

    def _set_glow(self, on: bool) -> None:
        if on and not self._glow:
            self._glow_t0 = time.monotonic()
        self._glow = on
        self._refresh()

    def _move_halo(self, x: float, y: float) -> None:
        self._halo = (x, y, time.monotonic())
        self._refresh()

    def _refresh(self) -> None:
        active = bool(self._shapes) or self._glow or self._halo is not None
        self.setVisible(active)
        if active and not self._timer.isActive():
            self._timer.start()
        elif not active:
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        alive = [s for s in self._shapes if not s.expires or s.expires > now]
        if self._halo and now - self._halo[2] > 0.6:
            self._halo = None
        if len(alive) != len(self._shapes) or (not alive and not self._glow and self._halo is None):
            self._shapes = alive
            self._refresh()
        else:
            self.update()

    def _pt(self, x: float, y: float) -> QPointF:
        g = self.geometry()
        return QPointF(x / self._dpr - g.x(), y / self._dpr - g.y())

    # ---------------------------------------------------------------- painting

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        now = time.monotonic()
        if self._glow:
            self._paint_glow(p, now)
        if self._halo:
            x, y, t = self._halo
            fade = max(0.0, 1 - (now - t) / 0.6)
            c = self._pt(x, y)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 140, 40, int(70 * fade)))
            p.drawEllipse(c, 16, 16)
        for s in self._shapes:
            if s.kind == "box":
                tl = self._pt(s.x, s.y)
                rect = QRectF(tl.x() - 6, tl.y() - 6, s.w / self._dpr + 12, s.h / self._dpr + 12)
                p.setPen(QPen(FLAME, 3))
                p.setBrush(FLAME_FILL)
                p.drawRoundedRect(rect, 10, 10)
                if s.text:
                    self._label(p, QPointF(rect.left(), rect.bottom() + 8), s.text)
            elif s.kind == "ripple":
                age = 1 - max(0.0, s.expires - now) / RIPPLE_SECONDS if s.expires else 1
                c = self._pt(s.x, s.y)
                r = 6 + 26 * age
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(255, 122, 26, int(230 * (1 - age))), 3))
                p.drawEllipse(c, r, r)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 160, 60, int(160 * (1 - age))))
                p.drawEllipse(c, 5, 5)
            elif s.kind == "pointer":
                tip = self._pt(s.x, s.y)
                self._arrow(p, tip)
                if s.text:
                    self._label(p, QPointF(tip.x() + 28, tip.y() + 28), s.text)
            elif s.kind == "label":
                self._label(p, self._pt(s.x, s.y), s.text)
        p.end()

    def _paint_glow(self, p: QPainter, now: float) -> None:
        """A soft, slowly shifting orange→amber→pink border around the screen."""
        fade_in = min(1.0, (now - self._glow_t0) / 0.35)
        w, h = self.width(), self.height()
        shift = (now * 0.25) % 1.0
        for i in range(GLOW_WIDTH, 0, -1):
            alpha = int(fade_in * 150 * (i / GLOW_WIDTH) ** 2)
            grad = QLinearGradient(0, 0, w, h)
            for stop, col in ((0.0, (255, 112, 24)), (0.5, (255, 190, 60)), (1.0, (255, 80, 120))):
                grad.setColorAt((stop + shift) % 1.0, QColor(*col, alpha))
            p.setPen(QPen(grad, 1))
            p.setBrush(Qt.NoBrush)
            inset = GLOW_WIDTH - i
            p.drawRoundedRect(QRectF(inset, inset, w - 2 * inset, h - 2 * inset), 10, 10)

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
        p.setPen(QColor(24, 24, 27))
        p.drawText(rect.adjusted(10, 6, -10, -6), Qt.TextWordWrap, text)
