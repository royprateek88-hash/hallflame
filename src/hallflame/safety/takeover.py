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

VK_CONTROL, VK_MENU = 0x11, 0x12


def _ctrl_alt_down() -> bool:
    """Live Ctrl+Alt state. Tracking key-downs in a set got stuck after Ctrl+Alt+Del / Win+L (their key-ups
    happen on the secure desktop, out of the hook's sight), and then every plain Space toggled the mic."""
    try:
        import ctypes

        state = ctypes.WinDLL("user32").GetAsyncKeyState
        return bool(state(VK_CONTROL) & 0x8000) and bool(state(VK_MENU) & 0x8000)
    except (OSError, AttributeError):
        return False


class TakeoverWatcher:
    DOUBLE_ESC_WINDOW = 1.0   # Skydive: Esc twice within 1 second stops it
    MOVE_THRESHOLD_PX = 25    # ignore tiny jitters / touchpad noise...
    MOVE_WINDOW = 0.5         # ...and slow drift: the 25 px must happen within this many seconds
    STILL_PX = 4              # a resting hand's 1-3 px noise still counts as "let go"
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
        self._origin: tuple[int, int, float] | None = None  # x, y, when
        self._last_pos: tuple[int, int] | None = None       # last move that counted as real movement
        self._paused = False
        self._last_user_move = 0.0
        self._keyboard = None
        self._mouse = None
        self._mouse_lock = threading.Lock()
        self._started = False
        self._stop = threading.Event()

    # ------------------------------------------------------------------ mouse

    def handle_move(self, x: int, y: int, injected: bool, now: float | None = None) -> None:
        if injected or self._busy() or not self._running():
            self._origin = None
            return
        now = time.monotonic() if now is None else now
        if self._last_pos is None or abs(x - self._last_pos[0]) + abs(y - self._last_pos[1]) >= self.STILL_PX:
            self._last_pos = (x, y)
            self._last_user_move = now
        if self._paused:
            return
        if self._origin is None or now - self._origin[2] > self.MOVE_WINDOW:
            self._origin = (x, y, now)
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
            self._on_resume()  # always: a pause dropped because an approval opened must not outlive it

    def reset(self) -> None:
        """A task ended or was cancelled: forget any pause, so the next task doesn't start out paused."""
        self._paused = False
        self._origin = None

    def set_mouse_hook(self, on: bool) -> None:
        """Hook the mouse only while a task runs. A low-level hook makes every mouse event on the whole
        desktop wait for this process (and its GIL), so an always-on hook lagged the pointer everywhere."""
        if not self._started:
            return
        with self._mouse_lock:
            if on and self._mouse is None and not self._stop.is_set():
                from pynput import mouse

                self._origin = self._last_pos = None
                self._mouse = mouse.Listener(on_move=lambda x, y, injected=False: self.handle_move(x, y, injected))
                self._mouse.daemon = True
                self._mouse.start()
            elif not on and self._mouse is not None:
                self._mouse.stop()
                self._mouse = None

    # ------------------------------------------------------------------ keyboard

    def handle_esc(self, injected: bool = False) -> None:
        if injected:
            return
        self._on_esc()
        now = time.monotonic()
        if now - self._last_esc < self.DOUBLE_ESC_WINDOW:
            self._last_esc = 0.0
            self.reset()
            self._on_takeover("you pressed Esc twice")
            return
        self._last_esc = now

    def start(self) -> None:
        from pynput import keyboard

        def on_key(key, injected=False):
            if injected:
                return
            if key == keyboard.Key.esc:
                self.handle_esc()
            elif key == keyboard.Key.space and _ctrl_alt_down():
                self._on_hotkey()

        self._keyboard = keyboard.Listener(on_press=on_key)
        self._keyboard.daemon = True
        self._keyboard.start()
        self._started = True
        if self._running():
            self.set_mouse_hook(True)

        def resume_loop():
            while not self._stop.wait(0.25):
                self.check_resume()
        threading.Thread(target=resume_loop, daemon=True, name="takeover-resume").start()

    def stop(self) -> None:
        self._stop.set()
        self.set_mouse_hook(False)
        if self._keyboard is not None:
            self._keyboard.stop()
