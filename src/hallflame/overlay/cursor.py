"""hallflame's shard: the crystal arrowhead your mouse pointer turns into while hallflame drives.

It isn't drawn over the pointer, it IS the pointer (executor/syscursor.py sets it as Windows' own cursor), so
there's never a second one. One word sits next to it (Clicking, Typing…). The arrow below is only for guide
mode, where it points at a spot your pointer isn't at.

Orange = working, amber = needs you, green = done, red = didn't work, grey = stopped.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF

COLORS = {"working": (255, 112, 24), "approval": (232, 144, 8), "done": (22, 163, 74), "error": (225, 48, 72),
          "stopped": (113, 113, 122)}
WORDS = {"working": "Working", "approval": "Your OK?", "done": "Done", "error": "Didn't work", "stopped": "Stopped"}
# state -> facet colours (top, right, base, left)
FACETS = {"working": ((255, 196, 64), (255, 116, 26), (232, 52, 96), (255, 150, 80)),
          "approval": ((255, 226, 130), (246, 172, 10), (212, 134, 0), (255, 206, 90)),
          "done": ((150, 226, 150), (34, 170, 84), (12, 124, 72), (92, 202, 122)),
          "error": ((255, 156, 170), (228, 54, 84), (182, 22, 58), (255, 112, 138)),
          "stopped": ((228, 228, 233), (150, 150, 162), (108, 108, 120), (194, 194, 204))}
SHARD = ((22.0, 10.0), (16.0, 27.0), (4.0, 22.0), (11.0, 14.0))  # right, base, left, where the facets meet
CENTER = (8.0, 12.0)     # the middle of the pointer, from its tip
CHIP_H = 22.0
CHIP_AT = (22.0, 28.0)   # the chip's corner, from the tip
ARROW = ((0.0, 0.0), (27.0, 10.5), (15.2, 15.2), (10.5, 27.0))


def _rgba(rgb: tuple[int, int, int], alpha: float) -> QColor:
    return QColor(rgb[0], rgb[1], rgb[2], max(0, min(255, round(255 * alpha))))


def ui_font(px: int) -> QFont:
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    font.setPixelSize(px)
    font.setWeight(QFont.DemiBold)
    return font


def paint_shard(p: QPainter, tip: QPointF, state: str = "working", scale: float = 1.0) -> None:
    """The crystal arrowhead, its point at `tip`: four flat facets meeting at a bright spark."""
    k = scale
    right, base, left, mid = (QPointF(x * k, y * k) for x, y in SHARD)
    corners = [QPointF(0, 0), right, base, left]
    outline = QPainterPath()
    outline.addPolygon(QPolygonF(corners))
    outline.closeSubpath()
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(tip)

    def stroke(color: QColor, width: float, dy: float = 0.0) -> None:
        p.setPen(QPen(color, width * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(outline.translated(0, dy * k))

    p.setBrush(Qt.NoBrush)
    for width in (5.4, 4.2, 3.2):
        stroke(QColor(40, 10, 0, 26), width, dy=0.8)  # soft shadow
    p.setBrush(QColor(255, 255, 255))
    stroke(QColor(255, 255, 255), 2.4)  # a light rim: it stands out on any page
    p.setPen(Qt.NoPen)
    p.setBrush(_rgba(FACETS.get(state, FACETS["working"])[1], 1.0))
    p.drawPath(outline)  # (under the facets, so no white hairlines show between them)
    for a, b, rgb in zip(corners, corners[1:] + corners[:1], FACETS.get(state, FACETS["working"])):
        p.setBrush(_rgba(rgb, 1.0))
        p.drawPolygon(QPolygonF([a, b, mid]))
    p.setBrush(QColor(255, 251, 232))
    p.drawEllipse(mid, 2.1 * k, 2.1 * k)
    p.restore()


def shard_pixels(state: str, base: int = 32) -> tuple[bytes, int, tuple[int, int]]:
    """The shard as a mouse pointer: BGRA pixels, side in px, hotspot. `base` = Windows' pointer size setting."""
    size = round(base * 1.25)
    scale = base / 32 * 1.05
    pad = round(3 * scale)  # room for the rim around the point
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    paint_shard(p, QPointF(pad, pad), state, scale)
    p.end()
    return bytes(img.constBits())[:size * size * 4], size, (pad, pad)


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
