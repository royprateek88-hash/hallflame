"""User always wins: detect user mouse/keyboard input and double-Esc.

Agent-generated input is flagged by setting `agent_acting` around each action,
so only *user* movement triggers a pause.
"""

from __future__ import annotations

import threading
import time
from typing import Callable


class TakeoverWatcher:
    DOUBLE_ESC_WINDOW = 0.4

    def __init__(self, on_pause: Callable[[str], None], on_stop: Callable[[], None]):
        self._on_pause = on_pause
        self._on_stop = on_stop
        self._last_esc = 0.0
        self.agent_acting = threading.Event()
        self._listeners: list = []

    def start(self) -> None:
        from pynput import keyboard, mouse

        def on_move(_x, _y):
            if not self.agent_acting.is_set():
                self._on_pause("you moved the mouse")

        def on_key(key):
            if key == keyboard.Key.esc:
                now = time.monotonic()
                if now - self._last_esc < self.DOUBLE_ESC_WINDOW:
                    self._on_stop()
                self._last_esc = now

        self._listeners = [mouse.Listener(on_move=on_move), keyboard.Listener(on_press=on_key)]
        for listener in self._listeners:
            listener.daemon = True
            listener.start()

    def stop(self) -> None:
        for listener in self._listeners:
            listener.stop()
