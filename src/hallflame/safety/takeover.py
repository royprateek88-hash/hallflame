"""You always win (Skydive-style).

- Real mouse movement while hallflame works → it PAUSES, and picks up again ~1.5 s after you stop
  moving. Its own (injected) input never counts.
- Esc once → hush its voice. Esc twice within 1 s → cancel the running task.
- Ctrl+Alt+Space anywhere → toggle the microphone.
"""

from __future__ import annotations

import threading
import time
from typing import Callable


class TakeoverWatcher:
    DOUBLE_ESC_WINDOW = 1.0   # Skydive: Esc twice within 1 second stops it
    MOVE_THRESHOLD_PX = 25    # ignore tiny jitters / touchpad noise
    RESUME_AFTER = 1.5        # seconds of mouse stillness before hallflame continues

    def __init__(self, on_takeover: Callable[[str], None], is_task_running: Callable[[], bool],
                 is_agent_busy: Callable[[], bool], on_esc: Callable[[], None] | None = None,
                 on_pause: Callable[[], None] | None = None, on_resume: Callable[[], None] | None = None,
                 on_hotkey: Callable[[], None] | None = None):
        self._on_takeover = on_takeover          # cancel (double Esc)
        self._on_esc = on_esc or (lambda: None)  # single Esc: hush hallflame's voice
        self._on_pause = on_pause                # user grabbed the mouse
        self._on_resume = on_resume or (lambda: None)
        self._on_hotkey = on_hotkey or (lambda: None)
        self._running = is_task_running
        self._busy = is_agent_busy
        self._last_esc = 0.0
        self._origin: tuple[int, int] | None = None
        self._paused = False
        self._last_user_move = 0.0
        self._keys_down: set = set()
        self._listeners: list = []
        self._stop = threading.Event()

    # ------------------------------------------------------------------ mouse

    def handle_move(self, x: int, y: int, injected: bool) -> None:
        if injected or self._busy() or not self._running():
            self._origin = None
            return
        self._last_user_move = time.monotonic()
        if self._paused:
            return
        if self._origin is None:
            self._origin = (x, y)
            return
        if abs(x - self._origin[0]) + abs(y - self._origin[1]) >= self.MOVE_THRESHOLD_PX:
            self._origin = None
            if self._on_pause is not None:
                self._paused = True
                self._on_pause()
            else:
                self._on_takeover("you moved the mouse")

    def check_resume(self, now: float | None = None) -> None:
        """Resume once the user has left the mouse alone for a moment."""
        now = time.monotonic() if now is None else now
        if self._paused and (not self._running() or now - self._last_user_move >= self.RESUME_AFTER):
            self._paused = False
            if self._running():
                self._on_resume()

    # ------------------------------------------------------------------ keyboard

    def handle_esc(self, injected: bool = False) -> None:
        if injected:
            return
        self._on_esc()
        now = time.monotonic()
        if now - self._last_esc < self.DOUBLE_ESC_WINDOW:
            self._last_esc = 0.0
            self._paused = False
            self._on_takeover("you pressed Esc twice")
            return
        self._last_esc = now

    def start(self) -> None:
        from pynput import keyboard, mouse

        def on_key(key, injected=False):
            if injected:
                return
            if key == keyboard.Key.esc:
                self.handle_esc()
            self._keys_down.add(key)
            ctrl = {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r} & self._keys_down
            alt = {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr} & self._keys_down
            if key == keyboard.Key.space and ctrl and alt:
                self._on_hotkey()

        def on_release(key, injected=False):
            self._keys_down.discard(key)

        def on_move(x, y, injected=False):
            self.handle_move(x, y, injected)

        self._listeners = [mouse.Listener(on_move=on_move),
                           keyboard.Listener(on_press=on_key, on_release=on_release)]
        for listener in self._listeners:
            listener.daemon = True
            listener.start()

        def resume_loop():
            while not self._stop.wait(0.25):
                self.check_resume()
        threading.Thread(target=resume_loop, daemon=True, name="takeover-resume").start()

    def stop(self) -> None:
        self._stop.set()
        for listener in self._listeners:
            listener.stop()
