"""Thin ctypes layer over Win32: exact Unicode typing, hotkeys, and window management.

Typing uses SendInput with KEYEVENTF_UNICODE, so every character (braces, emoji,
Hindi, etc.) is typed literally regardless of keyboard layout or IME.
"""

from __future__ import annotations

import ctypes
import math
import os
import re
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
    "capslock": 0x14, "printscreen": 0x2C, "menu": 0x5D, "apps": 0x5D, "pausebreak": 0x13,
    "plus": 0xBB, "equals": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE,
    # media / volume keys work system-wide, whatever window is in front
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD, "mute": 0xAD,
    "playpause": 0xB3, "play": 0xB3, "pause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "mediastop": 0xB2,
    "browserback": 0xA6, "browserforward": 0xA7, "browserrefresh": 0xA8, "browserstop": 0xA9,
    "browsersearch": 0xAA, "browserfavorites": 0xAB, "browserhome": 0xAC,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
ALIASES = {
    "windows": "win", "super": "win", "meta": "win", "cmd": "win", "lwin": "win", "start": "win",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "uparrow": "up", "downarrow": "down", "leftarrow": "left", "rightarrow": "right",
    "pgup": "pageup", "pgdn": "pagedown", "pgdown": "pagedown", "ins": "insert", "break": "pausebreak",
    "volup": "volumeup", "voldown": "volumedown", "mutevolume": "volumemute", "volumemuted": "volumemute",
    "mediaplaypause": "playpause", "mediaplay": "playpause", "mediapause": "playpause",
    "medianexttrack": "nexttrack", "next": "nexttrack", "medianext": "nexttrack",
    "mediaprevtrack": "prevtrack", "previous": "prevtrack", "prev": "prevtrack", "mediaprevious": "prevtrack",
    "previoustrack": "prevtrack", "stopmedia": "mediastop",
}
MEDIA_VKS = set(range(0xAD, 0xB8))  # mute, volume, tracks, play/pause: global, no window focus needed
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D} | set(range(0xA6, 0xB8))
MODIFIERS = {"ctrl", "control", "shift", "alt", "win"}


def _send(inputs: list[INPUT]) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise ctypes.WinError(ctypes.get_last_error())


def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    return INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


def _char_events(ch: str) -> list[INPUT]:
    if ch == "\n":  # newline → real Enter key
        return [_key(0x0D), _key(0x0D, flags=KEYEVENTF_KEYUP)]
    units = ch.encode("utf-16-le", "surrogatepass")
    events = []
    for i in range(0, len(units), 2):
        code = int.from_bytes(units[i:i + 2], "little")
        events += [_key(scan=code, flags=KEYEVENTF_UNICODE),
                   _key(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
    return events


user32.VkKeyScanW.restype = ctypes.c_short  # -1 = no key; high byte = shift state


def _normalise(combo: str) -> list[str]:
    s = combo.lower().replace(" ", "").replace("_", "")
    s = re.sub(r"\+\+", "+plus", s)  # 'ctrl++' — the '+' key itself, not a separator
    s = "plus" if s == "+" else s
    return [ALIASES.get(p, p) for p in s.split("+") if p]


def parse_combo(combo: str) -> list[int]:
    vks: list[int] = []
    for part in _normalise(combo):
        if part in VK:
            vks.append(VK[part])
        elif len(part) == 1:
            res = user32.VkKeyScanW(ord(part))
            if res == -1:
                raise ValueError(f"unknown key: {part}")
            if res & 0x100 and 0x10 not in vks:  # the character needs Shift ('?' is shift+/)
                vks.append(0x10)
            vks.append(res & 0xFF)
        else:
            raise ValueError(f"unknown key: {part}")
    if not vks:
        raise ValueError(f"no keys in {combo!r}")
    return vks


def is_global_combo(combo: str) -> bool:
    """Media/volume keys and Win+… shortcuts go to the shell, not to a window: no focusing needed."""
    vks = parse_combo(combo)
    return all(vk in MEDIA_VKS for vk in vks) or 0x5B in vks


def tap(vk: int, times: int = 1) -> None:
    """Press one key `times` times in a single batch (volume steps etc.)."""
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0
    _send([_key(vk, flags=flags), _key(vk, flags=flags | KEYEVENTF_KEYUP)] * max(1, times))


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


def type_slow(text: str, delay: float = 0.03, cancel=None) -> int:
    """Fallback when pasting isn't possible: one character at a time, slow enough for apps that read input
    late. Don't speed this up: Windows 11 Notepad garbles text ("and hhhhh") at 10-15 ms per character or
    with several characters per SendInput batch; 20 ms was clean, 30 ms leaves a margin on a busy PC. Returns how many characters were typed (fewer only if `cancel` got set)."""
    chars = text.replace("\r\n", "\n")
    for i, ch in enumerate(chars):
        if cancel is not None and cancel.is_set():
            return i
        for ev in _char_events(ch):
            _send([ev])
        time.sleep(delay)
    return len(chars)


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


GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x8, 0x80, 0x40000, 0x08000000
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetWindowLongW.restype = ctypes.c_long
_dwmapi = ctypes.WinDLL("dwmapi")
_dwmapi.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
DWMWA_CLOAKED = 14
# The desktop and the taskbar: never "the app the user means" (WM_CLOSE to Progman = shutdown dialog).
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
# Store-app frames: when suspended/prelaunched they stay cloaked (invisible) but look like windows.
UWP_FRAMES = {"ApplicationFrameWindow", "Windows.UI.Core.CoreWindow"}


def exstyle(hwnd: int) -> int:
    return user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF


def is_cloaked(hwnd: int) -> bool:
    """Invisible although 'visible': a suspended Store app, or a window on another virtual desktop."""
    val = wintypes.DWORD()
    if _dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val)) != 0:
        return False
    return val.value != 0


