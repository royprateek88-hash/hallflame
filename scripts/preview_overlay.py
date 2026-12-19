"""Render the overlay in several states to a PNG (no window is shown)."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QApplication

from hallflame.overlay.window import Overlay

app = QApplication(sys.argv)
out = Path(sys.argv[1] if len(sys.argv) > 1 else "overlay-preview.png")


def make(setup):
    o = Overlay(on_text=lambda t: None, on_stop=lambda: None, on_mute=lambda m: None)
    setup(o)
    app.processEvents()
    o.adjustSize()
    time.sleep(0.05)
    app.processEvents()
    return o.grab().toImage()


states = [
    ("Idle", lambda o: None),
    ("Listening", lambda o: (o.state_changed.emit("listening"), o.level_changed.emit(0.25),
                             o.caption_changed.emit('You: "open notepad and type hello world"'))),
    ("Working", lambda o: (o.state_changed.emit("working"), o.status_changed.emit('Typing into "Text editor"'),
                           o.caption_changed.emit('You: "open notepad and type hello world"'),
                           o.steps_changed.emit(["Opened Notepad", "Typing \"hello world\""]))),
    ("Approval", lambda o: (o.state_changed.emit("working"), o.approval_requested.emit('click "Send"'))),
    ("Typing a command", lambda o: (o._toggle_input(), o.input.setText("open chrome as Work"))),
]
images = [(name, make(fn)) for name, fn in states]

pad, label_h = 40, 26
w = max(img.width() for _n, img in images) + pad * 2
h = sum(img.height() + label_h + 18 for _n, img in images) + pad
canvas = QImage(w, h, QImage.Format_ARGB32)
p = QPainter(canvas)
g = QLinearGradient(0, 0, w, h)
g.setColorAt(0, QColor(46, 72, 112))
g.setColorAt(1, QColor(118, 74, 98))
p.fillRect(canvas.rect(), g)
p.setFont(QFont("Segoe UI", 10, QFont.Bold))
y = pad // 2
for name, img in images:
    p.setPen(QColor(255, 255, 255, 200))
    p.drawText(pad, y + 18, name)
    y += label_h
    p.drawImage(QPoint(pad, y), img)
    y += img.height() + 18
p.end()
canvas.save(str(out))
print(out)
