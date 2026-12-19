"""Read the foreground app through Windows UI Automation.

Produces a compact, numbered list of interactive elements the model can refer to
by id. This is the fast path; screenshots are the fallback (see screenshot.py, v0.2).
"""

from __future__ import annotations

from dataclasses import dataclass

INTERACTIVE = {
    "ButtonControl", "EditControl", "MenuItemControl", "ListItemControl", "TabItemControl",
    "HyperlinkControl", "CheckBoxControl", "RadioButtonControl", "ComboBoxControl",
    "TreeItemControl", "DocumentControl", "SplitButtonControl",
}


@dataclass
class Element:
    id: int
    kind: str
    name: str
    rect: tuple[int, int, int, int]
    control: object  # uiautomation.Control

    def describe(self) -> str:
        kind = self.kind.removesuffix("Control")
        return f"[{self.id}] {kind} \"{self.name}\""


class Snapshot:
    """Elements of the foreground window, indexed by id."""

    def __init__(self, window_title: str, elements: list[Element]):
        self.window_title = window_title
        self.elements = {e.id: e for e in elements}

    def to_text(self, limit: int = 150) -> str:
        lines = [f"Window: {self.window_title}"]
        lines += [e.describe() for e in list(self.elements.values())[:limit]]
        if len(self.elements) > limit:
            lines.append(f"... {len(self.elements) - limit} more")
        return "\n".join(lines)


def capture(max_depth: int = 40) -> Snapshot:
    import time

    import uiautomation as auto

    from hallflame.executor import win32

    hwnd = win32.target_window()  # never hallflame's own overlay
    if hwnd is None:
        return Snapshot("(no app window)", [])
    win = auto.ControlFromHandle(hwnd)
    snap = _walk(win, max_depth)
    # Chromium apps (Chrome, Edge, Electron) build their accessibility tree lazily on first query.
    if len(snap.elements) < 10 and win.ClassName.startswith("Chrome_WidgetWin"):
        time.sleep(0.4)
        snap = _walk(win, max_depth)
    return snap


def _walk(win, max_depth: int) -> Snapshot:
    import uiautomation as auto

    elements: list[Element] = []
    for ctrl, _depth in auto.WalkControl(win, maxDepth=max_depth):
        if ctrl.ControlTypeName not in INTERACTIVE or ctrl.IsOffscreen:
            continue
        r = ctrl.BoundingRectangle
        if r.width() <= 0 or r.height() <= 0:
            continue
        elements.append(Element(len(elements) + 1, ctrl.ControlTypeName, ctrl.Name or "",
                                (r.left, r.top, r.right, r.bottom), ctrl))
    return Snapshot(win.Name or "(untitled)", elements)