def is_minimized(hwnd: int) -> bool:
    return bool(user32.IsIconic(hwnd))


def is_topmost(hwnd: int) -> bool:
    return bool(exstyle(hwnd) & WS_EX_TOPMOST)


def _is_app_window(hwnd: int) -> bool:
    if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER: skip owned popups
        return False
    if _pid(hwnd) == os.getpid() or not _title(hwnd).strip():
        return False
    ex = exstyle(hwnd)
    # Tool windows / no-activate widgets (desktop pets, overlays) aren't apps the user switches to.
    if ex & WS_EX_NOACTIVATE or (ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW):
        return False
    cls = class_name(hwnd)
    if cls in SHELL_CLASSES:
        return False
    # Other cloaked windows are usually on another virtual desktop: still real, still switchable.
    return not (cls in UWP_FRAMES and is_cloaked(hwnd))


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


def windows_above(hwnd: int) -> list[int]:
    """Visible top-level windows of other programs in front of `hwnd` in the z-order (dialogs included)."""
    found: list[int] = []
    cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        if h == hwnd:
            return False
        if user32.IsWindowVisible(h) and not is_minimized(h) and not is_cloaked(h) and _pid(h) != os.getpid():
            found.append(h)
        return True

    user32.EnumWindows(cb_type(cb), 0)
    return found


def desktop_in_front() -> bool:
    """The desktop or the taskbar has focus (e.g. after Win+D): no app is 'the current window'."""
    fg = user32.GetForegroundWindow()
    return bool(fg) and class_name(fg) in SHELL_CLASSES


def _usable_foreground(hwnd: int) -> bool:
    # Owned dialogs (Save As…) are fine here — the user is looking at them.
    return (_pid(hwnd) != os.getpid() and class_name(hwnd) not in SHELL_CLASSES
            and not is_cloaked(hwnd) and not exstyle(hwnd) & WS_EX_NOACTIVATE)


DESKTOP_CLASSES = ("Progman", "WorkerW")


def target_window() -> int | None:
    """The window the user means: the foreground app; if that's hallflame or the taskbar, the app
    that was in front before it. Always-on-top widgets (pets, players) sit above everything in the
    z-order, so the first normal window is the one the user was last working in."""
    fg = user32.GetForegroundWindow()
    if fg and (_usable_foreground(fg) or class_name(fg) in DESKTOP_CLASSES):
        return fg  # the desktop counts when it's in front: its icons can be read and clicked
    wins = [h for h, _t in list_windows() if not is_minimized(h) and not is_cloaked(h)]
    normal = [h for h in wins if not is_topmost(h)]
    return (normal or wins or [None])[0]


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


