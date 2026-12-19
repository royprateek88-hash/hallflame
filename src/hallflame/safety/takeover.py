"""User always wins: real mouse movement or a double-Esc cancels the running task.

Only *real* input counts: events Windows marks as injected (hallflame's own clicks,
wheel, typing) are ignored, plus a short grace period around each agent action.
"""

from __future__ import annotations

import time
from typing import Callable


class TakeoverWatcher:
    DOUBLE_ESC_WINDOW = 0.4
    MOVE_THRESHOLD_PX = 25  # ignore tiny jitters / touchpad noise

    def __init__(self, on_takeover: Callable[[str], None], is_task_running: Callable[[], bool],
                 is_agent_busy: Callable[[], bool], on_esc: Callable[[], None] | None = None):
        self._on_takeover = on_takeover
        self._on_esc = on_esc or (lambda: None)  # single Esc: hush hallflame's voice
        self._running = is_task_running
        self._busy = is_agent_busy
        self._last_esc = 0.0
        self._origin: tuple[int, int] | None = None
        self._listeners: list = []

    def handle_move(self, x: int, y: int, injected: bool) -> None:
        if injected or self._busy() or not self._running():
            self._origin = None
            return
        if self._origin is None:
            self._origin = (x, y)
            return
        if abs(x - self._origin[0]) + abs(y - self._origin[1]) >= self.MOVE_THRESHOLD_PX:
            self._origin = None
            self._on_takeover("you moved the mouse")

    def handle_esc(self, injected: bool = False) -> None:
        if injected:
            return
        self._on_esc()
        now = time.monotonic()
        if now - self._last_esc < self.DOUBLE_ESC_WINDOW:
            self._on_takeover("you pressed Esc twice")
        self._last_esc = now

    def start(self) -> None:
        from pynput import keyboard, mouse

        def on_key(key, injected=False):
            if key == keyboard.Key.esc:
                self.handle_esc(injected)

        def on_move(x, y, injected=False):
            self.handle_move(x, y, injected)

        self._listeners = [mouse.Listener(on_move=on_move), keyboard.Listener(on_press=on_key)]
        for listener in self._listeners:
            listener.daemon = True
            listener.start()

    def stop(self) -> None:
        for listener in self._listeners:
            listener.stop()
