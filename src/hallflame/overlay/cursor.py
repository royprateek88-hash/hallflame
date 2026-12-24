"""hallflame's shard companion — a faceted crystal arrowhead that rides the cursor.

Chosen by Roy from four directions (orbit / firefly / reticle / shard). Sharp and geometric:
four flat facets in hallflame's amber -> orange -> magenta, a bright spark at the centre
where the facets meet, spark trail, dark glass state pill. The shard's point is the hotspot
on the real cursor; it tilts hard into flight and settles as it lands.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

# state -> facet colours (tip, right, base, left)
_FACETS = {
    "idle":      ((255, 196, 64), (255, 116, 26), (232, 52, 96), (255, 150, 80)),
    "listening": ((255, 196, 64), (255, 116, 26), (232, 52, 96), (255, 150, 80)),
    "thinking":  ((255, 196, 64), (255, 116, 26), (232, 52, 96), (255, 150, 80)),
    "working":   ((255, 196, 64), (255, 116, 26), (232, 52, 96), (255, 150, 80)),
    "speaking":  ((255, 196, 64), (255, 116, 26), (232, 52, 96), (255, 150, 80)),
    "done":      ((255, 196, 64), (255, 116, 26), (232, 52, 96), (255, 150, 80)),
    "paused":    ((255, 224, 130), (242, 166, 0), (212, 138, 0), (255, 205, 90)),
    "approval":  ((255, 224, 130), (242, 166, 0), (212, 138, 0), (255, 205, 90)),
    "waiting":   ((255, 224, 130), (242, 166, 0), (212, 138, 0), (255, 205, 90)),
    "error":     ((255, 150, 170), (227, 54, 90), (190, 24, 60), (255, 110, 140)),
    "stopped":   ((228, 228, 233), (161, 161, 172), (113, 113, 125), (200, 200, 208)),  # you stopped it: calm
}
DOT = {"paused": (242, 166, 0), "approval": (242, 166, 0), "waiting": (242, 166, 0),
       "error": (227, 54, 90), "done": (31, 169, 113), "stopped": (161, 161, 170)}
DEFAULT_DOT = (255, 122, 26)
LABELS = {"listening": "Listening", "thinking": "Thinking", "working": "Working",
          "paused": "Paused", "approval": "Waiting for you", "waiting": "Waiting for you",
          "error": "Error", "done": "Done", "stopped": "Stopped"}

# shard geometry, point at the origin: right, base, left corners and the facet centre
_RIGHT, _BASE, _LEFT, _MID = (22.0, 10.0), (16.0, 27.0), (4.0, 22.0), (11.0, 14.0)


def _rgba(rgb: tuple[int, int, int], alpha: float) -> QColor:
    return QColor(rgb[0], rgb[1], rgb[2], max(0, min(255, round(255 * alpha))))


def shard_path(scale: float = 1.0) -> QPainterPath:
    """The shard outline, point at the origin, body down-right of it."""
    k = scale
    path = QPainterPath(QPointF(0, 0))
    for x, y in (_RIGHT, _BASE, _LEFT):
        path.lineTo(x * k, y * k)
    path.closeSubpath()
    return path


def _facet_paths(scale: float = 1.0) -> list[QPainterPath]:
    k = scale
    tip, right, base, left, mid = (QPointF(0, 0), QPointF(_RIGHT[0] * k, _RIGHT[1] * k),
                                   QPointF(_BASE[0] * k, _BASE[1] * k),
                                   QPointF(_LEFT[0] * k, _LEFT[1] * k),
                                   QPointF(_MID[0] * k, _MID[1] * k))
    paths = []
    for a, b in ((tip, right), (right, base), (base, left), (left, tip)):
        path = QPainterPath(a)
        path.lineTo(b)
        path.lineTo(mid)
        path.closeSubpath()
        paths.append(path)
    return paths


HOLD_STILL = ("paused", "approval", "waiting", "stopped")  # no wobble
GLYPH_STATES = ("paused", "approval", "waiting", "error", "done", "stopped")


def _glyph(p: QPainter, state: str, center: QPointF, alpha: float) -> None:
    if state not in GLYPH_STATES:
        return
    p.save()
    ink = QColor(70, 26, 0, round(235 * alpha))
    p.setPen(Qt.NoPen)
    p.setBrush(ink)
    if state in ("paused", "approval", "waiting"):
        for dx in (-3.1, 1.0):
            p.drawRoundedRect(QRectF(center.x() + dx, center.y() - 3.4, 2.1, 6.8), 0.8, 0.8)
    elif state == "error":
        font = QFont("Segoe UI", 10)
        font.setBold(True)
        p.setFont(font)
        p.setPen(ink)
        p.drawText(QRectF(center.x() - 6, center.y() - 7, 12, 14), Qt.AlignCenter, "!")
    elif state == "stopped":
        p.drawRoundedRect(QRectF(center.x() - 3.0, center.y() - 3.0, 6.0, 6.0), 1.2, 1.2)
    elif state == "done":
        p.setPen(QPen(ink, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        check = QPainterPath(QPointF(center.x() - 3.6, center.y() + 0.2))
        check.lineTo(center.x() - 1.0, center.y() + 2.8)
        check.lineTo(center.x() + 3.8, center.y() - 2.8)
        p.drawPath(check)
    p.restore()


def paint_companion(p: QPainter, tip: QPointF, state: str = "working", t: float = 0.0,
                    level: float = 0.0, alpha: float = 1.0, tilt: float = 0.0,
                    scale: float = 1.0, burst: float | None = None) -> None:
    """Draw the shard with its point at `tip`.

    `level` is mic level 0..1 (listening diamond ripples), `burst` seconds since the done
    burst began. Thinking cycles a light across the facets; paused holds still.
    """
    if alpha <= 0:
        return
    facets = _FACETS.get(state, _FACETS["working"])
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(tip)
    wobble = 0.0 if state in HOLD_STILL else math.sin(t * 3.4) * 2.0
    p.rotate(tilt + wobble)
    p.scale(scale, scale)
    mid = QPointF(*_MID)

    if state == "listening":  # diamond ripples that follow your voice
        for ring_scale, width, ring_alpha in ((1 + level * 0.9, 1.6, 0.5),
                                              (1.4 + level * 1.3, 1.2, 0.2)):
            p.setPen(QPen(_rgba(facets[1], ring_alpha * alpha), width))
            p.setBrush(Qt.NoBrush)
            r = 15 * ring_scale
            diamond = QPainterPath(QPointF(mid.x(), mid.y() - r))
            diamond.lineTo(mid.x() + r * 0.82, mid.y())
            diamond.lineTo(mid.x(), mid.y() + r)
            diamond.lineTo(mid.x() - r * 0.82, mid.y())
            diamond.closeSubpath()
            p.drawPath(diamond)
    if burst is not None and burst < 0.6:  # landed: one expanding green ring
        k = burst / 0.6
        p.setPen(QPen(_rgba(DOT["done"], 0.5 * (1 - k) * alpha), 2))
        p.setBrush(Qt.NoBrush)
        r = 14 * (0.6 + 1.6 * k)
        p.drawEllipse(mid, r, r)

    glow = QRadialGradient(QPointF(mid.x(), mid.y() + 2), 20)
    glow.setColorAt(0.0, _rgba(facets[2], 0.40 * alpha))
    glow.setColorAt(1.0, _rgba(facets[2], 0.0))
    p.setPen(Qt.NoPen)
    p.setBrush(glow)
    p.drawEllipse(QPointF(mid.x(), mid.y() + 2), 20, 20)

    for path, rgb in zip(_facet_paths(), facets):
        p.setPen(QPen(QColor(255, 255, 255, round(80 * alpha)), 0.8))
        p.setBrush(_rgba(rgb, alpha))
        p.drawPath(path)

    if state == "thinking":  # light cycling facet to facet
        lit = int(t * 3.2) % 4
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, round(110 * alpha)))
        p.drawPath(_facet_paths()[lit])
    elif state == "listening":  # centre spark swells with your voice
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 250, 225, round(220 * alpha)))
        r = 2.4 + 2.2 * min(1.0, level * 3)
        p.drawEllipse(mid, r, r)

    if state not in GLYPH_STATES:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 250, 225, round(255 * alpha)))
        p.drawEllipse(mid, 2.4, 2.4)
    _glyph(p, state, mid, alpha)
    p.restore()


def paint_trail(p: QPainter, dots: list[tuple[QPointF, float, float]], alpha: float = 1.0) -> None:
    """Spark trail behind the shard: little rotated diamonds cooling as they fade.

    Each entry is (point, size, opacity), newest first.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    for i, (point, size, opacity) in enumerate(dots):
        # fresh sparks are pale gold, older ones cool to deep orange-red
        k = min(1.0, i / 10)
        rgb = (255, round(205 - 110 * k), round(110 - 70 * k))
        p.setBrush(_rgba(rgb, opacity * alpha))
        p.save()
        p.translate(point)
        p.rotate(45 + i * 17)
        r = size / 2
        spark = QPainterPath(QPointF(0, -r))
        spark.lineTo(r * 0.42, 0)
        spark.lineTo(0, r)
        spark.lineTo(-r * 0.42, 0)
        spark.closeSubpath()
        p.drawPath(spark)
        p.restore()
    p.restore()


