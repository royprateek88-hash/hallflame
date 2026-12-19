"""Render the README header image: assets/header.png (1600x560)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient)
from PySide6.QtWidgets import QApplication

from hallflame.overlay.flame import paint_app_icon, paint_flame

app = QApplication(sys.argv)
W, H = 1600, 560
img = QImage(W, H, QImage.Format_ARGB32)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setRenderHint(QPainter.TextAntialiasing)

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
chips = ["Gemini Live voice", "Real cursor", "Guide mode", "Routines", "Any model"]
x = 316
f4 = QFont("Segoe UI Variable Text", 14)
f4.setWeight(QFont.DemiBold)
p.setFont(f4)
for c in chips:
    w = p.fontMetrics().horizontalAdvance(c) + 32
    p.setPen(QPen(QColor(234, 88, 12, 90), 1.2))
    p.setBrush(QColor(255, 255, 255, 190))
    p.drawRoundedRect(QRectF(x, 372, w, 38), 19, 19)
    p.setPen(QColor(194, 65, 12))
    p.drawText(QRectF(x, 372, w, 38), Qt.AlignCenter, c)
    x += w + 12

# mock: a window with hallflame's glass pill on top, a glow edge and a click ripple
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
for i, wdt in enumerate((300, 240, 270)):
    p.setBrush(QColor(228, 228, 231))
    p.drawRoundedRect(QRectF(win.left() + 28, win.top() + 76 + i * 34, wdt, 14), 7, 7)
btn = QRectF(win.right() - 128, win.bottom() - 62, 100, 38)
p.setBrush(QColor(37, 99, 235))
p.drawRoundedRect(btn, 9, 9)
p.setPen(QColor(255, 255, 255))
fb = QFont("Segoe UI Variable Text", 14)
fb.setWeight(QFont.DemiBold)
p.setFont(fb)
p.drawText(btn, Qt.AlignCenter, "Save")
c = btn.center()
for r, a in ((30, 120), (18, 200)):
    p.setPen(QPen(QColor(255, 122, 26, a), 3))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(c, r, r)
# cursor
cur = QPainterPath(QPointF(c.x() + 4, c.y() + 2))
for dx, dy in ((0, 28), (7, 21), (12, 32), (17, 30), (12, 19), (22, 19)):
    cur.lineTo(c.x() + 4 + dx, c.y() + 2 + dy)
cur.closeSubpath()
p.setPen(QPen(QColor(255, 255, 255), 2))
p.setBrush(QColor(24, 24, 27))
p.drawPath(cur)
# glow edge around the mock window
for i in range(6, 0, -1):
    gg = QLinearGradient(win.topLeft(), win.bottomRight())
    gg.setColorAt(0, QColor(255, 112, 24, 26 * i))
    gg.setColorAt(1, QColor(255, 80, 140, 22 * i))
    p.setPen(QPen(gg, 1))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(win.adjusted(-7 + i, -7 + i, 7 - i, 7 - i), 18, 18)
# the glass pill above the window
pill = QRectF(1232, 98, 136, 52)
p.setPen(QPen(QColor(255, 255, 255, 230), 1.2))
p.setBrush(QColor(255, 255, 255, 170))
p.drawRoundedRect(pill, 12, 12)
paint_flame(p, QRectF(pill.left() + 8, pill.top() + 6, 40, 40))
p.setPen(QPen(QColor(255, 122, 26), 2.2, Qt.SolidLine, Qt.RoundCap))
p.drawArc(QRectF(pill.left() + 6, pill.top() + 4, 44, 44), 30 * 16, 110 * 16)
p.setPen(Qt.NoPen)
p.setBrush(QColor(254, 226, 226))
p.drawEllipse(QPointF(pill.right() - 30, pill.center().y()), 16, 16)
p.setBrush(QColor(220, 38, 38))
p.drawRect(QRectF(pill.right() - 35, pill.center().y() - 5, 10, 10))
p.end()

out = ROOT / "assets" / "header.png"
img.save(str(out))
print(out)
