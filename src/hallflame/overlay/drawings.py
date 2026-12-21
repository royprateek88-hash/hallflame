"""Transparent, click-through layer over the whole desktop.

- Screen-edge glow while hallflame is in control (so you always know when it's driving).
- The shard companion: a faceted crystal arrowhead (see cursor.py), its point riding
  the real cursor as it flies to each target, sparks trailing, then waiting there with a state pill —
  Working, Waiting for you (amber, paused), Done (check + burst), Error.
- Click ripple where hallflame clicks.
- Guide mode: highlight boxes, the companion pointing at the spot, and labels.

The companion only shows while hallflame is driving (or briefly after, for Done/Error) — at
rest the flame pill is the whole UI, so nothing extra sits in screenshots or in your way.

Shapes use physical screen pixels (what UI Automation reports); they're converted to Qt's
logical pixels here. Each shape can expire on its own (ttl seconds).
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from hallflame.overlay.cursor import paint_companion, paint_label_pill, paint_trail
from hallflame.overlay.flight import MAX_TILT
from hallflame.overlay.shapes import Shape  # noqa: F401  (re-exported)

FLAME = QColor(255, 122, 26)       # hallflame orange
FLAME_FILL = QColor(255, 122, 26, 40)
LABEL_BG = QColor(255, 255, 255, 245)  # light mode labels
RIPPLE_SECONDS = 0.45
GLOW_WIDTH = 7
DONE_SECONDS = 1.6     # how long the check + burst lingers after a task lands
ERROR_SECONDS = 2.4
TRAIL_SECONDS = 0.30   # how much flight history the dotted trail shows
LINGER_SECONDS = 1.0   # the shard stays this long after hallflame last moved the cursor
NEAR_PX = 8            # ...and only while the real cursor is still at its tip (else you took the mouse)
FAST_MS, SLOW_MS = 16, 120  # timer: ~60 fps while something moves, a cheap check otherwise
GLOW_FADE = 0.35


class DrawLayer(QWidget):
    shapes_changed = Signal(list)   # list[Shape], thread-safe via Qt queued connection
    glow_changed = Signal(bool)     # hallflame is (not) in control
    cursor_moved = Signal(float, float)  # physical px, while hallflame glides the cursor
    companion_changed = Signal(str, str)  # state, label ("" = the state's own word)
    status_changed = Signal(str)    # agent status text; errors/stops colour the companion

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._shapes: list[Shape] = []
        self._glow = False
        self._glow_t0 = 0.0
        # companion cursor
        self._comp_pos: tuple[float, float] | None = None  # tip, physical px
        self._comp_state = "idle"
        self._comp_label = ""
        self._comp_since = 0.0        # when the current state began
        self._comp_until = 0.0        # done/error linger deadline
        self._comp_history: list[tuple[float, float, float]] = []  # x, y, time (the trail)
        self._comp_tilt = 0.0
        self._comp_scale = 1.0
        self._error_until = 0.0       # a recent error/stop suppresses the Done check
        self._last_drive = 0.0        # when hallflame last moved the cursor
        self._comp_rect = QRectF()    # area the companion last painted (repaint only that)
        self._was_visible = False
        screen = QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self._dpr = screen.devicePixelRatio() or 1.0
        self.shapes_changed.connect(self._set)
        self.glow_changed.connect(self._set_glow)
        self.cursor_moved.connect(self._move_companion)
        self.companion_changed.connect(self._set_companion)
        self.status_changed.connect(self._on_status)
        self._timer = QTimer(self, interval=FAST_MS, timeout=self._tick)

    # ---------------------------------------------------------------- state

    def _set(self, shapes: list) -> None:
        self._shapes = list(shapes)
        self._refresh()

    def _set_glow(self, on: bool) -> None:
        if on and not self._glow:
            self._glow_t0 = time.monotonic()
        self._glow = on
        self._refresh()

    def _move_companion(self, x: float, y: float) -> None:
        now = time.monotonic()
        if self._comp_pos is not None:
            dx, dy = x - self._comp_pos[0], y - self._comp_pos[1]
            if math.hypot(dx, dy) > 1:  # lean into the travel
                angle = math.degrees(math.atan2(dy, dx)) + 135
                while angle > 180:
                    angle -= 360
                while angle < -180:
                    angle += 360
                target = max(-MAX_TILT, min(MAX_TILT, angle))
                self._comp_tilt += (target - self._comp_tilt) * 0.35
                self._comp_scale = min(1.12, self._comp_scale + 0.02)
        self._comp_pos = (x, y)
        self._last_drive = now
        self._comp_history.append((x, y, now))
        self._comp_history = [h for h in self._comp_history if now - h[2] <= TRAIL_SECONDS]
        if self._comp_state in ("idle", "done", "error"):
            self._comp_state, self._comp_label, self._comp_since = "working", "", now
        if not self._was_visible:
            self._refresh()  # first sample shows the layer; after that the timer repaints just the cursor area
        elif self._timer.interval() != FAST_MS:
            self._timer.setInterval(FAST_MS)

    def _set_companion(self, state: str, label: str = "") -> None:
        now = time.monotonic()
        if state == "paused":  # you have the mouse: no shard left behind (the flame pill says Paused)
            self._comp_state, self._comp_label, self._comp_history = "idle", "", []
            self._refresh()
            return
        if state == "idle":
            # A task just landed: show the check, unless it ended in an error/stop.
            if self._comp_state == "working" and self._comp_pos is not None \
                    and now > self._error_until:
                state, self._comp_until = "done", now + DONE_SECONDS
            else:
                self._comp_state, self._comp_label = "idle", ""
                self._refresh()
                return
        elif state == "done":
            self._comp_until = now + DONE_SECONDS
        elif state == "error":
            self._comp_until = now + ERROR_SECONDS
            self._error_until = self._comp_until
        if state != self._comp_state:
            self._comp_since = now
        self._comp_state, self._comp_label = state, label
        self._refresh()

    def _on_status(self, text: str) -> None:
        low = text.lower()
        if any(w in low[:32] for w in ("error", "failed", "couldn't", "stopped")):
            if self._comp_pos is not None:
                self._set_companion("error", text if len(text) <= 42 else "Something went wrong")
            else:
                self._error_until = time.monotonic() + ERROR_SECONDS

    def _companion_visible(self, now: float) -> bool:
        """The shard shows only right where hallflame is driving: during a flight, up to LINGER_SECONDS after
        (longer while it waits for your approval), and never once the real cursor has moved away from its
        tip, so there's never a second cursor left on screen."""
        if self._comp_pos is None or self._comp_state == "idle":
            return False
        if self._comp_state in ("done", "error"):
            if now >= self._comp_until:
                return False
        elif self._comp_state not in ("approval", "waiting") and now - self._last_drive > LINGER_SECONDS:
            return False
        return self._cursor_at_tip()

    def _cursor_at_tip(self) -> bool:
        try:
            from hallflame.executor import win32

            cx, cy = win32.cursor_pos()
        except Exception:  # noqa: BLE001 - no Windows cursor (offscreen)
            return True
        return math.hypot(cx - self._comp_pos[0], cy - self._comp_pos[1]) <= NEAR_PX

    def _animating(self, now: float) -> bool:
        """Something on the layer is moving (needs ~60 fps); otherwise a slow, paint-free tick is enough."""
        return (bool(self._comp_history) or now - self._last_drive < LINGER_SECONDS
                or self._comp_state in ("done", "error")
                or any(s.kind == "ripple" for s in self._shapes)
                or (self._glow and now - self._glow_t0 < GLOW_FADE))

    def _refresh(self) -> None:
        now = time.monotonic()
        visible = self._companion_visible(now)
        self._was_visible = visible
        active = bool(self._shapes) or self._glow or visible
        self.setVisible(active)
        if active:
            self._timer.setInterval(FAST_MS if self._animating(now) else SLOW_MS)
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()  # state changes are rare: one full repaint is fine

    def _companion_area(self) -> QRectF:
        """Everything the companion may paint: shard, state pill (either side) and the spark trail."""
        tip = self._pt(*self._comp_pos)
        area = QRectF(tip.x() - 240, tip.y() - 70, 490, 160)
        for x, y, _t in self._comp_history:
            q = self._pt(x, y)
            area = area.united(QRectF(q.x() - 12, q.y() - 12, 24, 24))
        return area

    def _tick(self) -> None:
        now = time.monotonic()
        alive = [s for s in self._shapes if not s.expires or s.expires > now]
        self._comp_history = [h for h in self._comp_history if now - h[2] <= TRAIL_SECONDS]
        # settle upright and back to rest size once the flight is over
        self._comp_tilt *= 0.82
        self._comp_scale += (1.0 - self._comp_scale) * 0.18
        if self._comp_state in ("done", "error") and now >= self._comp_until:
            self._comp_state, self._comp_label = "idle", ""
        visible = self._companion_visible(now)
        if len(alive) != len(self._shapes) or visible != self._was_visible:
            self._shapes = alive
            self._refresh()
            if not visible:
                self._comp_rect = QRectF()
            return
        animating = self._animating(now)
        want = FAST_MS if animating else SLOW_MS
        if self._timer.interval() != want:
            self._timer.setInterval(want)
        if not animating:
            return  # nothing moves: no repaint at all
        # repaint only what changed: the companion's old + new area, ripples, the glow while it fades in
        dirty = self._comp_rect
        if visible:
            self._comp_rect = self._companion_area()
            dirty = dirty.united(self._comp_rect)
        for s in self._shapes:
            if s.kind == "ripple":
                c = self._pt(s.x, s.y)
                dirty = dirty.united(QRectF(c.x() - 40, c.y() - 40, 80, 80))
        if self._glow and now - self._glow_t0 < GLOW_FADE + 0.05:
            self.update()
        elif not dirty.isEmpty():
            self.update(dirty.toAlignedRect())

    def _pt(self, x: float, y: float) -> QPointF:
        g = self.geometry()
        return QPointF(x / self._dpr - g.x(), y / self._dpr - g.y())

    # ---------------------------------------------------------------- painting

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        now = time.monotonic()
        if self._glow:
            self._paint_glow(p, now)
        for s in self._shapes:
            if s.kind == "box":
                tl = self._pt(s.x, s.y)
                rect = QRectF(tl.x() - 6, tl.y() - 6, s.w / self._dpr + 12, s.h / self._dpr + 12)
                p.setPen(QPen(FLAME, 3))
                p.setBrush(FLAME_FILL)
                p.drawRoundedRect(rect, 10, 10)
                if s.text:
                    self._label(p, QPointF(rect.left(), rect.bottom() + 8), s.text)
            elif s.kind == "ripple":
                age = 1 - max(0.0, s.expires - now) / RIPPLE_SECONDS if s.expires else 1
                c = self._pt(s.x, s.y)
                r = 6 + 26 * age
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(255, 122, 26, int(230 * (1 - age))), 3))
                p.drawEllipse(c, r, r)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 160, 60, int(160 * (1 - age))))
                p.drawEllipse(c, 5, 5)
            elif s.kind == "pointer":  # guide mode: the companion itself points at the spot
                tip = self._pt(s.x, s.y)
                breath = math.sin(now * 2 * math.pi / 3.6)
                paint_companion(p, tip, state="working", t=now,
                                scale=1 + 0.035 * breath)
                if s.text:
                    self._label(p, QPointF(tip.x() + 30, tip.y() + 34), s.text)
            elif s.kind == "label":
                self._label(p, self._pt(s.x, s.y), s.text)
        if self._companion_visible(now):
            self._paint_companion(p, now)
        p.end()

    def _paint_companion(self, p: QPainter, now: float) -> None:
        tip = self._pt(*self._comp_pos)
        # fade out over the last moments of a done/error linger
        alpha = 1.0
        if self._comp_state in ("done", "error"):
            alpha = min(1.0, max(0.0, (self._comp_until - now) / 0.35))
        dots = []
        history = self._comp_history[:-1]  # newest point is the shard itself
        for i, (x, y, t) in enumerate(reversed(history)):
            k = i / max(1, len(history) - 1) if len(history) > 1 else 0
            fade = max(0.0, 1 - (now - t) / TRAIL_SECONDS)
            dots.append((self._pt(x, y), 7 - 6 * k, 0.45 * (1 - k) * fade))
        paint_trail(p, dots, alpha=alpha)
        breath = math.sin(now * 2 * math.pi / 3.6)  # slow idle breathe
        shake = 0.0
        if self._comp_state == "error" and now - self._comp_since < 0.45:
            shake = 3.0 * math.sin((now - self._comp_since) * 55) * (1 - (now - self._comp_since) / 0.45)
        burst = now - self._comp_since if self._comp_state == "done" else None
        paint_companion(p, QPointF(tip.x() + shake, tip.y()), state=self._comp_state, t=now,
                        alpha=alpha, tilt=self._comp_tilt,
                        scale=self._comp_scale * (1 + 0.035 * breath), burst=burst)
        paint_label_pill(p, tip, self._comp_state, text=self._comp_label or None, t=now,
                         alpha=alpha, bounds=QRectF(self.rect()))

    def _paint_glow(self, p: QPainter, now: float) -> None:
        """A soft, slowly shifting orange→amber→pink border around the screen."""
        fade_in = min(1.0, (now - self._glow_t0) / GLOW_FADE)
        w, h = self.width(), self.height()
        shift = 0.0  # static once faded in: re-painting a full-screen glow every frame cost a lot of CPU
        for i in range(GLOW_WIDTH, 0, -1):
            alpha = int(fade_in * 150 * (i / GLOW_WIDTH) ** 2)
            grad = QLinearGradient(0, 0, w, h)
            for stop, col in ((0.0, (255, 112, 24)), (0.5, (255, 190, 60)), (1.0, (255, 80, 120))):
                grad.setColorAt((stop + shift) % 1.0, QColor(*col, alpha))
            p.setPen(QPen(grad, 1))
            p.setBrush(Qt.NoBrush)
            inset = GLOW_WIDTH - i
            p.drawRoundedRect(QRectF(inset, inset, w - 2 * inset, h - 2 * inset), 10, 10)

    @staticmethod
    def _label(p: QPainter, at: QPointF, text: str) -> None:
        font = QFont("Segoe UI", 11)
        font.setBold(True)
        p.setFont(font)
        fm = p.fontMetrics()
        w = min(fm.horizontalAdvance(text), 420) + 20
        lines = max(1, math.ceil(fm.horizontalAdvance(text) / 400))
        rect = QRectF(at.x(), at.y(), w, fm.height() * lines + 12)
        p.setPen(Qt.NoPen)
        p.setBrush(LABEL_BG)
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(QColor(24, 24, 27))
        p.drawText(rect.adjusted(10, 6, -10, -6), Qt.TextWordWrap, text)