def paint_label_pill(p: QPainter, tip: QPointF, state: str, text: str | None = None,
                     t: float = 0.0, alpha: float = 1.0,
                     bounds: QRectF | None = None) -> None:
    """Dark glass capsule under the shard: state dot, word, stop square. Flips near edges."""
    word = text or LABELS.get(state, "")
    if not word or alpha <= 0:
        return
    font = QFont("Segoe UI", 9)  # ~12 px at 96 dpi
    font.setBold(True)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setFont(font)
    text_w = p.fontMetrics().horizontalAdvance(word)
    w, h = text_w + 46, 26
    x, y = tip.x() + 8, tip.y() + 36
    if bounds is not None:
        if x + w > bounds.right() - 8:
            x = tip.x() - w - 8
        if y + h > bounds.bottom() - 8:
            y = tip.y() - h - 12
    rect = QRectF(x, y, w, h)

    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, round(52 * alpha)))  # soft shadow
    p.drawRoundedRect(rect.translated(0, 3), h / 2, h / 2)
    # dark glass, like the app icon's ground, with a warm hairline
    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, QColor(38, 32, 46, round(242 * alpha)))
    grad.setColorAt(1.0, QColor(18, 15, 24, round(242 * alpha)))
    p.setBrush(grad)
    p.setPen(QPen(QColor(255, 150, 70, round(90 * alpha)), 1))
    p.drawRoundedRect(rect, h / 2, h / 2)

    dot_alpha = 0.55 + 0.45 * math.cos(2 * math.pi * t / 1.2) if state == "listening" else 1.0
    p.setPen(Qt.NoPen)
    p.setBrush(_rgba(DOT.get(state, DEFAULT_DOT), dot_alpha * alpha))
    p.drawEllipse(QPointF(rect.left() + 13, rect.center().y()), 3, 3)

    p.setPen(QColor(247, 244, 240, round(255 * alpha)))
    p.drawText(QRectF(rect.left() + 22, rect.top(), text_w + 4, h),
               Qt.AlignVCenter | Qt.AlignLeft, word)

    stop_c = QPointF(rect.right() - 13, rect.center().y())
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, round(34 * alpha)))
    p.drawEllipse(stop_c, 9, 9)
    p.setBrush(QColor(247, 244, 240, round(255 * alpha)))
    p.drawRoundedRect(QRectF(stop_c.x() - 3.5, stop_c.y() - 3.5, 7, 7), 1.5, 1.5)
    p.restore()
