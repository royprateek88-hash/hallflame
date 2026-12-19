"""Render hallflame's app icon to assets/hallflame.ico (multi-size) and assets/hallflame.png."""

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from hallflame.overlay.flame import paint_app_icon

app = QApplication(sys.argv)
out = ROOT / "assets"
out.mkdir(exist_ok=True)


def render(size: int) -> Image.Image:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    paint_app_icon(p, size)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data())))


big = render(256)
big.save(out / "hallflame.png")
big.save(out / "hallflame.ico", sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
print(out / "hallflame.ico")
