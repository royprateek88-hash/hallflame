"""Render assets/states.png: what the pill and the pointer look like in every state (for the README)."""

from ui_parts import ROOT, font, pill, place, pointer

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen


def rest(o):
    o.presence.state()
    o.presence._since -= 60  # it has been listening for a while: the word has folded away


PILLS = [
    ("Listening", "Mic is on, go ahead", rest, 0.0),
    ("Hearing you", "The bars follow your voice", lambda o: None, 0.5),
    ("Thinking", "Got it, working out what to do", lambda o: o.state_changed.emit("thinking"), 0.0),
    ("Working", "On it. Stop is right there", lambda o: o.state_changed.emit("working"), 0.0),
    ("Speaking", "hallflame is talking", lambda o: o.state_changed.emit("speaking"), 0.45),
    ("Mic off", "Grey flame: it can't hear you", lambda o: o.mic.setChecked(True), 0.0),
    ("Screen off", "It doesn't watch your screen", lambda o: (rest(o), o.set_sharing(False)), 0.0),
    ("Offline", "No connection", lambda o: o.net_changed.emit("offline", ""), 0.0),
]
POINTERS = [("working", "Clicking"), ("working", "Typing"), ("working", "Opening"), ("approval", ""), ("done", ""),
            ("error", ""), ("stopped", "")]

W, H = 1600, 640
img = QImage(W, H, QImage.Format_ARGB32)
img.fill(QColor(255, 250, 246))
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setRenderHint(QPainter.SmoothPixmapTransform)


def heading(y: float, text: str) -> None:
    p.setFont(font(20, QFont.DemiBold))
    p.setPen(QColor(194, 65, 12))
    p.drawText(QRectF(50, y, W - 100, 30), Qt.AlignLeft | Qt.AlignVCenter, text)


heading(28, "The pill at the top of your screen")
cell = (W - 100) / 4
for i, (name, what, setup, loud) in enumerate(PILLS):
    x, y = 50 + (i % 4) * cell, 74 + (i // 4) * 170
    p.setPen(QPen(QColor(240, 225, 215), 1))
    p.setBrush(QColor(255, 255, 255))
    p.drawRoundedRect(QRectF(x + 6, y, cell - 12, 154), 16, 16)
    place(p, pill(setup, loud), QPointF(x + cell / 2, y + 52), 1.5)
    p.setPen(QColor(24, 24, 27))
    p.setFont(font(19, QFont.DemiBold))
    p.drawText(QRectF(x, y + 92, cell, 26), Qt.AlignCenter, name)
    p.setPen(QColor(100, 100, 110))
    p.setFont(font(16))
    p.drawText(QRectF(x, y + 118, cell, 24), Qt.AlignCenter, what)

heading(432, "Around your mouse pointer, whenever it's doing something")
p.setPen(QPen(QColor(240, 225, 215), 1))
p.setBrush(QColor(255, 255, 255))
p.drawRoundedRect(QRectF(56, 478, W - 112, 126), 16, 16)
step = (W - 112) / len(POINTERS)
for i, (state, word) in enumerate(POINTERS):
    pointer(p, QPointF(56 + i * step + 48, 516), state, word, 1.5)
p.end()
out = ROOT / "assets" / "states.png"
img.save(str(out))
print(out)
