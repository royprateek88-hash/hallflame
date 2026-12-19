"""Thin ctypes layer over Win32: exact Unicode typing, hotkeys, and window management.

Typing uses SendInput with KEYEVENTF_UNICODE, so every character (braces, emoji,
Hindi, etc.) is typed literally regardless of keyboard layout or IME.
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE = 0x0001
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
WM_CLOSE = 0x0010
SW_RESTORE = 9
ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

VK = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "capslock": 0x14, "printscreen": 0x2C, "menu": 0x5D,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D}
MODIFIERS = {"ctrl", "control", "shift", "alt", "win"}


def _send(inputs: list[INPUT]) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise ctypes.WinError(ctypes.get_last_error())


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


def type_unicode(text: str, chunk: int = 40) -> None:
    """Type text exactly. Newlines become Enter presses."""
    text = text.replace("\r\n", "\n")
    units = text.encode("utf-16-le")
    codes = [int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2)]
    events: list[INPUT] = []
    for code in codes:
        if code == 0x0A:  # newline → real Enter key
            events += [_key(0x0D), _key(0x0D, flags=KEYEVENTF_KEYUP)]
        else:
            events += [_key(scan=code, flags=KEYEVENTF_UNICODE),
                       _key(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
    for i in range(0, len(events), chunk * 2):
        _send(events[i:i + chunk * 2])
        time.sleep(0.01)


def parse_combo(combo: str) -> list[int]:
    vks = []
    for part in [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]:
        if part in VK:
            vks.append(VK[part])
        elif len(part) == 1:
            res = user32.VkKeyScanW(ord(part))
            if res == -1:
                raise ValueError(f"unknown key: {part}")
            vks.append(res & 0xFF)
        else:
            raise ValueError(f"unknown key: {part}")
    return vks


def press_combo(combo: str) -> None:
    vks = parse_combo(combo)
    ext = lambda vk: KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0  # noqa: E731
    down = [_key(vk, flags=ext(vk)) for vk in vks]
    up = [_key(vk, flags=ext(vk) | KEYEVENTF_KEYUP) for vk in reversed(vks)]
    _send(down + up)


# ---------- windows ----------

def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _is_app_window(hwnd: int) -> bool:
    if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER: skip owned popups
        return False
    if _pid(hwnd) == os.getpid():
        return False
    return bool(_title(hwnd).strip())


def list_windows() -> list[tuple[int, str]]:
    """Top-level app windows in z-order (front first), excluding hallflame's own."""
    found: list[tuple[int, str]] = []
    cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if _is_app_window(hwnd):
            found.append((hwnd, _title(hwnd)))
        return True

    user32.EnumWindows(cb_type(cb), 0)
    return [w for w in found if w[1] not in ("Program Manager", "Windows Input Experience")]


def target_window() -> int | None:
    """The window the user means: foreground, unless that's hallflame — then the next one."""
    fg = user32.GetForegroundWindow()
    if fg and _pid(fg) != os.getpid():
        return fg
    wins = list_windows()
    return wins[0][0] if wins else None


def find_window(query: str) -> tuple[int, str] | None:
    q = query.lower().strip()
    wins = list_windows()
    for hwnd, title in wins:
        if title.lower() == q:
            return hwnd, title
    for hwnd, title in wins:
        if q in title.lower():
            return hwnd, title
    return None


def focus(hwnd: int) -> bool:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if user32.SetForegroundWindow(hwnd) and _wait_foreground(hwnd):
        return True
    # Windows blocks SetForegroundWindow unless we sent the last input. A zero-distance mouse
    # move counts as input without side effects (an Alt tap would open the app's menu shortcuts).
    _send([INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_MOVE, 0, 0)))])
    user32.SetForegroundWindow(hwnd)
    return _wait_foreground(hwnd)


def _wait_foreground(hwnd: int, timeout: float = 0.5) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.03)
    return False


def ensure_target_focused() -> int | None:
    """Make sure keystrokes go to the user's app, not hallflame's overlay.

    Returns the hwnd that is actually in front, or None if we couldn't get an app in front
    (never type blindly into whatever happens to have focus).
    """
    hwnd = target_window()
    if hwnd and user32.GetForegroundWindow() != hwnd and not focus(hwnd):
        return None
    return hwnd


def close(hwnd: int) -> None:
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


# ---------- mouse ----------

MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120


def _mouse(flags: int, data: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, ctypes.c_ulong(data & 0xFFFFFFFF).value,
                                                             flags, 0, 0)))


def move_to(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))


def click_at(x: int, y: int, button: str = "left", double: bool = False) -> None:
    move_to(x, y)
    time.sleep(0.03)
    down, up = ((MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if button == "right"
                else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))
    events = [_mouse(down), _mouse(up)]
    _send(events + events if double else events)


def wheel_at(x: int, y: int, notches: int) -> None:
    """Positive notches scroll up, negative scroll down."""
    move_to(x, y)
    time.sleep(0.03)
    step = 1 if notches > 0 else -1
    for _ in range(abs(notches)):
        _send([_mouse(MOUSEEVENTF_WHEEL, step * WHEEL_DELTA)])
        time.sleep(0.02)
