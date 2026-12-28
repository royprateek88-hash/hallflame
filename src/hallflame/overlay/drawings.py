"""Transparent, click-through layer over the whole desktop.

- Screen-edge glow while a task runs (so you always know when hallflame is driving).
- The pointer: from the moment hallflame starts on something until it's done, your real mouse pointer turns into
  the shard (cursor.py, executor/syscursor.py) with one word next to it: Opening, Typing, Clicking… then Done /
  Didn't work / Stopped. Also for keyboard and system actions that don't move the mouse.
- A comet tail while hallflame flies the pointer somewhere, and a ripple where it clicks.
- Guide mode: highlight boxes, an arrow at the spot, and labels.

At rest nothing is drawn: the flame pill is the whole UI. The moment you move the mouse yourself, you get your
own pointer back; the shard returns when hallflame drives again.

Shapes use physical screen pixels (what UI Automation reports); they're converted to Qt's
logical pixels here. Each shape can expire on its own (ttl seconds). The layer covers the monitor
hallflame is acting on and moves with the pointer (or the newest shapes) to another monitor.
The layer is left out of screenshots, so the planner never sees hallflame's own drawings.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from hallflame.overlay.cursor import paint_arrow, paint_chip, paint_trail, shard_pixels
from hallflame.overlay.shapes import Shape  # noqa: F401  (re-exported)

FLAME = QColor(255, 122, 26)       # hallflame orange
FLAME_FILL = QColor(255, 122, 26, 40)
LABEL_BG = QColor(255, 255, 255, 245)  # light mode labels
RIPPLE_SECONDS = 0.45
GLOW_WIDTH = 7
LINGER = {"done": 1.0, "error": 2.2, "stopped": 1.8}  # s the outcome stays at the pointer
TRAIL_SECONDS = 0.30   # how much flight history the comet tail shows
WORD_SECONDS = 1.2     # an action's word ("Clicking") gives way to "Working" after this
USER_MOVED_PX = 6      # the pointer this far from where hallflame left it: you moved it
FAST_MS, WATCH_MS, SLOW_MS = 16, 40, 120  # timer: moving / watching for your hand / nothing but a still glow
RETRY_MS = 500                            # until your own pointer is back, should Windows refuse once
GLOW_FADE = 0.35
# first word of the agent's status line -> what the chip says (never more: no running commentary)
ACTION_WORDS = {"clicking": "Clicking", "typing": "Typing", "scrolling": "Scrolling", "opening": "Opening",
                "switching": "Switching", "closing": "Closing", "pressing": "Pressing keys",
                "minimize": "Minimizing", "maximize": "Maximizing", "restore": "Restoring", "waiting": "Waiting"}


def system_pointer():
    """The mouse pointer as the shard, at the size chosen in Windows' settings."""
    from hallflame.executor import syscursor

    base = syscursor.base_size()
    return syscursor.SystemPointer(lambda state: shard_pixels(state, base))


