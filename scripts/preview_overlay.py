"""Render hallflame's on-screen UI to a PNG (no window is shown).

    uv run python scripts/preview_overlay.py out.png
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QApplication

from hallflame.overlay.drawings import RIPPLE_SECONDS, DrawLayer
from hallflame.overlay.shapes import Shape
from hallflame.overlay.window import Overlay

app = QApplication(sys.argv)
out = Path(sys.argv[1] if len(sys.argv) > 1 else "overlay-preview.png")


def settle():
    for _ in range(5):
        app.processEvents()
        time.sleep(0.02)


def bar(setup):
    o = Overlay(on_text=lambda t: None, on_stop=lambda: None, on_mute=lambda m: None)
    setup(o)
    settle()
    return o.grab().toImage()


def wallpaper(w, h):
    img = QImage(w, h, QImage.Format_ARGB32)
    p = QPainter(img)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, QColor(46, 72, 112))
    g.setColorAt(1, QColor(118, 74, 98))
    p.fillRect(img.rect(), g)
    # a fake app window
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(250, 250, 250))
    p.drawRoundedRect(QRect(120, 70, 560, 300), 10, 10)
    p.setBrush(QColor(235, 235, 238))
    p.drawRect(QRect(120, 70, 560, 34))
    p.setBrush(QColor(37, 99, 235))
    p.drawRoundedRect(QRect(560, 320, 96, 32), 6, 6)
    p.setPen(QColor(255, 255, 255))
    p.setFont(QFont("Segoe UI", 10, QFont.Bold))
    p.drawText(QRect(560, 320, 96, 32), Qt.AlignCenter, "Save")
    p.end()
    return img


W, H = 800, 450
scenes = []

# 1. idle: just the flame at the bottom
desk = wallpaper(W, H)
p = QPainter(desk)
b = bar(lambda o: None)
p.drawImage(QPoint(W // 2 - b.width() // 2, H - b.height() - 14), b)
p.end()
scenes.append(("Idle — just the flame (hover it for mute / type)", desk))

# 2. working: edge glow + click ripple on Save, stop button on the flame
desk = wallpaper(W, H)
layer = DrawLayer()
layer.setGeometry(0, 0, W, H)
layer._dpr = 1.0
layer.glow_changed.emit(True)
layer._glow_t0 -= 1
layer.shapes_changed.emit([Shape("ripple", 608, 336, expires=time.monotonic() + RIPPLE_SECONDS * 0.55)])
layer.cursor_moved.emit(608.0, 336.0)
settle()
p = QPainter(desk)
p.drawImage(QPoint(0, 0), layer.grab().toImage())
b = bar(lambda o: o.state_changed.emit("working"))
p.drawImage(QPoint(W // 2 - b.width() // 2, H - b.height() - 14), b)
p.end()
scenes.append(("Working — screen-edge glow, cursor glides + ripple where it clicks", desk))

# 3. approval
desk = wallpaper(W, H)
p = QPainter(desk)
b = bar(lambda o: (o.state_changed.emit("working"), o.approval_requested.emit('click "Send"')))
p.drawImage(QPoint(W // 2 - b.width() // 2, H - b.height() - 14), b)
p.end()
scenes.append(("Needs your OK — only time text appears (also: errors, questions)", desk))

pad, label_h = 24, 28
canvas = QImage(W + pad * 2, (H + label_h + pad) * len(scenes) + pad, QImage.Format_ARGB32)
canvas.fill(QColor(20, 20, 24))
p = QPainter(canvas)
p.setFont(QFont("Segoe UI", 11, QFont.Bold))
y = pad
for name, img in scenes:
    p.setPen(QColor(230, 230, 235))
    p.drawText(pad, y + 18, name)
    y += label_h
    p.drawImage(QPoint(pad, y), img)
    y += H + pad
p.end()
canvas.save(str(out))
print(out)
