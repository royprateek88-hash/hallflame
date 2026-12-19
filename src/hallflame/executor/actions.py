"""Perform real input on the desktop."""

from __future__ import annotations

import subprocess
import time

from hallflame.perception.uia import Snapshot


def click(snapshot: Snapshot, element_id: int) -> str:
    el = snapshot.elements.get(element_id)
    if el is None:
        return f"error: no element {element_id}; call look() again"
    el.control.Click(simulateMove=False)
    return f"clicked {el.describe()}"


def type_text(text: str) -> str:
    import uiautomation as auto

    # SendKeys treats {} as special; escape braces so text is typed literally.
    auto.SendKeys(text.replace("{", "{{}").replace("}", "{}}"), interval=0.005, waitTime=0)
    return f"typed {len(text)} chars"


def hotkey(keys: str) -> str:
    """keys like 'ctrl+s' or 'alt+f4'."""
    import uiautomation as auto

    mods = {"ctrl": "{Ctrl}", "alt": "{Alt}", "shift": "{Shift}", "win": "{Win}"}
    parts = [p.strip().lower() for p in keys.split("+")]
    seq = "".join(mods.get(p, "{" + p.capitalize() + "}" if len(p) > 1 else p) for p in parts)
    auto.SendKeys(seq, waitTime=0)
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


def wait(seconds: float) -> str:
    time.sleep(min(max(seconds, 0), 10))
    return f"waited {seconds}s"