class DrawLayer(QWidget):
    shapes_changed = Signal(list)   # list[Shape], thread-safe via Qt queued connection
    glow_changed = Signal(bool)     # hallflame is (not) in control
    cursor_moved = Signal(float, float)  # physical px, while hallflame glides the cursor
    companion_changed = Signal(str, str)  # working | approval | done | error | stopped | idle | off | paused
                                          # | trouble (an error while it goes on working), label
    status_changed = Signal(str)    # agent status text: the chip's word; errors/stops colour the shard

    def __init__(self, pointer=None):
        """`pointer`: the syscursor.SystemPointer to turn into the shard (None = leave the mouse pointer alone)."""
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._shapes: list[Shape] = []
        self._glow = False
        self._glow_t0 = 0.0
        self._comp_pos: tuple[float, float] = (0.0, 0.0)  # the real pointer, physical px
        self._comp_state = "idle"
        self._comp_label = ""
        self._go_on = False           # this error is only trouble on the way: back to "working" after it
        self._label_until = 0.0
        self._comp_since = 0.0        # when the current state began
        self._comp_until = 0.0        # when a done / error / stopped goes away
        self._comp_history: list[tuple[float, float, float]] = []  # x, y, time (the comet tail)
        self._moved_at = 0.0
        self._system = pointer
        self._anchor = (0.0, 0.0)     # where the pointer was when hallflame last had it
        self._yours = False           # you moved the mouse since: your own pointer shows
        self._stuck = False           # Windows didn't take the last pointer change: try again soon
        self._drawn = None            # what the last repaint showed (nothing new = no repaint)
        self._comp_rect = QRectF()    # area the chip and tail last painted (repaint only that)
        self._excluded = False        # kept out of screen capture yet?
        self._screen = None
        self._origin = (0.0, 0.0)     # the monitor's top-left, physical px
        self._dpr = 1.0
        self._use_screen(QGuiApplication.primaryScreen())
        QGuiApplication.instance().screenRemoved.connect(
            lambda s: s is self._screen and self._use_screen(QGuiApplication.primaryScreen()))
        self.shapes_changed.connect(self._set)
        self.glow_changed.connect(self._set_glow)
        self.cursor_moved.connect(self._move_companion)
        self.companion_changed.connect(self._set_companion)
        self.status_changed.connect(self._on_status)
        self._timer = QTimer(self, interval=FAST_MS, timeout=self._tick)

    # ---------------------------------------------------------------- monitors

    def _use_screen(self, screen) -> None:
        """Cover this monitor. Qt places each screen at its physical top-left and scales only its size, so
        physical px map to the layer as (p - origin) / dpr."""
        if screen is None or screen is self._screen:
            return
        self._screen = screen
        g = screen.geometry()
        self._origin = (float(g.x()), float(g.y()))
        self._dpr = screen.devicePixelRatio() or 1.0
        self.setGeometry(g)
        self._comp_rect = QRectF()
        self.update()

    @staticmethod
    def _screen_at(x: float, y: float):
        for screen in QGuiApplication.screens():
            g, dpr = screen.geometry(), screen.devicePixelRatio() or 1.0
            if g.x() <= x < g.x() + g.width() * dpr and g.y() <= y < g.y() + g.height() * dpr:
                return screen
        return None

    def _follow(self, x: float, y: float) -> None:
        """hallflame is acting at (x, y): make sure the layer is on that monitor."""
        self._use_screen(self._screen_at(x, y))

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if not self._excluded and QGuiApplication.platformName() == "windows":
            from hallflame.overlay.glass import exclude_from_capture

            # like the pill: out of screenshots, or the planner would see (and misread) its own marks and glow
            self._excluded = True
            exclude_from_capture(int(self.winId()))

    # ---------------------------------------------------------------- state

    def _set(self, shapes: list) -> None:
        self._shapes = list(shapes)
        for s in self._shapes:  # the newest guide/click shapes say which monitor hallflame works on
            if s.kind != "ripple" or self._comp_state == "idle":
                self._follow(s.x, s.y)
                break
        self._refresh()

    def _set_glow(self, on: bool) -> None:
        if on and not self._glow:
            self._glow_t0 = time.monotonic()
        self._glow = on
        self._refresh()

    @staticmethod
    def _pointer() -> tuple[float, float] | None:
        """Where the real pointer is (None if Windows won't say, e.g. on the lock screen)."""
        try:
            from hallflame.executor import win32

            return win32.cursor_pos()
        except Exception:  # noqa: BLE001 - no Windows pointer (offscreen tests)
            return None

    @staticmethod
    def _flying() -> bool:
        from hallflame.executor import win32

        return win32.gliding

    @staticmethod
    def _left_at() -> tuple[int, int] | None:
        """Where hallflame last put the pointer."""
        from hallflame.executor import win32

        return win32.last_set

    def _sync_pointer(self, now: float) -> None:
        """The mouse pointer is the shard while hallflame works (and for the outcome), unless you moved it."""
        if self._system is not None:
            self._stuck = self._system.show(
                self._comp_state if self._companion_visible(now) and not self._yours else None) is False

    def restore_pointer(self) -> None:
        """hallflame is quitting: the user's own pointer, for good."""
        if self._system is not None:
            self._system.show(None)
            self._system, self._stuck = None, False

    def _track(self, now: float) -> None:
        """The chip stays by the real pointer, whoever moves it. If that's you, you get your own pointer back."""
        flying = self._flying()
        pos = self._pointer()
        if pos is None:
            return
        if flying or self._flying() or pos == self._left_at():
            self._anchor, self._yours = pos, False
        elif math.hypot(pos[0] - self._anchor[0], pos[1] - self._anchor[1]) > USER_MOVED_PX:
            self._yours = True
        if pos == self._comp_pos:
            return
        self._comp_pos, self._moved_at = pos, now
        before = self._screen
        if not any(s.kind != "ripple" for s in self._shapes):  # (guide marks keep the layer on their monitor)
            self._follow(*pos)
        if self._screen is not before:
            self._comp_history = []  # a tail across monitors would be drawn in the wrong place

    def _move_companion(self, x: float, y: float) -> None:
        """hallflame is flying the pointer: leave a comet tail."""
        now = time.monotonic()
        self._comp_history = [h for h in self._comp_history if now - h[2] <= TRAIL_SECONDS] + [(x, y, now)]
        if self._timer.isActive() and self._timer.interval() != FAST_MS:
            self._timer.setInterval(FAST_MS)

    def _set_companion(self, state: str, label: str = "") -> None:
        """"idle" = finished (shows Done if it was working), "off" = gone without a word."""
        now = time.monotonic()
        lingering = self._comp_state in LINGER and now < self._comp_until and not self._go_on
        was_working = self._comp_state == "working" or self._go_on
        self._go_on = state == "trouble"
        if self._go_on:
            state = "error"
        if state == "idle":
            if lingering:
                return  # let the outcome stay; _tick retires it
            state = "done" if was_working else "off"
        elif state == "done" and lingering:
            return  # it just failed or was stopped: no Done on top
        elif state == "stopped" and self._comp_state == "idle":
            return  # said when you pressed Stop; the task's end may come seconds later (a slow model call)
        if state in ("paused", "off"):  # paused: you have the mouse (the pill says so)
            state = "idle"
        if state in LINGER:
            self._comp_until = now + LINGER[state]
        if state == self._comp_state and not label:
            return
        if state != self._comp_state:
            self._comp_since = now
            if self._comp_state == "idle":
                self._comp_history = []
            if not (was_working or self._comp_state == "approval"):
                self._take_pointer()  # it starts now. Later changes (Done, an error) leave a pointer you took alone
        self._comp_state, self._comp_label = state, label
        self._label_until = now + WORD_SECONDS if state == "working" and label else math.inf
        self._track(now)
        self._refresh()

    def _take_pointer(self) -> None:
        """hallflame drives from here: the shard, until you move the mouse."""
        self._yours = False
        self._anchor = self._pointer() or self._anchor

    def _on_status(self, text: str) -> None:
        # matched at the start only: 'Clicking "Failed downloads"' is progress, not a failure
        low = text.lower().lstrip()
        if low.startswith("stopped"):
            self._set_companion("stopped")  # you stopped it: neutral, not an error
        elif low.startswith(("couldn't", "could not", "failed", "error")):
            self._set_companion("error")
        elif self._comp_state in ("working", "approval") or self._go_on:
            if low.startswith("your turn"):
                self._set_companion("approval", "Your turn")
            elif not low.startswith("waiting for approval") and (word := ACTION_WORDS.get(low.split(" ")[0])):
                self._take_pointer()  # a new action, also one that doesn't move the mouse
                self._set_companion("working", word)

    def _companion_visible(self, now: float) -> bool:
        return self._comp_state != "idle" and (self._comp_state not in LINGER or now < self._comp_until)

    def _interval(self, now: float) -> int:
        """How often to look and repaint: 60 fps only while something really moves."""
        if (self._comp_history or any(s.kind == "ripple" for s in self._shapes)
                or (self._glow and now - self._glow_t0 < GLOW_FADE)):
            return FAST_MS
        if self._companion_visible(now):
            return FAST_MS if now - max(self._moved_at, self._comp_since) < 0.6 else WATCH_MS
        return SLOW_MS

    def _refresh(self) -> None:
        """Show / hide the layer for the current state and repaint it."""
        now = time.monotonic()
        self._sync_pointer(now)
        active = bool(self._shapes) or self._glow or self._companion_visible(now)
        if active != self.isVisible():
            self.setVisible(active)
        if active:
            self._timer.start(self._interval(now))
            self.update()  # state changes are rare: one full repaint is fine
        else:
            self._timer.start(RETRY_MS) if self._stuck else self._timer.stop()
            self._comp_rect = QRectF()

    def _companion_area(self) -> QRectF:
        """Everything drawn around the pointer: the chip (either side) and the comet tail."""
        tip = self._pt(*self._comp_pos)
        area = QRectF(tip.x() - 160, tip.y() - 45, 330, 100)
        for x, y, _t in self._comp_history:
            q = self._pt(x, y)
            area = area.united(QRectF(q.x() - 8, q.y() - 8, 16, 16))
        return area

    def _tick(self) -> None:
        now = time.monotonic()
        if self._stuck and not self.isVisible():
            self._refresh()  # nothing to draw any more, but your own pointer isn't back yet
            return
        alive = [s for s in self._shapes if not s.expires or s.expires > now]
        self._comp_history = [h for h in self._comp_history if now - h[2] <= TRAIL_SECONDS]
        if now >= self._label_until:
            self._comp_label, self._label_until = "", math.inf
        ended = self._comp_state in LINGER and now >= self._comp_until
        if ended:
            self._comp_state, self._comp_label = "working" if self._go_on else "idle", ""
            self._comp_since, self._go_on = now, False
        if ended or len(alive) != len(self._shapes):
            self._shapes = alive
            self._refresh()
            return
        # repaint only what changed: the chip's old + new area, ripples, the glow while it fades in
        dirty = self._comp_rect
        if self._companion_visible(now):
            self._track(now)
            self._sync_pointer(now)
            fading = self._comp_state in LINGER and self._comp_until - now < 0.3
            drawn = (self._comp_pos, self._comp_state, self._comp_label, len(self._comp_history))
            if drawn == self._drawn and not fading and not self._comp_history:
                dirty = QRectF()  # it just sits there: nothing to repaint
            else:
                self._comp_rect = self._companion_area()
                dirty = dirty.united(self._comp_rect)
            self._drawn = drawn
        else:
            self._comp_rect = QRectF()
            if self._stuck:
                self._sync_pointer(now)
        for s in self._shapes:
            if s.kind == "ripple":
                c = self._pt(s.x, s.y)
                dirty = dirty.united(QRectF(c.x() - 40, c.y() - 40, 80, 80))
        if self._timer.interval() != (want := self._interval(now)):
            self._timer.setInterval(want)
        if self._glow and now - self._glow_t0 < GLOW_FADE + 0.05:
            self.update()
        elif not dirty.isEmpty():
            self.update(dirty.toAlignedRect())

    def _pt(self, x: float, y: float) -> QPointF:
        """Physical screen px -> this layer's logical px."""
        return QPointF((x - self._origin[0]) / self._dpr, (y - self._origin[1]) / self._dpr)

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
            elif s.kind == "pointer":  # guide mode: "click here"
                tip = self._pt(s.x, s.y)
                paint_arrow(p, tip)
                if s.text:
                    self._label(p, QPointF(tip.x() + 30, tip.y() + 34), s.text)
            elif s.kind == "label":
                self._label(p, self._pt(s.x, s.y), s.text)
        if self._companion_visible(now):
            self._paint_companion(p, now)
        p.end()

    def _paint_companion(self, p: QPainter, now: float) -> None:
        tip = self._pt(*self._comp_pos)
        alpha = 1.0
        if self._comp_state in LINGER:  # fade out at the end
            alpha = min(1.0, max(0.0, (self._comp_until - now) / 0.25))
        paint_trail(p, [(self._pt(x, y), 1 - (now - t) / TRAIL_SECONDS)
                        for x, y, t in reversed(self._comp_history)], alpha=alpha)
        paint_chip(p, tip, self._comp_state, self._comp_label, alpha=alpha, bounds=QRectF(self.rect()))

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
