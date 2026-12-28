"""The app's own pill and pointer halo, drawn into README images (nothing is shown on screen).

Using the real widgets keeps the pictures honest: change the UI, re-run make_header.py and make_states.py.
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from hallflame.overlay.cursor import paint_chip, paint_halo
from hallflame.overlay.window import Overlay

app = QApplication.instance() or QApplication(sys.argv)
SCALE = 2  # drawn at double size, so they stay sharp


def font(px: int, weight=QFont.Normal) -> QFont:
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def pill(setup, loud: float = 0.0) -> QImage:
    """The pill in the state `setup(overlay)` puts it in. `loud` = your voice, or hallflame's."""
    o = Overlay(on_text=lambda _t: None, on_stop=lambda: None, on_mute=lambda _m: None, on_share=lambda _on: None)
    o.orb.playback_level = lambda: loud
    o.presence.net = "good"
    setup(o)
    for _ in range(14):  # let the bars and the flame ease into place
        if loud and o.presence.voice != "speaking":
            o.level_changed.emit(loud)
        o._animate()
        o.grab()
        app.processEvents()
        time.sleep(0.03)
    o._ack = None
    o._layout_controls()
    img = QImage(o.size() * SCALE, QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(SCALE)
    img.fill(Qt.transparent)
    p = QPainter(img)
    o.render(p, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
    p.end()
    return img


def place(p: QPainter, img: QImage, center: QPointF, scale: float = 1.0) -> QRectF:
    """Draw a pill centred at `center` with a soft shadow under it."""
    w, h = img.width() / SCALE * scale, img.height() / SCALE * scale
    r = QRectF(center.x() - w / 2, center.y() - h / 2, w, h)
    radius = min(16 * scale, h / 2)
    p.setPen(Qt.NoPen)
    for i in range(6):
        p.setBrush(QColor(60, 20, 0, 7))
        p.drawRoundedRect(r.adjusted(-i, 3 - i, i, 5 + i), radius + i, radius + i)
    p.setBrush(QColor(250, 248, 246))
    p.drawRoundedRect(r, radius, radius)
    p.drawImage(r, img, QRectF(img.rect()))
    return r


def pointer(p: QPainter, tip: QPointF, state: str = "working", word: str = "", scale: float = 1.0,
            t: float = 0.62) -> None:
    """The Windows pointer with hallflame's halo and chip."""
    p.save()
    p.translate(tip)
    p.scale(scale, scale)
    paint_halo(p, QPointF(0, 0), state, t=t, age=1.0)
    paint_chip(p, QPointF(0, 0), state, word)
    pts = ((0, 0), (0, 17), (4, 13.2), (6.6, 19.4), (9.4, 18.2), (6.8, 12.2), (12, 12.2))
    p.setPen(QPen(QColor(20, 20, 24), 1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(QColor(255, 255, 255))
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    p.restore()
