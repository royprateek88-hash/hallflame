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


def round_corners(hwnd: int) -> bool:
    """Windows 11 rounded window corners (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND, ~8 px)."""
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        pref = ctypes.c_int(2)
        return dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref)) == 0
    except OSError:
        return False
