"""Thin ctypes layer over Win32: exact Unicode typing, hotkeys, and window management.

Typing uses SendInput with KEYEVENTF_UNICODE, so every character (braces, emoji,
Hindi, etc.) is typed literally regardless of keyboard layout or IME.
"""

from __future__ import annotations

import ctypes
import math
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
    """Press a key combo with small pauses, so slow apps (e.g. Windows 11 Notepad) that read the
    modifier state late still see Ctrl/Shift/Alt held down."""
    vks = parse_combo(combo)
    ext = lambda vk: KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0  # noqa: E731
    mods = [vk for vk in vks if vk in MODIFIER_VKS]
    keys = [vk for vk in vks if vk not in MODIFIER_VKS] or mods[-1:]
    mods = [m for m in mods if m not in keys]
    for vk in mods:
        _send([_key(vk, flags=ext(vk))])
    if mods:
        time.sleep(0.03)
    for vk in keys:
        _send([_key(vk, flags=ext(vk))])
        time.sleep(0.02)
        _send([_key(vk, flags=ext(vk) | KEYEVENTF_KEYUP)])
    if mods:
        time.sleep(0.05)
    for vk in reversed(mods):
        _send([_key(vk, flags=ext(vk) | KEYEVENTF_KEYUP)])


MODIFIER_VKS = {0x11, 0x10, 0x12, 0x5B}


# ---------- clipboard ----------

CF_UNICODETEXT = 13


def clipboard_has_only_text() -> bool:
    """True if the clipboard is empty or holds text — safe to borrow and restore."""
    fmt, count = 0, 0
    if not user32.OpenClipboard(None):
        return False
    try:
        while True:
            fmt = user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            count += 1
            # text formats Windows synthesises: CF_TEXT 1, CF_OEMTEXT 7, CF_UNICODETEXT 13, CF_LOCALE 16
            if fmt not in (1, 7, 13, 16) and fmt < 0xC000:
                return False
        return True
    finally:
        user32.CloseClipboard()


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
GMEM_MOVEABLE = 0x0002


def _open_clipboard() -> bool:
    for _ in range(20):  # another app may hold it for a moment
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def get_clipboard_text() -> str | None:
    if not _open_clipboard():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """Exact UTF-16 copy (emoji and other non-BMP characters included)."""
    data = text.encode("utf-16-le", "surrogatepass") + b"\x00\x00"
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        user32.CloseClipboard()


def paste_text(text: str) -> bool:
    """Paste `text` via the clipboard, then put the user's clipboard text back.
    Returns False (doing nothing) if the clipboard holds non-text data we could lose."""
    if not clipboard_has_only_text():
        return False
    previous = get_clipboard_text()
    if previous is None or not set_clipboard_text(text.replace("\r\n", "\n").replace("\n", "\r\n")):
        return False
    press_combo("ctrl+v")
    time.sleep(0.25)  # let the app read the clipboard before restoring it
    set_clipboard_text(previous)
    return True


def type_slow(text: str, delay: float = 0.03) -> None:
    """Fallback: one character at a time, slow enough for apps that read input late."""
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            _send([_key(0x0D)])
            time.sleep(0.01)
            _send([_key(0x0D, flags=KEYEVENTF_KEYUP)])
        else:
            units = ch.encode("utf-16-le")
            for i in range(0, len(units), 2):
                code = int.from_bytes(units[i:i + 2], "little")
                _send([_key(scan=code, flags=KEYEVENTF_UNICODE)])
                _send([_key(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
        time.sleep(delay)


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


kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD))
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def process_name(hwnd: int) -> str:
    """Executable name of the window's process, e.g. 'notepad.exe' ('' if unknown)."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, _pid(hwnd))
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(520)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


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


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


GLIDE_HZ = 240                      # cursor updates per second (smooth on 60-240 Hz displays)
on_cursor_move = None  # optional callback(x, y) — the shard companion rides the cursor

_winmm = ctypes.WinDLL("winmm")


def _precise_sleep(until: float) -> None:
    """Sleep until a perf_counter deadline with ~1 ms accuracy (time.sleep alone ticks at ~15 ms)."""
    while True:
        left = until - time.perf_counter()
        if left <= 0:
            return
        if left > 0.002:
            time.sleep(left - 0.0015)


def glide_to(x: int, y: int, seconds: float | None = None, on_move=None) -> None:
    """Fly the real cursor to the target so you can see where hallflame is going.

    The path arcs up-screen (overlay/flight.py) with an ease-in-out
    cubic, time-based on a high-resolution timer so the motion is fluid instead of jumping in
    15 ms ticks. The shard's point rides the cursor the whole way.
    """
    from hallflame.overlay.flight import Flight, ease_in_out_cubic

    sx, sy = cursor_pos()
    dist = math.hypot(x - sx, y - sy)
    if dist < 2:
        move_to(x, y)
        for cb in (on_move, on_cursor_move):
            if cb:
                cb(x, y)
        return
    flight = Flight.plan((sx, sy), (x, y), seconds=seconds)
    seconds = flight.duration
    _winmm.timeBeginPeriod(1)
    try:
        start = time.perf_counter()
        frame = 1 / GLIDE_HZ
        n = 0
        while True:
            t = min(1.0, (time.perf_counter() - start) / seconds)
            fx, fy = flight.point(ease_in_out_cubic(t))
            px, py = round(fx), round(fy)
            move_to(px, py)
            n += 1
            if n % 4 == 0 or t >= 1:  # the companion doesn't need every sub-frame
                for cb in (on_move, on_cursor_move):
                    if cb:
                        cb(px, py)
            if t >= 1:
                return
            _precise_sleep(start + n * frame)
    finally:
        _winmm.timeEndPeriod(1)


def click_at(x: int, y: int, button: str = "left", double: bool = False, glide: bool = True) -> None:
    if glide:
        glide_to(x, y)
    else:
        move_to(x, y)
    time.sleep(0.02)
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
