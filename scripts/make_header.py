"""Render the README header image: assets/header.png (1600x560)."""

from ui_parts import ROOT, card, pill, place, pointer

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient)

from hallflame.agent.reminders import Reminder
from hallflame.overlay.flame import paint_app_icon

W, H = 1600, 560
img = QImage(W, H, QImage.Format_ARGB32)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setRenderHint(QPainter.TextAntialiasing)
p.setRenderHint(QPainter.SmoothPixmapTransform)

# warm light background with soft colour blooms
bg = QLinearGradient(0, 0, W, H)
bg.setColorAt(0.0, QColor(255, 250, 244))
bg.setColorAt(1.0, QColor(252, 240, 246))
p.fillRect(img.rect(), bg)
for (x, y, r, col) in ((1250, 120, 420, (255, 170, 90, 70)), (1420, 470, 360, (255, 110, 150, 55)),
                       (180, 520, 380, (255, 200, 120, 40))):
    g = QRadialGradient(QPointF(x, y), r)
    g.setColorAt(0, QColor(*col))
    g.setColorAt(1, QColor(col[0], col[1], col[2], 0))
    p.setBrush(g)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(x, y), r, r)

# app icon
icon = QImage(176, 176, QImage.Format_ARGB32)
icon.fill(Qt.transparent)
ip = QPainter(icon)
paint_app_icon(ip, 176)
ip.end()
p.drawImage(QPointF(96, 120), icon)

# wordmark + tagline
p.setPen(QColor(24, 24, 27))
f = QFont("Segoe UI Variable Display", 86)
f.setWeight(QFont.Bold)
f.setLetterSpacing(QFont.PercentageSpacing, 97)
p.setFont(f)
p.drawText(QRectF(310, 110, 900, 130), Qt.AlignLeft | Qt.AlignVCenter, "hallflame")
p.setPen(QColor(82, 82, 91))
f2 = QFont("Segoe UI Variable Text", 30)
p.setFont(f2)
p.drawText(QRectF(314, 238, 900, 60), Qt.AlignLeft | Qt.AlignVCenter, "Talk to your Windows PC. Watch it work.")
f3 = QFont("Segoe UI Variable Text", 17)
p.setFont(f3)
p.setPen(QColor(113, 113, 122))
p.drawText(QRectF(316, 300, 900, 40), Qt.AlignLeft | Qt.AlignVCenter,
           "Open-source voice agent  ·  sees your screen  ·  you stay in charge")

# chips
chips = ["Gemini Live voice", "Real cursor", "Any model", "Guide mode",
         "Web answers with sources", "Reminders", "Memory", "Skills"]
x, y = 316, 362
f4 = QFont("Segoe UI Variable Text", 14)
f4.setWeight(QFont.DemiBold)
p.setFont(f4)
for c in chips:
    w = p.fontMetrics().horizontalAdvance(c) + 32
    if x + w > 1010:
        x, y = 316, y + 50
    p.setPen(QPen(QColor(234, 88, 12, 90), 1.2))
    p.setBrush(QColor(255, 255, 255, 190))
    p.drawRoundedRect(QRectF(x, y, w, 38), 19, 19)
    p.setPen(QColor(194, 65, 12))
    p.drawText(QRectF(x, y, w, 38), Qt.AlignCenter, c)
    x += w + 12

# mock: a window being worked on, with hallflame's real pill above it and its shard as the pointer
win = QRectF(1100, 168, 400, 270)
p.setPen(Qt.NoPen)
p.setBrush(QColor(0, 0, 0, 22))
p.drawRoundedRect(win.translated(0, 10), 16, 16)
p.setBrush(QColor(255, 255, 255))
p.drawRoundedRect(win, 14, 14)
p.setBrush(QColor(244, 244, 246))
path = QPainterPath()
path.addRoundedRect(QRectF(win.left(), win.top(), win.width(), 44), 14, 14)
p.drawPath(path)
p.drawRect(QRectF(win.left(), win.top() + 30, win.width(), 14))
for i, wdt in enumerate((300, 240)):
    p.setBrush(QColor(228, 228, 231))
    p.drawRoundedRect(QRectF(win.left() + 28, win.top() + 76 + i * 34, wdt, 14), 7, 7)
btn = QRectF(win.left() + 150, win.bottom() - 134, 128, 42)
p.setBrush(QColor(37, 99, 235))
p.drawRoundedRect(btn, 9, 9)
p.setPen(QColor(255, 255, 255))
fb = QFont("Segoe UI Variable Text", 14)
fb.setWeight(QFont.DemiBold)
p.setFont(fb)
p.drawText(btn.adjusted(20, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, "Save")
# glow edge around the mock window
for i in range(6, 0, -1):
    gg = QLinearGradient(win.topLeft(), win.bottomRight())
    gg.setColorAt(0, QColor(255, 112, 24, 26 * i))
    gg.setColorAt(1, QColor(255, 80, 140, 22 * i))
    p.setPen(QPen(gg, 1))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(win.adjusted(-7 + i, -7 + i, 7 - i, 7 - i), 18, 18)
place(p, pill(lambda o: o.state_changed.emit("working")), QPointF(win.center().x(), 108), 1.7)
pointer(p, QPointF(btn.right() - 32, btn.top() + 16), "working", "Clicking", 1.7)
# a real reminder card
c = card(lambda cards: cards.reminder.emit(Reminder("Send Asha the invoice", task="open the invoice"), "17:00"), 1.15)
at = QPointF(win.left() - 60, win.bottom() - 14)
for i in range(8):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 5))
    p.drawRoundedRect(QRectF(at.x() - 4 + i, at.y() + 2 + i, c.width() + 8 - 2 * i, c.height() + 8 - i), 20, 20)
p.drawImage(at, c)
p.end()

out = ROOT / "assets" / "header.png"
img.save(str(out))
print(out)
