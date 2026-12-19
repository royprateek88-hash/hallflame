"""hallflame's floating flame.

A small pill at the bottom-center of the screen: just the flame, which shows state at a glance —
idle (dim, slow breathe), listening (pulses with your voice), speaking (bright flicker), working
(orbiting ring), approval (amber ring). Text only appears when you need to read it.
"""

from __future__ import annotations

import math
import time
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontDatabase, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

BG = QColor(17, 17, 21, 238)
BORDER = QColor(255, 255, 255, 22)
AMBER = QColor(255, 176, 32)
FLAME = QColor(255, 112, 24)
TEXT = "#f4f4f5"
MUTED = "#a1a1aa"
OK = "#4ade80"
BAD = "#f87171"


def _icon_font() -> str:
    families = set(QFontDatabase.families())
    for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if name in families:
            return name
    return ""


ICONS = {"mic": "", "mic_off": "", "keyboard": "", "stop": None,  # plain ■ reads better
         "check": "", "close": ""}
FALLBACK = {"mic": "🎤", "mic_off": "🔇", "keyboard": "⌨", "stop": "■", "check": "✓", "close": "✕"}


class FlameOrb(QWidget):
    """Animated state indicator."""

    def __init__(self, size: int = 40):
        super().__init__()
        self.setFixedSize(size, size)
        self.state = "idle"
        self.level = 0.0  # mic level 0..1
        self._t0 = time.monotonic()
        self._timer = QTimer(self, interval=33, timeout=self.update)
        self._timer.start()

    def set_level(self, level: float) -> None:
        # smooth: rise fast, fall slowly
        self.level = max(level, self.level * 0.85)

    def paintEvent(self, _e) -> None:  # noqa: N802
        t = time.monotonic() - self._t0
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        r_max = self.width() / 2 - 3

        if self.state == "idle":
            scale, bright = 0.55 + 0.04 * math.sin(t * 1.6), 0.45
        elif self.state == "listening":
            scale, bright = 0.62 + 0.33 * min(1.0, self.level * 3), 0.9
        elif self.state == "speaking":
            scale, bright = 0.78 + 0.08 * math.sin(t * 11) * math.sin(t * 3.7), 1.0
        else:  # working / approval
            scale, bright = 0.62 + 0.03 * math.sin(t * 4), 0.85
        r = r_max * scale

        glow = QRadialGradient(c, r * 1.5)
        glow.setColorAt(0.0, QColor(255, 150, 40, int(120 * bright)))
        glow.setColorAt(1.0, QColor(255, 90, 20, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, r * 1.5, r * 1.5)

        core = QRadialGradient(QPointF(c.x(), c.y() + r * 0.35), r * 1.1)
        core.setColorAt(0.0, QColor(255, 236, 160, int(255 * bright)))
        core.setColorAt(0.45, QColor(255, 140, 30, int(255 * bright)))
        core.setColorAt(1.0, QColor(220, 60, 20, int(235 * bright)))
        p.setBrush(core)
        flame = QPainterPath()
        # teardrop flame: round bottom, flickering tip
        tip_sway = math.sin(t * 5.3) * r * 0.12
        flame.moveTo(c.x() + tip_sway, c.y() - r * 1.15)
        flame.cubicTo(c.x() + r * 0.95, c.y() - r * 0.2, c.x() + r, c.y() + r * 0.9, c.x(), c.y() + r)
        flame.cubicTo(c.x() - r, c.y() + r * 0.9, c.x() - r * 0.95, c.y() - r * 0.2, c.x() + tip_sway,
                      c.y() - r * 1.15)
        p.drawPath(flame)

        if self.state in ("working", "approval"):
            pen = QPen(AMBER if self.state == "approval" else FLAME, 2.5, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            rect = QRectF(3, 3, self.width() - 6, self.height() - 6)
            if self.state == "working":
                p.drawArc(rect, int(-t * 360 * 16) % (360 * 16), 100 * 16)
            else:
                p.drawEllipse(rect)
        p.end()


class ElidedLabel(QLabel):
    """A label that shortens its text with … to fit, instead of clipping mid-letter."""

    def __init__(self, text: str = ""):
        super().__init__()
        self._full = text
        self.setMinimumWidth(40)
        from PySide6.QtWidgets import QSizePolicy

        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = " ".join(str(text).split())
        self._refresh()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._refresh()

    def _refresh(self) -> None:
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(40, self.width()))
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


class IconButton(QPushButton):
    def __init__(self, icon: str, tip: str, danger: bool = False):
        super().__init__()
        self._icon_font = _icon_font()
        self.set_icon(icon)
        self.setToolTip(tip)
        self.setFixedSize(32, 32)
        self.setCursor(Qt.PointingHandCursor)
        bg, hover, fg = ("#3b1d1d", "#5b2323", BAD) if danger else ("transparent", "#2a2a31", TEXT)
        font = f"font-family: '{self._icon_font}'; font-size: 14px;" if self._icon_font else "font-size: 14px;"
        self.setStyleSheet(f"QPushButton {{ background: {bg}; color: {fg}; border: none; border-radius: 16px;"
                           f" {font} }} QPushButton:hover {{ background: {hover}; }}"
                           f" QPushButton:checked {{ color: {BAD}; }}")

    def set_icon(self, icon: str) -> None:
        glyph = ICONS.get(icon) if self._icon_font else None
        self.setText(glyph or FALLBACK[icon])


class Overlay(QWidget):
    """A small floating flame at the bottom of the screen.

    No running commentary: it only shows text when you need to read something — an approval, a
    question, an error — and that fades away. Hover to reveal mute / type / stop. Drag to move,
    click the flame to make hallflame stop talking, right-click to quit.
    """

    status_changed = Signal(str)
    caption_changed = Signal(str)
    state_changed = Signal(str)       # idle | listening | speaking | working
    level_changed = Signal(float)
    steps_changed = Signal(list)      # kept for compatibility; not displayed (no step-by-step commentary)
    approval_requested = Signal(str)
    notice = Signal(str)              # something the user should read (error / question): shown briefly

    NOTICE_SECONDS = 6
    # status texts worth showing; everything else (e.g. "Clicking Save") stays hidden
    SHOW_STATUS = ("error", "stopped", "failed", "couldn't", "question", "reconnecting", "no ")

    def __init__(self, on_text: Callable[[str], None], on_stop: Callable[[], None],
                 on_mute: Callable[[bool], None], on_quit: Callable[[], None] | None = None,
                 on_resume: Callable[[], None] | None = None, on_hush: Callable[[], None] | None = None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self._on_decision: Callable[[bool], None] | None = None
        self._on_quit = on_quit or QApplication.quit
        self._on_hush = on_hush or (lambda: None)
        self._drag: QPointF | None = None
        self._drag_moved = False
        self._approval = False
        self._busy = False
        self._hover = False
        self._anchored = True  # stays at bottom-center until the user drags it

        self.orb = FlameOrb(34)
        self.orb.setCursor(Qt.PointingHandCursor)
        self.orb.setToolTip("hallflame — click to stop talking, drag to move, right-click to quit")

        self.text = ElidedLabel("")
        self.text.setStyleSheet(f"color: {TEXT}; font: 600 13px 'Segoe UI Variable Text', 'Segoe UI';")
        self.text.setTextFormat(Qt.PlainText)
        self.text.hide()

        self.mic = IconButton("mic", "Mute microphone")
        self.mic.setCheckable(True)
        self.mic.toggled.connect(lambda m: (on_mute(m), self.mic.set_icon("mic_off" if m else "mic"),
                                            self.mic.setToolTip("Unmute" if m else "Mute microphone"),
                                            self._layout_controls()))
        self.kbd = IconButton("keyboard", "Type a command")
        self.kbd.clicked.connect(self._toggle_input)
        self.stop = IconButton("stop", "Stop (or press Esc twice)", danger=True)
        self.stop.clicked.connect(on_stop)

        self.allow = QPushButton("Allow")
        self.deny = QPushButton("Deny")
        for b, bg in ((self.allow, "#16a34a"), (self.deny, "#3f3f46")):
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(f"QPushButton {{ background: {bg}; color: white; border: none; border-radius: 13px;"
                            " padding: 5px 12px; font: 600 12px 'Segoe UI'; }")
            b.hide()
        self.allow.clicked.connect(lambda: self._decide(True))
        self.deny.clicked.connect(lambda: self._decide(False))

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.orb)
        row.addWidget(self.text, 1)
        for w in (self.allow, self.deny, self.mic, self.kbd, self.stop):
            row.addWidget(w)

        self.input = QLineEdit(placeholderText="Tell hallflame what to do…")
        self.input.setFixedWidth(320)
        self.input.setStyleSheet(f"QLineEdit {{ background: #26262c; color: {TEXT}; border: 1px solid #3f3f46;"
                                 " border-radius: 12px; padding: 7px 12px; font: 13px 'Segoe UI'; }"
                                 " QLineEdit:focus { border-color: #ff7a1a; }")
        self.input.returnPressed.connect(lambda: self._submit(on_text))
        self.input.hide()

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 7, 8, 7)
        root.setSpacing(6)
        root.addLayout(row)
        root.addWidget(self.input)

        self._notice_timer = QTimer(self, singleShot=True, timeout=self._clear_text)

        self.status_changed.connect(self._on_status)
        self.caption_changed.connect(lambda _t: None)  # captions are not shown (no commentary)
        self.state_changed.connect(self._set_state)
        self.level_changed.connect(self.orb.set_level)
        self.approval_requested.connect(self._show_approval)
        self.notice.connect(self._show_notice)

        self._layout_controls()

    # ---------------------------------------------------------------- public

    def set_decision_handler(self, fn: Callable[[bool], None]) -> None:
        self._on_decision = fn

    # ---------------------------------------------------------------- state

    def _on_status(self, text: str) -> None:
        if any(text.lower().startswith(w) or w in text.lower()[:24] for w in self.SHOW_STATUS):
            self._show_notice(text)

    def _show_notice(self, text: str) -> None:
        if self._approval:
            return
        self.text.setText(text)
        self.text.show()
        self._notice_timer.start(self.NOTICE_SECONDS * 1000)
        self._layout_controls()

    def _clear_text(self) -> None:
        if not self._approval:
            self.text.setText("")
            self.text.hide()
            self._layout_controls()

    def _set_state(self, state: str) -> None:
        self._busy = state == "working"
        if not self._approval:
            self.orb.state = state
        self._layout_controls()

    def _show_approval(self, reason: str) -> None:
        self._approval = True
        self._notice_timer.stop()
        self.orb.state = "approval"
        self.text.setText(f"Allow: {reason}?")
        self.text.show()
        self.allow.show()
        self.deny.show()
        self._layout_controls()

    def _decide(self, ok: bool) -> None:
        self._approval = False
        self.allow.hide()
        self.deny.hide()
        self.orb.state = "working" if self._busy else "idle"
        self._clear_text()
        if self._on_decision:
            self._on_decision(ok)

    def _layout_controls(self) -> None:
        """Compact by default: just the flame. Controls appear on hover, while working, or when muted."""
        show = self._hover or self.input.isVisible() or self._approval
        self.mic.setVisible(show or self.mic.isChecked())
        self.kbd.setVisible(show)
        self.stop.setVisible(self._busy)
        self.text.setFixedWidth(0 if self.text.isHidden() else 260)
        self.layout().activate()
        self.setFixedSize(self.sizeHint())  # adjustSize() would keep Qt's minimum top-level width
        self._reanchor()

    def _reanchor(self) -> None:
        if not self._anchored:
            return
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - self.width() // 2, screen.bottom() - self.height() - 14)

    def _toggle_input(self) -> None:
        show = not self.input.isVisible()
        self.input.setVisible(show)
        self._layout_controls()
        if show:
            self.activateWindow()
            self.input.setFocus()

    def _submit(self, on_text: Callable[[str], None]) -> None:
        text = self.input.text().strip()
        if text:
            on_text(text)
        self.input.clear()
        self.input.hide()
        self._layout_controls()

    # ---------------------------------------------------------------- look & feel

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(AMBER if self._approval else BORDER, 1.5 if self._approval else 1))
        p.setBrush(BG)
        radius = min(24.0, rect.height() / 2)
        p.drawRoundedRect(rect, radius, radius)
        p.end()

    def enterEvent(self, _e) -> None:  # noqa: N802
        self._hover = True
        self._layout_controls()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = False
        QTimer.singleShot(600, lambda: (not self._hover) and self._layout_controls())

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        menu.setStyleSheet(f"QMenu {{ background: #1c1c21; color: {TEXT}; border: 1px solid #2f2f36;"
                           " border-radius: 8px; padding: 4px; font: 12px 'Segoe UI'; }"
                           " QMenu::item { padding: 6px 18px; border-radius: 6px; }"
                           " QMenu::item:selected { background: #2a2a31; }")
        menu.addAction("Type a command", self._toggle_input)
        menu.addAction("Move back to the bottom", lambda: (setattr(self, "_anchored", True), self._reanchor()))
        menu.addSeparator()
        menu.addAction("Quit hallflame", self._on_quit)
        menu.exec(e.globalPos())

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key_Escape and self.input.isVisible():
            self._toggle_input()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition() - QPointF(self.pos())
            self._drag_moved = False

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._drag is not None:
            new = (e.globalPosition() - self._drag).toPoint()
            if (new - self.pos()).manhattanLength() > 3:
                self._drag_moved = True
                self._anchored = False
                self.move(new)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self._drag is not None and not self._drag_moved and self.orb.geometry().contains(e.position().toPoint()):
            self._on_hush()  # a click on the flame: stop talking
        self._drag = None


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
