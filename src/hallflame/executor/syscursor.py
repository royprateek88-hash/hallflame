"""Make the Windows mouse pointer itself hallflame's shard while hallflame drives, and put yours back after.

This is the real pointer, not a drawing on top of it: there's only one cursor, and it moves without lag.
Windows changes it for every program at once, so putting it back must never be missed:
- show(None) when hallflame is done, when you take the mouse, and when hallflame quits;
- a tiny guard process that waits for hallflame to end, however it ends, and restores the pointer;
- a marker file while the shard is on (with the owner's process id, so a second hallflame leaves a working one
  alone), so the next start restores it if even the guard was killed.
Restoring re-reads your own pointer scheme and size from the Windows settings.

No Qt here: the guard starts fast and stays small.
"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger(__name__)

GUARD_FLAG = "--cursor-guard"
# arrow, text beam, busy, link hand, arrow + busy: what you see while things are opened, clicked and typed into
ROLES = (32512, 32513, 32514, 32649, 32650)
SPI_SETCURSORS = 0x0057
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED = 0x1000
WAIT_TIMEOUT = 0x102
MAX_FAILS = 3  # then the shard is left off for this run

_user32 = ctypes.WinDLL("user32", use_last_error=True)  # private handles: prototypes don't leak elsewhere
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


_gdi32.CreateDIBSection.restype = wintypes.HBITMAP
_gdi32.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                    wintypes.HANDLE, wintypes.DWORD)
_gdi32.CreateBitmap.restype = wintypes.HBITMAP
_gdi32.CreateBitmap.argtypes = (ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p)
_gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
_user32.CreateIconIndirect.restype = wintypes.HICON
_user32.CreateIconIndirect.argtypes = (ctypes.POINTER(_ICONINFO),)
_user32.SetSystemCursor.argtypes = (wintypes.HICON, wintypes.DWORD)
_user32.DestroyCursor.argtypes = (wintypes.HICON,)
_user32.SystemParametersInfoW.argtypes = (wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
_kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *(ctypes.POINTER(wintypes.FILETIME),) * 4)


def marker() -> Path:
    from hallflame.config import app_dir

    return app_dir() / "pointer-changed"


def _started(pid: int) -> int | None:
    """When this process started, or None if it isn't running (ids are reused, so the time tells them apart)."""
    handle = _kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return None
    try:
        if _kernel32.WaitForSingleObject(handle, 0) != WAIT_TIMEOUT:
            return None
        made, *rest = (wintypes.FILETIME() for _ in range(4))
        if not _kernel32.GetProcessTimes(handle, ctypes.byref(made), *(ctypes.byref(r) for r in rest)):
            return None
        return made.dwHighDateTime << 32 | made.dwLowDateTime
    finally:
        _kernel32.CloseHandle(handle)


def _in_use(mark: Path) -> bool:
    """The hallflame that put the shard on is still running."""
    try:
        pid, started = (int(x) for x in mark.read_text().split()[:2])
    except (OSError, ValueError):
        return False
    return _started(pid) == started


def restore(only_if_left: bool = False) -> bool:
    """Give the user their own pointer back. only_if_left: only when a hallflame that's gone left the shard on."""
    mark = marker()
    if only_if_left and (not mark.exists() or _in_use(mark)):
        return False
    ok = bool(_user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0))
    if ok:
        try:
            mark.unlink(missing_ok=True)
        except OSError:
            pass
    else:
        log.warning("couldn't restore the mouse pointer (error %d)", ctypes.get_last_error())
    return ok


def base_size() -> int:
    """The pointer size chosen in Windows' settings (32 = normal, up to 256)."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Cursors") as key:
            return max(32, min(256, int(winreg.QueryValueEx(key, "CursorBaseSize")[0])))
    except (OSError, ValueError, TypeError):
        return 32


def _make(bgra: bytes, size: int, hotspot: tuple[int, int]):
    """A cursor from top-down 32-bit BGRA pixels."""
    hdr = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), size, -size, 1, 32, 0)
    bits = ctypes.c_void_p()
    color = _gdi32.CreateDIBSection(None, ctypes.byref(hdr), 0, ctypes.byref(bits), None, 0)
    mask = _gdi32.CreateBitmap(size, size, 1, 1, bytes(((size + 15) // 16) * 2 * size))
    try:
        if not (color and mask and bits):
            return None
        ctypes.memmove(bits, bgra, size * size * 4)
        info = _ICONINFO(False, hotspot[0], hotspot[1], mask, color)
        return _user32.CreateIconIndirect(ctypes.byref(info)) or None
    finally:
        for h in (color, mask):
            if h:
                _gdi32.DeleteObject(h)


class SystemPointer:
    """`draw(state)` -> (BGRA bytes, size in px, hotspot) paints the pointer for a state."""

    def __init__(self, draw):
        self._draw = draw
        self._images: dict[str, tuple[bytes, int, tuple[int, int]]] = {}
        self._fails = 0
        self._changed = False  # Windows' pointer isn't the user's own: only a restore that worked clears this
        self.state: str | None = None  # what the pointer shows now (None = the user's own)

    def show(self, state: str | None) -> bool:
        """False = the user's own pointer couldn't be put back: call again."""
        if state is not None and self._fails >= MAX_FAILS:
            state = None
        if state is None:
            if self._changed:
                self._changed = not restore()
                if not self._changed:
                    self.state = None
            return not self._changed
        if state == self.state:
            return True
        try:
            if state not in self._images:
                self._images[state] = self._draw(state)
            mark = marker()
            if not mark.exists():
                mark.parent.mkdir(parents=True, exist_ok=True)
                mark.write_text(f"{os.getpid()} {_started(os.getpid())}\n"
                                "hallflame changed the mouse pointer and puts it back when it's done.\n")
            self.state, self._changed = state, True
            for role in ROLES:
                handle = _make(*self._images[state])
                if not handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                if not _user32.SetSystemCursor(handle, role):  # (on success Windows owns the handle)
                    err = ctypes.WinError(ctypes.get_last_error())
                    _user32.DestroyCursor(handle)
                    raise err
        except Exception as exc:  # noqa: BLE001 - never worth stopping a task: keep the normal pointer
            log.warning("can't change the mouse pointer (%s); keeping the normal one", exc)
            self._fails += 1
            self._changed, self.state = not restore(), None
        return not self._changed or self.state is not None


def start_guard() -> subprocess.Popen | None:
    """A separate process that restores the pointer when this one ends, whatever ends it."""
    frozen = getattr(sys, "frozen", False)
    cmd = [sys.executable] if frozen else [sys.executable, "-m", "hallflame.executor.syscursor"]
    try:
        return subprocess.Popen([*cmd, GUARD_FLAG, str(os.getpid())], close_fds=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    except OSError as exc:
        log.warning("couldn't start the pointer guard: %s", exc)
        return None


def guard(pid: int) -> None:
    handle = _kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if handle:
        _kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
    restore(only_if_left=True)


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == GUARD_FLAG:
    guard(int(sys.argv[2]))
