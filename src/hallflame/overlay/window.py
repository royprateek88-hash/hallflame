"""hallflame's floating flame.

A small pill at the top-center of the screen: just the flame, which shows state at a glance —
- mic live: a faint breathing ring; hearing you: heat-wave ripples that follow your voice;
  hallflame speaking: a different, softer outward wave that follows its voice (so silence from your
  speakers points at the speakers, not hallflame); muted: dim flame with a slashed dot; offline: no ripples.
- the pill's outline acknowledges you like a smart-speaker ring: an orange sweep when a request is
  received, a soft glow while working, red pulses on an error, amber while it waits for your approval.
- a small signal icon appears only when the network is slow (amber) or down (red).
Text only appears when you need to read it.
"""

from __future__ import annotations

import math
import time
from typing import Callable

from PySide6.QtCore import (QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, QVariantAnimation,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFontDatabase, QGuiApplication, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout, QWidget)

BG = QColor(252, 252, 253, 245)          # light mode: near-white
GLASS_RADIUS = 8.0  # Windows 11 rounds its own (acrylic) blur at 8 px; used only as a fallback
FALLBACK_RADIUS = 16.0  # hallflame's own frosted glass (and the plain fallback) can be rounder
OWN_TINT = QColor(246, 244, 242, 178)  # frosted warm white veil over the blurred backdrop (~70%)
BACKDROP_MS = 120    # how often the blurred backdrop behind the pill is refreshed
BACKDROP_PAD = 14    # extra area captured around the pill so its edges blur naturally (physical px)
GLASS_TINT = (246, 244, 242)  # frosted warm white (was pure white)
GLASS_ALPHA = 0x2C            # tint strength: a little more see-through than before (0x38)
GLASS_FALLBACK = QColor(246, 244, 242, 150)  # see-through light glass when Windows blur isn't available
BORDER = QColor(0, 0, 0, 28)
AMBER = QColor(255, 176, 32)
FLAME = QColor(255, 112, 24)
TEXT = "#18181b"
MUTED = "#52525b"
OK = "#4ade80"
BAD = "#f87171"
RED = QColor(232, 52, 72)
ORB_SIZE = 32       # the notch: smaller than before (38)
BUTTON_SIZE = 28    # (was 32)
FRAME_FAST_MS = 16  # 60 fps only while something sweeps: ripples, the acknowledgement outline
FRAME_REST_MS = 50  # 20 fps while nothing happens: the flame only sways by about a pixel then
FRAME_IDLE_MS = 33  # ~30 fps for the breathing flame / working glow (the easing is time-based, so it's smooth)


