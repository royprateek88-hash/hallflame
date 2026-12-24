"""hallflame's mark on your cursor: a coloured halo around the real pointer, and one word next to it.

There is no second cursor. Windows always draws its own pointer on top of everything, so an arrow of our own
under it looked like a doubled, broken cursor; a ring around it works with every pointer shape (arrow, text
beam, hand). The arrow below is only for guide mode, where it points at a spot your pointer isn't at.

Orange = working, amber = needs you, green = done, red = didn't work, grey = stopped.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QPainter, QPainterPath, QPen, QPolygonF,
                           QRadialGradient)

COLORS = {"working": (255, 112, 24), "approval": (232, 144, 8), "done": (22, 163, 74), "error": (225, 48, 72),
          "stopped": (113, 113, 122)}
WORDS = {"working": "Working", "approval": "Your OK?", "done": "Done", "error": "Didn't work", "stopped": "Stopped"}
RADIUS = 19.0            # halo radius, logical px
CENTER = (4.0, 7.0)      # the middle of a Windows arrow, from its tip
CHIP_H = 22.0
CHIP_AT = (28.0, 18.0)   # the chip's corner, from the tip
ARROW = ((0.0, 0.0), (27.0, 10.5), (15.2, 15.2), (10.5, 27.0))


def _rgba(rgb: tuple[int, int, int], alpha: float) -> QColor:
    return QColor(rgb[0], rgb[1], rgb[2], max(0, min(255, round(255 * alpha))))


def ui_font(px: int) -> QFont:
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    font.setPixelSize(px)
    font.setWeight(QFont.DemiBold)
    return font


def paint_halo(p: QPainter, tip: QPointF, state: str = "working", t: float = 0.0, alpha: float = 1.0,
               age: float = 1.0) -> None:
    """The ring around the pointer whose hotspot is at `tip`. `age` = seconds since this state began."""
    if alpha <= 0:
        return
    rgb = COLORS.get(state, COLORS["working"])
    c = QPointF(tip.x() + CENTER[0], tip.y() + CENTER[1])
    grow = 1 - (1 - min(1.0, age / 0.22)) ** 3  # it opens up rather than popping in
    r = RADIUS * (0.55 + 0.45 * grow)
    alpha *= grow
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    glow = QRadialGradient(c, r * 1.6)
    glow.setColorAt(0.0, _rgba(rgb, 0.36 * alpha))
    glow.setColorAt(0.62, _rgba(rgb, 0.16 * alpha))
    glow.setColorAt(1.0, _rgba(rgb, 0.0))
    p.setPen(Qt.NoPen)
    p.setBrush(glow)
    p.drawEllipse(c, r * 1.6, r * 1.6)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, round(205 * alpha)), 4.6))  # a light rim: readable on any page
    p.drawEllipse(c, r, r)
    if state == "working":  # a light runs around the ring
        p.setPen(QPen(_rgba(rgb, 0.34 * alpha), 2.6))
        p.drawEllipse(c, r, r)
        sweep = QConicalGradient(c, -(t * 300) % 360)
        sweep.setColorAt(0.0, _rgba(rgb, alpha))
        sweep.setColorAt(0.5, _rgba(rgb, 0.0))
        sweep.setColorAt(0.999, _rgba(rgb, 0.0))
        sweep.setColorAt(1.0, _rgba(rgb, alpha))
        p.setPen(QPen(QBrush(sweep), 2.8))
        p.drawEllipse(c, r, r)
    else:
        pulse = 0.72 + 0.28 * math.cos(t * 4.2) if state == "approval" else 1.0
        p.setPen(QPen(_rgba(rgb, alpha * pulse), 2.8))
        p.drawEllipse(c, r, r)
        if state == "done" and age < 0.55:  # landed: one ring spreads out
            k = age / 0.55
            p.setPen(QPen(_rgba(rgb, 0.55 * (1 - k) * alpha), 2))
            p.drawEllipse(c, r + 12 * k, r + 12 * k)
    p.restore()


def chip_rect(p: QPainter, tip: QPointF, word: str, bounds: QRectF | None = None) -> QRectF:
    """Where the word goes: right below the pointer, flipped to stay on the screen."""
    p.setFont(ui_font(12))
    w = p.fontMetrics().horizontalAdvance(word) + 18
    x, y = tip.x() + CHIP_AT[0], tip.y() + CHIP_AT[1]
    if bounds is not None:
        if x + w > bounds.right() - 4:
            x = tip.x() + CENTER[0] - (CHIP_AT[0] - CENTER[0]) - w
        if y + CHIP_H > bounds.bottom() - 4:
            y = tip.y() + CENTER[1] - (CHIP_AT[1] - CENTER[1]) - CHIP_H
    return QRectF(x, y, w, CHIP_H)


def paint_chip(p: QPainter, tip: QPointF, state: str, text: str = "", alpha: float = 1.0,
               bounds: QRectF | None = None) -> None:
    word = text or WORDS.get(state, "")
    if not word or alpha <= 0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    r = chip_rect(p, tip, word, bounds)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, round(11 * alpha)))
    for i in range(4):  # a soft shadow
        p.drawRoundedRect(r.adjusted(-i, 2 - i, i, 2 + i), CHIP_H / 2 + i, CHIP_H / 2 + i)
    p.setBrush(_rgba(COLORS.get(state, COLORS["working"]), alpha))
    p.setPen(QPen(QColor(255, 255, 255, round(230 * alpha)), 1.4))
    p.drawRoundedRect(r, CHIP_H / 2, CHIP_H / 2)
    p.setPen(QColor(255, 255, 255, round(255 * alpha)))
    p.drawText(r, Qt.AlignCenter, word)
    p.restore()


def paint_trail(p: QPainter, points: list[tuple[QPointF, float]], alpha: float = 1.0) -> None:
    """The comet tail of a flight: (point, freshness 0..1), newest first, tapering as it cools."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    n = len(points)
    for i in range(n - 1):
        (a, fresh), (b, _f) = points[i], points[i + 1]
        k = (1 - i / n) * fresh
        p.setPen(QPen(_rgba(COLORS["working"], 0.5 * k * alpha), 1 + 6 * k, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(a, b)
    p.restore()


def arrow_path() -> QPainterPath:
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in ARROW]))
    path.closeSubpath()
    return path


def paint_arrow(p: QPainter, tip: QPointF, scale: float = 1.0) -> None:
    """Guide mode: "click here"."""
    rgb = COLORS["working"]
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(tip)
    p.scale(scale, scale)
    path = arrow_path()

    def stroke(color: QColor, width: float, brush=Qt.NoBrush, dy: float = 0.0) -> None:
        p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(brush)
        p.drawPath(path.translated(0, dy))

    for i in range(4):
        stroke(QColor(0, 0, 0, 10), 6 + 2.4 * i, dy=2)
    stroke(QColor(255, 255, 255), 5.5, _rgba(rgb, 1.0))
    stroke(_rgba(rgb, 1.0), 1.6, _rgba(rgb, 1.0))
    p.restore()
