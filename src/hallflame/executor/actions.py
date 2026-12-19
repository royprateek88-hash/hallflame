"""Perform real input on the desktop."""

from __future__ import annotations

import subprocess
import time

from hallflame.executor import chrome, win32
from hallflame.perception.uia import Snapshot


def click(snapshot: Snapshot, element_id: int) -> str:
    el = snapshot.elements.get(element_id)
    if el is None:
        return f"error: no element {element_id}; call look() again"
    el.control.Click(simulateMove=False)
    return f"clicked {el.describe()}"


def type_text(text: str) -> str:
    hwnd = win32.ensure_target_focused()
    if hwnd is None:
        return "error: couldn't bring an app window to the front to type into"
    win32.type_unicode(text)
    return f"typed exactly {len(text)} characters into \"{win32._title(hwnd)}\""


def hotkey(keys: str) -> str:
    try:
        win32.parse_combo(keys)
    except ValueError as exc:
        return f"error: {exc}"
    if win32.ensure_target_focused() is None:
        return "error: couldn't bring an app window to the front"
    win32.press_combo(keys)
    return f"pressed {keys}"


def scroll(direction: str, amount: int = 3) -> str:
    import uiautomation as auto

    (auto.WheelUp if direction == "up" else auto.WheelDown)(wheelTimes=amount)
    return f"scrolled {direction} {amount}"


def open_app(name: str) -> str:
    # 'start' resolves App Paths and Start-menu registered names (notepad, explorer, ms-settings:).
    subprocess.Popen(["cmd", "/c", "start", "", name], shell=False)
    time.sleep(0.8)
    return f"opened {name}"


def list_windows() -> str:
    wins = win32.list_windows()
    return "\n".join(f"- {title}" for _h, title in wins) or "no open windows"


def focus_window(title: str) -> str:
    found = win32.find_window(title)
    if not found:
        return f"error: no window matching '{title}'. Open windows:\n{list_windows()}"
    ok = win32.focus(found[0])
    return f'focused "{found[1]}"' if ok else f'error: Windows refused to focus "{found[1]}"'


def close_window(title: str = "") -> str:
    found = win32.find_window(title) if title else None
    hwnd = found[0] if found else (None if title else win32.target_window())
    if hwnd is None:
        return f"error: no window matching '{title}'. Open windows:\n{list_windows()}"
    name = win32._title(hwnd)
    win32.close(hwnd)
    time.sleep(0.4)
    still = any(h == hwnd for h, _t in win32.list_windows())
    return (f'asked "{name}" to close, but it is still open (maybe a save prompt — call look())'
            if still else f'closed "{name}"')


def chrome_profiles() -> str:
    return chrome.describe_profiles()


def open_chrome(profile: str, url: str = "") -> str:
    out = chrome.open_profile(profile, url)
    time.sleep(1.0)
    return out


def wait(seconds: float) -> str:
    time.sleep(min(max(seconds, 0), 10))
    return f"waited {seconds}s"
