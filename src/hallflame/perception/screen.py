"""Screenshots of the target window, for the planner to *see* what UI Automation can't describe."""

from __future__ import annotations

import ctypes
import io
from dataclasses import dataclass

_dpi_set = False


def make_dpi_aware() -> None:
    """Use physical pixels everywhere so UIA rects, screenshots and clicks agree."""
    global _dpi_set
    if _dpi_set:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except (OSError, AttributeError):
        ctypes.windll.user32.SetProcessDPIAware()
    _dpi_set = True


@dataclass
class Shot:
    jpeg: bytes
    left: int
    top: int
    width: int
    height: int

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Map normalised 0–1000 image coords to screen pixels."""
        x = min(max(x, 0), 1000)
        y = min(max(y, 0), 1000)
        return self.left + round(x / 1000 * self.width), self.top + round(y / 1000 * self.height)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    from ctypes import wintypes

    r = wintypes.RECT()
    # DWMWA_EXTENDED_FRAME_BOUNDS excludes the invisible resize border.
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def grab(left: int, top: int, width: int, height: int):
    """Copy just this screen region (virtual-desktop coords, any monitor) into a PIL image. ImageGrab.grab with
    all_screens=True copies the whole virtual desktop and then crops, ~2x the work on a multi-monitor setup.
    Same screen-DC BitBlt as Pillow's, so windows excluded from capture (our overlay) stay excluded."""
    from ctypes import wintypes

    from PIL import Image

    # Private DLL handles so these prototypes don't leak into other ctypes users (as in overlay/glass.py).
    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = (wintypes.HWND,)
    user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.CreateCompatibleBitmap.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int)
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
    gdi32.BitBlt.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
    gdi32.GetDIBits.argtypes = (wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT)
    gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
    gdi32.DeleteDC.argtypes = (wintypes.HDC,)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, width, height)
    try:
        if not (mem and bmp):
            raise OSError("couldn't create a bitmap to capture into")
        old = gdi32.SelectObject(mem, bmp)
        ok = gdi32.BitBlt(mem, 0, 0, width, height, screen, left, top, 0x00CC0020)  # SRCCOPY, as ImageGrab
        gdi32.SelectObject(mem, old)
        if not ok:
            raise OSError("BitBlt failed")
        hdr = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0)  # top-down, BGRX
        buf = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(mem, bmp, 0, height, buf, ctypes.byref(hdr), 0) != height:  # DIB_RGB_COLORS
            raise OSError("GetDIBits failed")
    finally:
        if bmp:
            gdi32.DeleteObject(bmp)
        if mem:
            gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)
    return Image.frombuffer("RGB", (width, height), buf, "raw", "BGRX", 0, 1)


def capture(hwnd: int, max_width: int = 1280, quality: int = 70) -> Shot | None:
    from hallflame.perception import private

    make_dpi_aware()
    if private.is_private(hwnd):
        return None
    left, top, right, bottom = window_rect(hwnd)
    if right - left < 10 or bottom - top < 10:
        return None
    box = (left, top, right, bottom)
    covered = private.areas_over(hwnd, box)
    try:
        img = grab(left, top, right - left, bottom - top)
    except OSError:  # e.g. GDI out of resources: the old whole-desktop grab still works
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    # (looked up again afterwards: a private window may have come to the front while the picture was taken)
    if private.is_private(hwnd):
        return None
    for a, b, c, d in covered + private.areas_over(hwnd, box):
        img.paste((0, 0, 0), (a - left, b - top, c - left, d - top))
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return Shot(buf.getvalue(), left, top, right - left, bottom - top)
