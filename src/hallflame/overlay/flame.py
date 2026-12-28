"""hallflame's flame mark — one drawing used for the animated on-screen flame and the app icon.

Two layers: an outer flame (orange → magenta at the base) with a gently swaying tip and a side
tongue, and a bright inner core. `t` animates it; `t=None` draws the still icon pose.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QRadialGradient


def _flame_path(cx: float, base: float, h: float, w: float, sway: float, lean: float) -> QPainterPath:
    """Teardrop flame standing on `base` (y of its bottom), height h, half-width w."""
    tip = QPointF(cx + sway, base - h)
    p = QPainterPath(tip)
    # right side: from the tip, bulge out, round bottom
    p.cubicTo(cx + sway * 0.4 + w * 0.35, base - h * 0.72,
              cx + w * 1.02, base - h * 0.42,
              cx + w * 0.92, base - h * 0.2)
    p.cubicTo(cx + w * 0.8, base - h * 0.02, cx + w * 0.4, base, cx, base)
    # left side, with a small side tongue (lean)
    p.cubicTo(cx - w * 0.45, base, cx - w * 0.95, base - h * 0.05, cx - w * 0.95, base - h * 0.28)
    p.cubicTo(cx - w * 0.95, base - h * 0.45, cx - w * 0.7 + lean, base - h * 0.55,
              cx - w * 0.55 + lean, base - h * 0.62)
    p.cubicTo(cx - w * 0.5 + lean, base - h * 0.5, cx - w * 0.35, base - h * 0.42,
              cx - w * 0.3, base - h * 0.45)
    p.cubicTo(cx - w * 0.3, base - h * 0.7, cx + sway * 0.5 - w * 0.1, base - h * 0.85, tip.x(), tip.y())
    p.closeSubpath()
    return p


def paint_flame(p: QPainter, rect: QRectF, t: float | None = None, intensity: float = 1.0,
                scale: float = 1.0, color: float = 1.0, glow_max: float = math.inf) -> None:
    """Draw the flame inside `rect`. intensity 0..1 dims it (idle); scale grows it (voice level); color 0 = grey
    (mic off / no connection). `glow_max` keeps the glow inside a small widget, or its edges get cut off square."""

    def tone(r: int, g: int, b: int, alpha: int) -> QColor:
        grey = 0.35 * r + 0.5 * g + 0.15 * b
        return QColor(*(round(grey + (v - grey) * color) for v in (r, g, b)), alpha)

    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    cx = rect.center().x()
    size = min(rect.width(), rect.height())
    h = size * 0.78 * scale
    w = size * 0.30 * scale
    base = rect.center().y() + h * 0.48
    sway = (math.sin(t * 4.1) * 0.06 + math.sin(t * 7.3) * 0.03) * h if t is not None else h * 0.04
    lean = (math.sin(t * 3.2 + 1.0) * 0.05) * w if t is not None else 0.0
    a = max(0.0, min(1.0, intensity))

    # soft glow behind
    reach = min(h * 0.85, glow_max)
    glow = QRadialGradient(QPointF(cx, base - h * 0.35), reach)
    glow.setColorAt(0.0, tone(255, 130, 40, int(110 * a * color)))
    glow.setColorAt(1.0, tone(255, 70, 60, 0))
    p.setPen(Qt.NoPen)
    p.setBrush(glow)
    p.drawEllipse(QPointF(cx, base - h * 0.35), reach, reach)

    outer = QLinearGradient(QPointF(cx, base - h), QPointF(cx, base))
    outer.setColorAt(0.0, tone(255, 196, 64, int(255 * a)))
    outer.setColorAt(0.45, tone(255, 116, 26, int(255 * a)))
    outer.setColorAt(1.0, tone(232, 52, 96, int(255 * a)))
    p.setBrush(outer)
    p.drawPath(_flame_path(cx, base, h, w, sway, lean))

    core_h, core_w = h * 0.52, w * 0.5
    core = QLinearGradient(QPointF(cx, base - core_h), QPointF(cx, base))
    core.setColorAt(0.0, tone(255, 246, 200, int(255 * a)))
    core.setColorAt(1.0, tone(255, 196, 80, int(235 * a)))
    p.setBrush(core)
    p.drawPath(_flame_path(cx + w * 0.05, base - h * 0.04, core_h, core_w, sway * 0.6, 0.0))
    p.restore()


def paint_app_icon(p: QPainter, size: int) -> None:
    """The app icon: the flame on a dark rounded square."""
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(0, 0, size, size)
    bg = QLinearGradient(r.topLeft(), r.bottomRight())
    bg.setColorAt(0.0, QColor(36, 30, 44))
    bg.setColorAt(1.0, QColor(14, 12, 18))
    p.setPen(Qt.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(r.adjusted(size * 0.04, size * 0.04, -size * 0.04, -size * 0.04), size * 0.22, size * 0.22)
    paint_flame(p, r.adjusted(size * 0.14, size * 0.12, -size * 0.14, -size * 0.12))