def process_path(hwnd: int) -> str:
    """Full executable path of the window's process ('' if unknown)."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, _pid(hwnd))
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(520)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(handle)


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


APP_SEPARATORS = (" - ", " — ", " – ", " | ")


def title_score(title: str, query: str) -> int:
    """How well a window title names `query`: exact 100, app suffix ('x - Figma') 80,
    leading name ('Figma - x') 60, whole word 50, any substring 40, else 0."""
    t, q = title.lower().strip(), query.lower().strip()
    if not q or q not in t:
        return 0
    if t == q:
        return 100
    if any(t.endswith(sep + q) for sep in APP_SEPARATORS):
        return 80
    if any(t.startswith(q + sep) for sep in APP_SEPARATORS):
        return 60
    return 50 if re.search(rf"(?<!\w){re.escape(q)}(?!\w)", t) else 40


def find_window(query: str, procs: tuple[str, ...] = ()) -> tuple[int, str] | None:
    """The window `query` names best. A window of the app's own process (figma.exe for 'Figma', or
    `procs`) beats one that merely mentions it ('Figma notes — Claude'); visible beats minimized."""
    q = query.lower().strip()
    if not q:
        return None
    wanted = set(procs) | {q.replace(" ", "") + ".exe"}
    best, best_key = None, None
    for rank, (hwnd, title) in enumerate(list_windows()):
        score = title_score(title, q)
        if score < 90 and process_name(hwnd) in wanted:
            score = 90
        if not score:
            continue
        key = (score, not is_minimized(hwnd), -rank)
        if best_key is None or key > best_key:
            best, best_key = (hwnd, title), key
    return best


def wait_closed(hwnd: int, timeout: float = 1.5) -> bool:
    """Poll until the window is gone or hidden (WM_CLOSE usually finishes in well under 100 ms)."""
    for _ in range(max(1, int(timeout / 0.05))):
        if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
            return True
        time.sleep(0.05)
    return not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd)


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


# ---------- launching ----------

class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(SHELLEXECUTEINFOW),)
_ole32 = ctypes.WinDLL("ole32")
kernel32.GetProcessId.argtypes = (wintypes.HANDLE,)
SEE_MASK_NOCLOSEPROCESS, SEE_MASK_NOASYNC, SEE_MASK_FLAG_NO_UI = 0x40, 0x100, 0x400


def shell_open(target: str, params: str = "") -> int:
    """Open a program, file, folder, URL, URI or shell:AppsFolder\\<AUMID> the way Explorer does.
    No cmd.exe: nothing is parsed by a shell, so '&' in a URL stays part of the URL.
    Returns the new process id (0 when the shell reused or brokered a process).
    Raises OSError if Windows can't open it (no error dialog is shown)."""
    _ole32.CoInitializeEx(None, 0x2 | 0x4)  # STA, no OLE1 DDE; already-initialised threads just get S_FALSE
    info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW),
                             fMask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI,
                             lpVerb="open", lpFile=target, lpParameters=params or None, nShow=1)
    if not _shell32.ShellExecuteExW(ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not info.hProcess:
        return 0
    try:
        return kernel32.GetProcessId(info.hProcess)
    finally:
        kernel32.CloseHandle(info.hProcess)


def lock_workstation() -> bool:
    """Injected Win+L is ignored by Windows; this is the real lock."""
    return bool(user32.LockWorkStation())


# ---------- mouse ----------

MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120


def _mouse(flags: int, data: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, ctypes.c_ulong(data & 0xFFFFFFFF).value,
                                                             flags, 0, 0)))


gliding = False                     # hallflame is flying the pointer right now
last_set: tuple[int, int] | None = None  # where hallflame last put it: anywhere else, the user moved it


def move_to(x: int, y: int) -> None:
    global last_set
    last_set = (int(x), int(y))
    user32.SetCursorPos(int(x), int(y))


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


GLIDE_HZ = 240                      # cursor updates per second (smooth on 60-240 Hz displays)
on_cursor_move = None  # optional callback(x, y) — the comet tail follows the flight


def glide_to(x: int, y: int, seconds: float | None = None, on_move=None) -> None:
    global gliding
    gliding = True
    try:
        _glide(x, y, seconds, on_move)
    finally:
        gliding = False


def _glide(x: int, y: int, seconds: float | None = None, on_move=None) -> None:
    """Fly the real cursor to the target so you can see where hallflame is going.

    The path arcs up-screen (overlay/flight.py) with an ease-in-out
    cubic, time-based so the motion is fluid. Python 3.11+ sleeps on a high-resolution waitable timer,
    so a plain sleep to each frame's deadline is accurate enough — no spin-wait holding the GIL that the
    overlay's paint thread needs during the flight. (The pointer itself is the shard meanwhile: syscursor.py.)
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
        time.sleep(max(0.0, start + n * frame - time.perf_counter()))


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
