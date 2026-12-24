"""Frosted-glass background for hallflame's floating pill (Windows acrylic blur, clipped to a pill shape).

Uses the same composition API Windows' own flyouts use (SetWindowCompositionAttribute with
ACCENT_ENABLE_ACRYLICBLURBEHIND). If it isn't available, the pill falls back to a painted
semi-transparent background, so nothing breaks.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

log = logging.getLogger(__name__)

ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
WCA_ACCENT_POLICY = 19


class _AccentPolicy(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]


class _WinCompAttrData(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p), ("SizeOfData", ctypes.c_size_t)]


def enable_acrylic(hwnd: int, rgb: tuple[int, int, int] = (250, 250, 252), alpha: int = 0x38) -> bool:
    """Blur what's behind the window, tinted with `rgb` at `alpha` (0-255). Returns True on success."""
    try:
        user32 = ctypes.WinDLL("user32")
        fn = user32.SetWindowCompositionAttribute
        fn.argtypes = (wintypes.HWND, ctypes.POINTER(_WinCompAttrData))
        r, g, b = rgb
        accent = _AccentPolicy(ACCENT_ENABLE_ACRYLICBLURBEHIND, 2, (alpha << 24) | (b << 16) | (g << 8) | r, 0)
        data = _WinCompAttrData(WCA_ACCENT_POLICY, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p),
                                ctypes.sizeof(accent))
        return bool(fn(hwnd, ctypes.byref(data)))
    except (OSError, AttributeError) as exc:
        log.info("acrylic blur not available: %s", exc)
        return False


def clip_to_pill(hwnd: int, width_px: int, height_px: int, radius_px: int) -> None:
    """Give the window a rounded shape so the blur doesn't show as a rectangle."""
    gdi32 = ctypes.WinDLL("gdi32")
    user32 = ctypes.WinDLL("user32")
    gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
    gdi32.CreateRoundRectRgn.argtypes = (ctypes.c_int,) * 6
    user32.SetWindowRgn.argtypes = (wintypes.HWND, wintypes.HRGN, wintypes.BOOL)
    region = gdi32.CreateRoundRectRgn(0, 0, width_px + 1, height_px + 1, radius_px * 2, radius_px * 2)
    user32.SetWindowRgn(hwnd, region, True)  # the window now owns the region


WDA_EXCLUDEFROMCAPTURE = 0x11  # Windows 10 2004+: the window is left out of screenshots and recordings
BACKDROP_FROST = 7  # blur strength for hallflame's own glass (shrink factor)


def exclude_from_capture(hwnd: int) -> bool:
    """Keep the window out of screenshots, screen recordings and screen sharing (it stays visible on your
    screen). This is also what lets hallflame draw its own blur: capturing the screen behind the pill
    doesn't capture the pill itself. Returns True only if Windows confirms it."""
    try:
        user32 = ctypes.WinDLL("user32")
        user32.SetWindowDisplayAffinity.argtypes = (wintypes.HWND, wintypes.DWORD)
        user32.GetWindowDisplayAffinity.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
            return False
        got = wintypes.DWORD(0)
        return bool(user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(got))) and got.value == WDA_EXCLUDEFROMCAPTURE
    except (OSError, AttributeError) as exc:
        log.info("can't exclude the pill from capture: %s", exc)
        return False


GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000


def set_no_activate(hwnd: int, on: bool) -> None:
    """Clicks on the window don't take the foreground (or keyboard focus) from the user's app. Set on the
    HWND, not via Qt.WindowDoesNotAcceptFocus: changing Qt window flags recreates the native window."""
    try:
        user32 = ctypes.WinDLL("user32")
        user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.LONG)
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        want = (style | WS_EX_NOACTIVATE) if on else (style & ~WS_EX_NOACTIVATE)
        if want != style:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ctypes.c_long(want).value)
    except (OSError, AttributeError) as exc:
        log.info("can't change the pill's activation style: %s", exc)


def capture_behind(x: int, y: int, w: int, h: int):
    """Screenshot of a screen area (physical pixels) as a QImage, or None. Windows excluded from capture
    (the pill) aren't in it, so this is what's *behind* the pill."""
    if w <= 0 or h <= 0:
        return None
    # Copy just this small area with GDI (a full-desktop grab + crop costs ~70 ms; this is ~1-3 ms).
    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
    gdi32.BitBlt.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
    gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
    gdi32.DeleteDC.argtypes = (wintypes.HDC,)
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = (wintypes.HWND,)
    user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)

    class _BitmapInfoHeader(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    header = _BitmapInfoHeader(ctypes.sizeof(_BitmapInfoHeader), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)  # top-down
    bits = ctypes.c_void_p()
    bmp = gdi32.CreateDIBSection(mem, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
    try:
        if not bmp or not bits:
            return None
        old = gdi32.SelectObject(mem, bmp)
        ok = gdi32.BitBlt(mem, 0, 0, w, h, screen, x, y, 0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT
        gdi32.SelectObject(mem, old)
        if not ok:
            return None
        from PySide6.QtGui import QImage

        data = ctypes.string_at(bits, w * h * 4)
        return QImage(data, w, h, w * 4, QImage.Format_RGB32).copy()
    except Exception as exc:  # noqa: BLE001 - a missed frame just keeps the previous backdrop
        log.debug("backdrop capture failed: %s", exc)
        return None
    finally:
        if bmp:
            gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)


def frost(img, pad: int, factor: int = 7):
    """Blur a captured backdrop (cheap: shrink then smoothly enlarge, twice) and crop off the padding that
    was captured around it so the edges blur naturally."""
    from PySide6.QtCore import Qt

    w, h = img.width(), img.height()
    small = img.scaled(max(1, w // factor), max(1, h // factor), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    small = small.scaled(max(1, w // (factor * 2)), max(1, h // (factor * 2)), Qt.IgnoreAspectRatio,
                         Qt.SmoothTransformation)
    blurred = small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return blurred.copy(pad, pad, max(1, w - 2 * pad), max(1, h - 2 * pad))


def round_corners(hwnd: int) -> bool:
    """Windows 11 rounded window corners (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND, ~8 px)."""
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        pref = ctypes.c_int(2)
        return dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref)) == 0
    except OSError:
        return False