def _noise_texture() -> QImage:
    """A faint, fixed grain so the glass reads as frosted rather than flat (deterministic, tiled)."""
    import random

    img = QImage(64, 64, QImage.Format_ARGB32)
    rnd = random.Random(7)
    for y in range(64):
        for x in range(64):
            v = rnd.randint(0, 255)
            img.setPixelColor(x, y, QColor(v, v, v, rnd.randint(0, 9)))
    return img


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
    """Animated state indicator: the flame plus ripples that show the mic is live and hearing you."""

    # per state: (flame scale, brightness)
    TARGETS = {"idle": (1.0, 0.85), "listening": (1.05, 0.95), "speaking": (1.12, 1.0),
               "working": (1.02, 0.95), "approval": (1.02, 1.0)}
    HEAR_THRESHOLD = 0.06   # mic level that counts as "hearing a voice"
    RIPPLE_LIFE = 0.85      # seconds a ripple takes to spread and fade

    def __init__(self, size: int = ORB_SIZE):
        super().__init__()
        self.setFixedSize(size, size)
        self.state = "idle"
        self.level = 0.0       # mic level 0..1
        self.muted = False
        self.online = True     # False: no connection, so no "listening" ripples (they'd be a lie)
        self.playback_level: Callable[[], float] = lambda: 0.0  # hallflame's voice loudness 0..1
        self._scale, self._bright, self._ring = 1.0, 0.85, 0.0  # eased current values
        self._ripples: list[tuple[float, float, str]] = []      # (born, strength, "hear" | "speak")
        self._last_spawn = 0.0
        self._t0 = time.monotonic()
        self._last = self._t0
        # no timer of its own: the Overlay drives every frame (two free-running timers doubled the repaints,
        # and on a translucent window each orb repaint repaints the whole pill under it anyway)

    def wants_fast(self) -> bool:
        """Ripples are spreading: they need 60 fps to look smooth."""
        return bool(self._ripples)

    def at_rest(self) -> bool:
        """Nobody is talking and nothing is running: only the slow breathing is left to draw."""
        return (self.state in ("idle", "listening") and self.level < self.HEAR_THRESHOLD
                and not self._ripples and self._ring < 0.02)

    def set_level(self, level: float) -> None:
        # smooth: rise fast, fall slowly
        self.level = max(min(1.0, level), self.level * 0.85)

    def _spawn(self, now: float) -> None:
        """New ripples while it hears you (mic) or while it speaks (playback), faster when louder."""
        if self.muted or not self.online:
            return
        speak = self.playback_level() if self.state == "speaking" else 0.0
        hear = self.level if self.state != "speaking" else 0.0
        kind, strength = ("speak", speak) if speak > hear else ("hear", hear)
        if strength < self.HEAR_THRESHOLD:
            return
        gap = 0.42 - 0.24 * min(1.0, strength * 2)
        if now - self._last_spawn >= gap:
            self._last_spawn = now
            self._ripples.append((now, min(1.0, 0.35 + strength * 1.6), kind))

    def paintEvent(self, _e) -> None:  # noqa: N802
        from hallflame.overlay.flame import paint_flame

        now = time.monotonic()
        t, dt = now - self._t0, min(0.1, now - self._last)
        self._last = now
        scale, bright = self.TARGETS.get(self.state, self.TARGETS["idle"])
        if self.state == "idle":
            scale += 0.02 * math.sin(t * 1.6)  # slow breathing
        elif self.state == "listening":
            scale += 0.12 * min(1.0, self.level * 3)  # grows with your voice
        elif self.state == "speaking":
            scale += 0.05 * math.sin(t * 9) * math.sin(t * 3.1)
        if self.muted:
            bright = 0.45
        elif not self.online:
            bright = 0.6
        # ease toward the target instead of jumping between states
        k = 1 - math.exp(-dt * 10)
        self._scale += (scale - self._scale) * k
        self._bright += (bright - self._bright) * k
        ring_target = 1.0 if self.state in ("working", "approval") else 0.0
        self._ring += (ring_target - self._ring) * (1 - math.exp(-dt * 8))

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        outer = self.width() / 2 - 1.0
        self._paint_ripples(p, c, outer, now, t)
        inset = 5
        paint_flame(p, QRectF(inset, inset, self.width() - 2 * inset, self.height() - 2 * inset),
                    t=t, intensity=self._bright, scale=self._scale)
        if self._ring > 0.02:
            color = QColor(AMBER if self.state == "approval" else FLAME)
            color.setAlphaF(self._ring)
            p.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            rect = QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)
            if self.state == "approval":
                p.drawEllipse(rect)
            else:
                # a comet-like arc that speeds up and slows down as it goes round
                angle = (t * 300 + 40 * math.sin(t * 2.2)) % 360
                p.drawArc(rect, int(-angle * 16), int(110 * 16))
        if self.muted:  # small slashed dot, bottom-right
            d = QPointF(self.width() - 6.5, self.height() - 6.5)
            p.setPen(QPen(QColor(255, 255, 255, 230), 1.2))
            p.setBrush(QColor(63, 63, 70))
            p.drawEllipse(d, 4.6, 4.6)
            p.setPen(QPen(QColor(255, 255, 255), 1.4, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(d.x() - 2.2, d.y() + 2.2), QPointF(d.x() + 2.2, d.y() - 2.2))
        p.end()

    def _paint_ripples(self, p: QPainter, c: QPointF, outer: float, now: float, t: float) -> None:
        self._spawn(now)
        self._ripples = [r for r in self._ripples if now - r[0] < self.RIPPLE_LIFE]
        inner = outer * 0.42
        p.setBrush(Qt.NoBrush)
        # mic live and connected, nothing heard: a faint breathing ring says "I'm listening"
        if not self.muted and self.online and self.state in ("idle", "listening") and not self._ripples:
            a = 0.10 + 0.07 * (0.5 + 0.5 * math.sin(t * 2 * math.pi / 4.0))
            col = QColor(FLAME)
            col.setAlphaF(a)
            p.setPen(QPen(col, 1.2))
            p.drawEllipse(c, outer - 1.5, outer - 1.5)
        for born, strength, kind in self._ripples:
            age = (now - born) / self.RIPPLE_LIFE
            ease = 1 - (1 - age) ** 2
            r = inner + (outer - inner) * ease
            col = QColor(FLAME) if kind == "hear" else QColor(AMBER)
            col.setAlphaF(max(0.0, strength * (1 - age) * (0.85 if kind == "hear" else 0.6)))
            if kind == "hear":
                # heat wave: the ring shimmers as it spreads
                path = QPainterPath()
                n = 36
                for i in range(n + 1):
                    th = 2 * math.pi * i / n
                    rr = r + 0.9 * strength * math.sin(th * 6 + t * 9 + born * 3)
                    pt = QPointF(c.x() + rr * math.cos(th), c.y() + rr * math.sin(th))
                    path.moveTo(pt) if i == 0 else path.lineTo(pt)
                p.setPen(QPen(col, 1.5))
                p.drawPath(path)
            else:
                # hallflame talking: a smooth, softer wave (dashed), so it reads differently from yours
                p.setPen(QPen(col, 1.3, Qt.DashLine, Qt.RoundCap))
                p.drawEllipse(c, r, r)


class NetIcon(QWidget):
    """Signal bars shown only when the network is slow (amber) or down / reconnecting (red)."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(16, 16)
        self.state = "good"
        self._t0 = time.monotonic()
        self._timer = QTimer(self, interval=200, timeout=self.update)
        self.hide()

    def set_state(self, state: str, detail: str) -> None:
        self.state = state
        self.setToolTip(detail)
        if state == "connecting":  # only these bars move (a step every 400 ms)
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = time.monotonic() - self._t0
        color = QColor(RED) if self.state == "offline" else QColor(217, 119, 6)
        dim = QColor(161, 161, 170, 110)
        lit = {"slow": 2, "offline": 0, "connecting": int(t * 2.5) % 4}.get(self.state, 3)
        for i in range(3):
            h = 4 + i * 3.5
            rect = QRectF(2 + i * 4.5, 13.5 - h, 3, h)
            p.setPen(Qt.NoPen)
            p.setBrush(color if i < lit else dim)
            p.drawRoundedRect(rect, 1, 1)
        if self.state == "offline":  # crossed dot
            p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(10.5, 2.5), QPointF(14.5, 6.5))
            p.drawLine(QPointF(14.5, 2.5), QPointF(10.5, 6.5))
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
        self.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.setCursor(Qt.PointingHandCursor)
        bg, hover, fg = ("#fee2e2", "#fecaca", "#dc2626") if danger else ("transparent", "#ececf0", TEXT)
        font = f"font-family: '{self._icon_font}'; font-size: 13px;" if self._icon_font else "font-size: 13px;"
        self.setStyleSheet(f"QPushButton {{ background: {bg}; color: {fg}; border: none; border-radius: 14px;"
                           f" {font} }} QPushButton:hover {{ background: {hover}; }}"
                           f" QPushButton:checked {{ color: {BAD}; }}")

    def set_icon(self, icon: str) -> None:
        glyph = ICONS.get(icon) if self._icon_font else None
        self.setText(glyph or FALLBACK[icon])


class Overlay(QWidget):
    """A small floating flame at the top-center of the screen (drag it anywhere).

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
    change_key_requested = Signal(bool)  # True = the current key was rejected (thread-safe)
    backdrop_ready = Signal(object)   # blurred backdrop (QImage) from the capture thread
    ack_changed = Signal(str)         # "received" | "error" | "done": the outline acknowledges it
    net_changed = Signal(str, str)    # network state ("good" | "slow" | "offline" | "connecting"), detail
    mic_toggle_requested = Signal()   # Ctrl+Alt+Space (from the keyboard-hook thread): flip the mic button
    approval_cancelled = Signal()     # the approval was settled elsewhere (Stop, Esc, voice, task end)

    NOTICE_SECONDS = 6
    # status texts worth showing; everything else (e.g. "Clicking Save") stays hidden
    # matched at the START only: progress lines embed target names ('Clicking "No thanks"', 'Switching to
    # Error log') that must not read as problems
    SHOW_STATUS = ("error", "stopped", "failed", "couldn", "question", "reconnecting")
    ERROR_STATUS = ("error", "failed", "couldn't", "could not", "didn't understand")

    def __init__(self, on_text: Callable[[str], None], on_stop: Callable[[], None],
                 on_mute: Callable[[bool], None], on_quit: Callable[[], None] | None = None,
                 on_resume: Callable[[], None] | None = None, on_hush: Callable[[], None] | None = None,
                 on_change_key: Callable[[], None] | None = None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_AlwaysShowToolTips)  # the pill never becomes the active window, but has tooltips
        self.setMouseTracking(True)
        self._on_decision: Callable[[bool], None] | None = None
        self._on_quit = on_quit or QApplication.quit
        self._on_hush = on_hush or (lambda: None)
        self._on_change_key = on_change_key
        if on_change_key is not None:
            self.change_key_requested.connect(lambda bad: on_change_key(bad))
        self._drag: QPointF | None = None
        self._drag_moved = False
        self._approval = False
        self._busy = False
        self._hover = False
        self._anchored = True  # stays at top-center until the user drags it
        self._glass = False       # Windows acrylic blur active? (fallback when hallflame's own glass isn't)
        self._own_glass = False   # hallflame draws its own blur (and the pill is hidden from screenshots)
        self._backdrop = None     # the blurred screen area behind the pill (QImage)
        self._backdrop_box: tuple[int, int, int, int, float] | None = None  # physical x, y, w, h + dpr
        self._backdrop_on = False
        self._backdrop_wake = None  # threading.Event, set to refresh right away (e.g. after a move)
        self.backdrop_ready.connect(self._set_backdrop)
        self._glass_tried = False
        self._shown_once = False
        self._size_anim = QVariantAnimation(self, duration=200, easingCurve=QEasingCurve.OutCubic)
        self._size_anim.valueChanged.connect(self._apply_size)
        self._fade_in = QPropertyAnimation(self, b"windowOpacity", self, duration=260,
                                           easingCurve=QEasingCurve.OutCubic, startValue=0.0, endValue=1.0)

        self.orb = FlameOrb(ORB_SIZE)
        self.net = NetIcon()
        self._ack: tuple[str, float] | None = None  # outline animation: (kind, start)
        self._noise = _noise_texture()
        self._anim = QTimer(self, interval=FRAME_IDLE_MS, timeout=self._animate)  # the only animation clock
        self._anim.setTimerType(Qt.PreciseTimer)  # a coarse 33 ms timer snaps to Windows' 15.6 ms ticks (~21 fps)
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
        for b, bg in ((self.allow, "#16a34a"), (self.deny, "#71717a")):
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(f"QPushButton {{ background: {bg}; color: white; border: none; border-radius: 13px;"
                            " padding: 5px 12px; font: 600 12px 'Segoe UI'; }")
            b.hide()
        self.allow.clicked.connect(lambda: self._decide(True))
        self.deny.clicked.connect(lambda: self._decide(False))

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.orb)
        row.addWidget(self.net)
        row.addWidget(self.text, 1)
        for w in (self.allow, self.deny, self.mic, self.kbd, self.stop):
            row.addWidget(w)

        self.input = QLineEdit(placeholderText="Tell hallflame what to do…")
        self.input.setFixedWidth(320)
        self.input.setStyleSheet(f"QLineEdit {{ background: #ffffff; color: {TEXT}; border: 1px solid #d4d4d8;"
                                 " border-radius: 12px; padding: 7px 12px; font: 13px 'Segoe UI'; }"
                                 " QLineEdit:focus { border-color: #ff7a1a; }")
        self.input.returnPressed.connect(lambda: self._submit(on_text))
        self.input.hide()

        # The controls live in their own child widget, always at their natural size and pinned to the pill's
        # left edge. While the pill grows or shrinks they ride that edge and get revealed / covered, instead of
        # being squeezed into a pill that's still the old size.
        self.content = QWidget(self)
        root = QVBoxLayout(self.content)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(5)
        root.addLayout(row)
        root.addWidget(self.input)

        self._notice_timer = QTimer(self, singleShot=True, timeout=self._clear_text)

        self.status_changed.connect(self._on_status)
        self.caption_changed.connect(lambda _t: None)  # captions are not shown (no commentary)
        self.state_changed.connect(self._set_state)
        self.level_changed.connect(self.orb.set_level)
        self.approval_requested.connect(self._show_approval)
        self.notice.connect(self._show_notice)
        self.ack_changed.connect(self._start_ack)
        self.net_changed.connect(self._set_net)
        self.mic.toggled.connect(lambda m: setattr(self.orb, "muted", m))
        # the button is the one source of truth for mute: toggle() flips it on the GUI thread and emits
        # toggled once, which updates voice, icon and flame together
        self.mic_toggle_requested.connect(self.mic.toggle)
        self.approval_cancelled.connect(self._cancel_approval)

        self._layout_controls()

    # ---------------------------------------------------------------- public

    def set_decision_handler(self, fn: Callable[[bool], None]) -> None:
        self._on_decision = fn

    # ---------------------------------------------------------------- state

    def _on_status(self, text: str) -> None:
        low = text.lower().lstrip()
        if low.startswith("ready"):  # back online: drop a stale "Reconnecting…" right away
            if self.text.full_text().lower().startswith("reconnecting"):
                self._notice_timer.stop()
                self._clear_text()
            return
        if low.startswith(self.SHOW_STATUS):
            self._show_notice(text)
        if low.startswith(self.ERROR_STATUS):
            self._start_ack("error")

    # ---------------------------------------------------------------- acknowledgement outline

    ACK_SECONDS = {"received": 0.7, "error": 1.3, "done": 0.6}

    def _start_ack(self, kind: str) -> None:
        if kind == "done" and self._ack and self._ack[0] == "error":
            return  # no "done" after a failure
        self._ack = (kind, time.monotonic())
        self._kick()

    def _set_net(self, state: str, detail: str) -> None:
        self.net.set_state(state, detail)
        self.orb.online = state not in ("offline", "connecting")
        visible = state != "good"
        if visible != self.net.isVisible():
            self.net.setVisible(visible)
            self._layout_controls()

    def _kick(self) -> None:
        self._anim.setInterval(FRAME_FAST_MS if self._ack else FRAME_IDLE_MS)
        self.update()

    def _animate(self) -> None:
        """One frame: repaint only what moves, as often as it needs."""
        now = time.monotonic()
        if self._ack and now - self._ack[1] > self.ACK_SECONDS.get(self._ack[0], 1.0):
            self._ack = None
            self.update()  # one last frame wipes the finished outline
        elif self._ack is not None or self._busy:
            self.update()  # the outline moves: the whole pill (this repaints the flame too)
        else:
            self.orb.update()  # only the flame moves
        if self._ack is not None or self.orb.wants_fast():
            want = FRAME_FAST_MS
        else:
            want = FRAME_REST_MS if self.orb.at_rest() else FRAME_IDLE_MS
        if self._anim.interval() != want:
            self._anim.setInterval(want)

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
        was_busy = self._busy
        self._busy = state == "working"
        if self._busy:
            self._kick()  # soft working outline
        elif was_busy:
            self._start_ack("done")
            if self._approval:  # backstop: the task ended (even by an exception) while it waited.
                self._decide(False)  # Answer it too: a hidden card must not leave the question open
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
        self._cancel_approval()
        if self._on_decision:
            self._on_decision(ok)

    def _cancel_approval(self) -> None:
        """Dismiss the Allow/Deny card (safe to call when none is showing)."""
        if not self._approval:
            return
        self._approval = False
        self.allow.hide()
        self.deny.hide()
        self.orb.state = "working" if self._busy else "idle"
        self._clear_text()
        self.update()  # amber edge off

    def _layout_controls(self) -> None:
        """Compact by default: just the flame. Controls appear on hover, while working, or when muted."""
        show = self._hover or not self.input.isHidden() or self._approval
        self._fade(self.mic, show or self.mic.isChecked())
        self._fade(self.kbd, show)
        self._fade(self.stop, self._busy)
        self.text.setFixedWidth(0 if self.text.isHidden() else 260)
        self.content.layout().activate()
        target = self.content.sizeHint()
        self.content.setGeometry(0, 0, target.width(), target.height())
        if not self.isVisible() or self.size() == target:
            self._apply_size(target)
            return
        # glide to the new size instead of jumping
        self._size_anim.stop()
        self._size_anim.setStartValue(self.size())
        self._size_anim.setEndValue(target)
        self._size_anim.start()

    def sizeHint(self):  # noqa: N802
        return self.content.sizeHint()

    def _apply_size(self, size) -> None:
        """Resize (and keep it centred) in ONE geometry change: resizing then moving separately made the
        pill jitter sideways on every animation frame."""
        from PySide6.QtCore import QRect

        w, h = size.width(), size.height()
        if self._anchored:
            screen = QApplication.primaryScreen().availableGeometry()
            x, y = screen.center().x() - w // 2, screen.top() + 12
        else:
            x, y = self.x(), self.y()
        self.setMinimumSize(1, 1)
        self.setMaximumSize(16777215, 16777215)
        self.setGeometry(QRect(x, y, w, h))
        self._update_region()

    def _update_region(self) -> None:
        """(Window shape comes from Windows 11's rounded corners; clipping regions don't work on
        translucent windows, so nothing to do per resize.)"""

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._anim.start()
        if not self._glass_tried:
            self._glass_tried = True
            from hallflame.overlay.glass import enable_acrylic, exclude_from_capture, round_corners, set_no_activate

            if self._native():
                # clicking the pill (mute, hush, drag) must not steal the keyboard from your app
                set_no_activate(int(self.winId()), True)
            # Preferred: our own frosted glass. Hiding the pill from capture is what makes it possible (we
            # capture what's behind it, not the pill itself), and keeps it out of screenshots and recordings.
            self._own_glass = self._native() and exclude_from_capture(int(self.winId()))
            if self._own_glass:
                self._start_backdrop_thread()
            elif self._native():  # older Windows: let Windows blur it (8 px corners), or plain see-through
                self._glass = (enable_acrylic(int(self.winId()), GLASS_TINT, GLASS_ALPHA)
                               and round_corners(int(self.winId())))
                if not self._glass:
                    enable_acrylic_off(int(self.winId()))
        if self._own_glass:
            self._backdrop_on = True
            self._note_box()
        self._update_region()
        if not self._shown_once:  # fade in the first time
            self._shown_once = True
            self.setWindowOpacity(0.0)
            self._fade_in.start()

    def hideEvent(self, e) -> None:  # noqa: N802
        super().hideEvent(e)
        self._anim.stop()  # nothing to animate while hidden
        self._backdrop_on = False

    @staticmethod
    def _native() -> bool:
        """A real Windows window (not the offscreen test platform, whose window ids aren't HWNDs)."""
        return QGuiApplication.platformName() == "windows"

    def _set_activatable(self, on: bool) -> None:
        """Only the typed-command box needs keyboard focus; otherwise the pill never takes it."""
        if self._native() and self._glass_tried:
            from hallflame.overlay.glass import set_no_activate

            set_no_activate(int(self.winId()), not on)

    def moveEvent(self, e) -> None:  # noqa: N802
        super().moveEvent(e)
        self._note_box()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._note_box()

    def _note_box(self) -> None:
        """Tell the capture thread where the pill is now (and refresh right away)."""
        if not self._own_glass:
            return
        dpr = self.devicePixelRatioF()
        g = self.geometry()
        self._backdrop_box = (round(g.x() * dpr), round(g.y() * dpr), round(g.width() * dpr),
                              round(g.height() * dpr), dpr)
        if self._backdrop_wake is not None:
            self._backdrop_wake.set()

    def _start_backdrop_thread(self) -> None:
        """Capture + blur what's behind the pill ~8 times a second, off the UI thread: a screen copy waits
        ~12 ms for Windows to finish composing the frame (only ~1 ms of CPU), which would stutter the flame
        if it ran here."""
        import threading

        from hallflame.overlay.glass import BACKDROP_FROST, capture_behind, frost

        self._backdrop_wake = threading.Event()
        self._backdrop_on = True
        self._note_box()

        def loop() -> None:
            last = None  # what was sent last: an unchanged screen needs no repaint of the whole pill
            while True:
                self._backdrop_wake.wait(BACKDROP_MS / 1000)
                self._backdrop_wake.clear()
                box = self._backdrop_box
                if not self._backdrop_on or box is None:
                    continue
                x, y, w, h, dpr = box
                pad = BACKDROP_PAD
                shot = capture_behind(x - pad, y - pad, w + 2 * pad, h + 2 * pad)
                if shot is None:
                    continue
                img = frost(shot, pad, BACKDROP_FROST)
                img.setDevicePixelRatio(dpr)
                if last is not None and last[0] == (x, y, dpr) and last[1] == img:
                    continue
                last = ((x, y, dpr), img)
                self.backdrop_ready.emit((img, x / dpr, y / dpr))  # + where on screen it came from

        threading.Thread(target=loop, daemon=True, name="backdrop").start()

    def _set_backdrop(self, shot) -> None:
        self._backdrop = shot  # (image, screen x, screen y) in logical px
        self.update()

    def _fade(self, widget, show: bool) -> None:
        """Show a control with a short fade (hiding is instant — the pill shrinks smoothly anyway)."""
        if not show:
            widget.setVisible(False)
            return
        if not widget.isHidden():
            return
        from PySide6.QtCore import QPropertyAnimation
        from PySide6.QtWidgets import QGraphicsOpacityEffect

        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)
        widget.setVisible(True)
        anim = QPropertyAnimation(effect, b"opacity", widget)
        anim.setDuration(160)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: widget.setGraphicsEffect(None))
        anim.start()
        widget._fade_anim = anim  # keep a reference while it runs

    def _reanchor(self) -> None:
        if not self._anchored:
            return
        self._apply_size(self.size())  # top-center, like Skydive

    def _toggle_input(self) -> None:
        if not self.input.isHidden():
            self._close_input()
            return
        self.input.setVisible(True)
        self._layout_controls()
        self._set_activatable(True)
        self.activateWindow()
        self.input.setFocus()

    def _close_input(self) -> None:
        self.input.hide()
        self._set_activatable(False)
        self._layout_controls()

    def _submit(self, on_text: Callable[[str], None]) -> None:
        text = self.input.text().strip()
        if text:
            on_text(text)
        self.input.clear()
        self._close_input()

    def _close_idle_input(self) -> None:
        """You clicked away from an empty command box: close it so the pill shrinks back (a half-typed
        command stays put)."""
        if (not self.input.isHidden() and not self.input.text().strip() and not self.isActiveWindow()
                and QApplication.activePopupWidget() is None):
            self._close_input()

    def changeEvent(self, e) -> None:  # noqa: N802
        super().changeEvent(e)
        if e.type() == QEvent.ActivationChange:
            # deferred: the right-click menu's popup flickers activation while "Type a command" opens the box
            QTimer.singleShot(0, self._close_idle_input)

    # ---------------------------------------------------------------- look & feel

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = GLASS_RADIUS if self._glass else min(FALLBACK_RADIUS, rect.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        if self._own_glass and self._backdrop is not None:
            # hallflame's own frosted glass: the blurred screen behind, a warm white veil, a soft sheen
            p.save()
            p.setClipPath(path)
            img, sx, sy = self._backdrop
            # drawn at the screen spot it was captured from, at its own size: while the pill animates, a
            # stretched blur would visibly warp; newly uncovered edges just show the veil until the next frame
            p.fillPath(path, QColor(246, 244, 242, 120))
            g = self.geometry()
            p.drawImage(QPointF(sx - g.x(), sy - g.y()), img)
            p.restore()
            p.fillPath(path, OWN_TINT)
            sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 70))
            sheen.setColorAt(0.6, QColor(255, 255, 255, 12))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillPath(path, sheen)
        elif self._glass:
            # frosted glass: Windows blurs what's behind (tinted warm white); we add grain + a soft sheen
            sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 58))
            sheen.setColorAt(0.55, QColor(255, 255, 255, 22))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 10))
            p.fillPath(path, sheen)
        else:
            p.fillPath(path, GLASS_FALLBACK)
        p.fillPath(path, QBrush(self._noise))
        # edge: a bright inner highlight (frosted rim), or amber while waiting for approval
        if self._approval:
            p.setPen(QPen(AMBER, 1.5))
        else:
            p.setPen(QPen(QColor(255, 255, 255, 140 if (self._glass or self._own_glass) else 90), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        if self._own_glass:
            p.setPen(QPen(QColor(0, 0, 0, 22), 1))  # faint outer line so it holds its shape on white pages
            p.drawRoundedRect(rect, radius, radius)
        elif not self._glass:
            p.setPen(QPen(BORDER, 1))
            p.drawRoundedRect(rect, radius, radius)
        if not self._approval:
            self._paint_outline(p, rect, radius)
        p.end()

    def _paint_outline(self, p: QPainter, rect: QRectF, radius: float) -> None:
        """Smart-speaker style acknowledgement around the pill's edge."""
        now = time.monotonic()
        ring = rect.adjusted(1, 1, -1, -1)
        if self._ack is not None:
            kind, start = self._ack
            u = min(1.0, (now - start) / self.ACK_SECONDS.get(kind, 1.0))
            if kind == "received":  # one bright sweep around the edge
                grad = QConicalGradient(ring.center(), 90 - 360 * u)
                head = QColor(FLAME)
                fade = 1.0 if u < 0.75 else (1 - u) / 0.25
                for stop, a in ((0.0, 0.95), (0.18, 0.45), (0.42, 0.0), (0.97, 0.0), (1.0, 0.95)):
                    col = QColor(head)
                    col.setAlphaF(a * fade)
                    grad.setColorAt(stop, col)
                p.setPen(QPen(QBrush(grad), 2.0))
                p.drawRoundedRect(ring, radius, radius)
                return
            if kind == "error":  # two red pulses
                pulse = abs(math.sin(u * 2 * math.pi))
                col = QColor(RED)
                col.setAlphaF(0.9 * pulse)
                p.setPen(QPen(col, 2.0))
                p.drawRoundedRect(ring, radius, radius)
                return
            if kind == "done" and not self._busy:  # the working glow fades out
                col = QColor(FLAME)
                col.setAlphaF(0.45 * (1 - u))
                p.setPen(QPen(col, 1.6))
                p.drawRoundedRect(ring, radius, radius)
                return
        if self._busy:  # working: soft steady glow, breathing slowly
            col = QColor(FLAME)
            col.setAlphaF(0.32 + 0.14 * math.sin(now * 2.4))
            p.setPen(QPen(col, 1.6))
            p.drawRoundedRect(ring, radius, radius)

    def enterEvent(self, _e) -> None:  # noqa: N802
        self._hover = True
        self._layout_controls()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = False
        QTimer.singleShot(600, self._after_leave)

    def _after_leave(self) -> None:
        if self._hover:
            return
        # if Windows refused to activate the pill (foreground lock), no ActivationChange ever comes
        self._close_idle_input()
        self._layout_controls()

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        menu.setStyleSheet(f"QMenu {{ background: #ffffff; color: {TEXT}; border: 1px solid #e4e4e7;"
                           " border-radius: 8px; padding: 4px; font: 12px 'Segoe UI'; }"
                           " QMenu::item { padding: 6px 18px; border-radius: 6px; }"
                           " QMenu::item:selected { background: #f4f4f5; }")
        menu.addAction("Type a command", self._toggle_input)
        if self._on_change_key is not None:
            menu.addAction("API keys and model…", lambda: self._on_change_key(False))
        menu.addAction("Move back to the top", lambda: (setattr(self, "_anchored", True), self._reanchor()))
        menu.addSeparator()
        menu.addAction("Quit hallflame", self._on_quit)
        # A window that never takes focus can't notice a click elsewhere or Esc: be active while the menu is up
        before = self._foreground()
        self._set_activatable(True)
        self.activateWindow()
        chosen = None
        try:
            chosen = self._show_menu(menu, e.globalPos())
        finally:
            if self.input.isHidden():  # ("Type a command" just opened the box, which needs the focus)
                self._set_activatable(False)
                if chosen is None and before and self._foreground() == int(self.winId()):
                    self._give_focus(before)  # dismissed: back to where you were typing

    @staticmethod
    def _show_menu(menu, pos):
        return menu.exec(pos)

    def _foreground(self) -> int:
        if not self._native():
            return 0
        import ctypes

        return ctypes.windll.user32.GetForegroundWindow() or 0

    @staticmethod
    def _give_focus(hwnd: int) -> None:
        import ctypes

        ctypes.windll.user32.SetForegroundWindow(hwnd)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key_Escape and not self.input.isHidden():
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


def enable_acrylic_off(hwnd: int) -> None:
    """Turn the blur back off (used when rounded corners aren't available, e.g. Windows 10)."""
    import ctypes

    from hallflame.overlay.glass import WCA_ACCENT_POLICY, _AccentPolicy, _WinCompAttrData

    try:
        accent = _AccentPolicy(0, 0, 0, 0)
        data = _WinCompAttrData(WCA_ACCENT_POLICY, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p),
                                ctypes.sizeof(accent))
        ctypes.WinDLL("user32").SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
    except (OSError, AttributeError):
        pass
