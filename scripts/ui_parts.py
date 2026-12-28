"""The app's own pill and shard pointer, drawn into README images (nothing is shown on screen).

Using the real widgets keeps the pictures honest: change the UI, re-run make_header.py and make_states.py.
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from hallflame.overlay.cursor import paint_chip, paint_shard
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


def pointer(p: QPainter, tip: QPointF, state: str = "working", word: str = "", scale: float = 1.0) -> None:
    """The mouse pointer while hallflame has it: the shard, with its chip."""
    p.save()
    p.translate(tip)
    p.scale(scale, scale)
    paint_chip(p, QPointF(0, 0), state, word)
    paint_shard(p, QPointF(0, 0), state, 1.05)
    p.restore()


def card(show, scale: float = 1.0) -> QImage:
    """One of the app's own cards (reminder, answer), drawn without showing it. `show(cards)` emits it."""
    from hallflame.overlay import card as cards

    class Hidden(cards.Card):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.setAttribute(Qt.WA_DontShowOnScreen)

    real, cards.Card = cards.Card, Hidden
    try:
        holder = cards.Cards(QWidget(), lambda _t: None)
        show(holder)
        c = holder.cards[0]
        img = QImage(round(c.width() * scale), round(c.height() * scale), QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(scale, scale)
        c.render(p, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
        p.end()
        return img
    finally:
        cards.Card = real
