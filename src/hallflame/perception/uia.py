"""Read the user's current app through Windows UI Automation.

Produces a compact, numbered list of interactive elements (with values and states)
plus which element has keyboard focus. Screenshots complement this (screen.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

INTERACTIVE = {
    "ButtonControl", "EditControl", "MenuItemControl", "ListItemControl", "TabItemControl",
    "HyperlinkControl", "CheckBoxControl", "RadioButtonControl", "ComboBoxControl",
    "TreeItemControl", "DocumentControl", "SplitButtonControl", "MenuBarControl",
    "DataItemControl", "SliderControl",
}
TEXT_INPUT = {"EditControl", "DocumentControl", "ComboBoxControl"}
PAGE_TEXT = {"TextControl", "HeaderControl", "ImageControl"}  # read-only page content (browsers)
MAX_PAGE_TEXT = 80


@dataclass
class Element:
    id: int
    kind: str
    name: str
    rect: tuple[int, int, int, int]
    control: object  # uiautomation.Control
    value: str = ""
    states: list[str] = field(default_factory=list)

    @property
    def is_text_input(self) -> bool:
        return self.kind in TEXT_INPUT

    def describe(self) -> str:
        kind = self.kind.removesuffix("Control")
        s = f"[{self.id}] {kind} \"{self.name}\""
        if self.value:
            v = self.value.replace("\n", "⏎")
            s += f" value=\"{v[:60]}{'…' if len(v) > 60 else ''}\""
        if self.states:
            s += " (" + ", ".join(self.states) + ")"
        return s


class Snapshot:
    """Elements of the target window, indexed by id."""

    def __init__(self, window_title: str, elements: list[Element], hwnd: int | None = None,
                 focused: str = "", is_browser: bool = False):
        self.window_title = window_title
        self.is_browser = is_browser
        self.hwnd = hwnd
        self.focused = focused
        self.elements = {e.id: e for e in elements}

    def to_text(self, limit: int = 220) -> str:
        lines = [f"Window: {self.window_title}", f"Keyboard focus: {self.focused or 'unknown'}"]
        lines += [e.describe() for e in list(self.elements.values())[:limit]]
        if len(self.elements) > limit:
            lines.append(f"... {len(self.elements) - limit} more (scroll or use a screenshot)")
        if not self.elements:
            lines.append("(no accessible elements — rely on the screenshot)")
        return "\n".join(lines)


CUIAUTOMATION8 = "{e22ad333-b25f-460c-83d0-0581107395c9}"
CONNECTION_TIMEOUT_MS = 1500   # Windows' default is ~2 s
TRANSACTION_TIMEOUT_MS = 4000  # Windows' default is ~20 s: one frozen app stalled hallflame for 19 s


def set_timeouts(connection_ms: int = CONNECTION_TIMEOUT_MS, transaction_ms: int = TRANSACTION_TIMEOUT_MS) -> bool:
    """Make UI Automation give up quickly on an app that isn't answering, instead of blocking hallflame for
    ~20 s. The uiautomation library creates the original client (no timeout settings); swap in the newer
    CUIAutomation8 client, which has them. Returns False (and keeps the old client) if that isn't possible."""
    import logging

    try:
        import comtypes.client
        from uiautomation import uiautomation as u

        client = u._AutomationClient.instance()
        newer = comtypes.client.CreateObject(CUIAUTOMATION8, interface=client.UIAutomationCore.IUIAutomation2)
        newer.ConnectionTimeout = connection_ms
        newer.TransactionTimeout = transaction_ms
        client.IUIAutomation = newer
        client.ViewWalker = newer.RawViewWalker
        return True
    except Exception as exc:  # noqa: BLE001 - older Windows: keep the default client
        logging.getLogger(__name__).info("couldn't shorten UI Automation timeouts: %s", exc)
        return False


def _value(ctrl) -> str:
    try:
        if ctrl.ControlTypeName in TEXT_INPUT or ctrl.ControlTypeName == "SliderControl":
            return ctrl.GetValuePattern().Value or ""
    except Exception:
        pass
    return ""


def _states(ctrl, focused_rid) -> list[str]:
    states = []
    try:
        if not ctrl.IsEnabled:
            states.append("disabled")
        if focused_rid is not None and ctrl.GetRuntimeId() == focused_rid:
            states.append("FOCUSED")
        name = ctrl.ControlTypeName
        if name in ("CheckBoxControl",):
            states.append("checked" if ctrl.GetTogglePattern().ToggleState == 1 else "unchecked")
        if name in ("ListItemControl", "TabItemControl", "RadioButtonControl", "DataItemControl"):
            if ctrl.GetSelectionItemPattern().IsSelected:
                states.append("selected")
    except Exception:
        pass
    return states


def focused_description() -> tuple[str, object | None]:
    import uiautomation as auto

    try:
        f = auto.GetFocusedControl()
    except Exception:
        return "", None
    if f is None:
        return "", None
    kind = f.ControlTypeName.removesuffix("Control")
    editable = f.ControlTypeName in TEXT_INPUT
    return f"{kind} \"{f.Name}\"" + (" (text field)" if editable else " (not a text field)"), f


def capture(max_depth: int = 40, hwnd: int | None = None) -> Snapshot:
    import time

    import uiautomation as auto

    from hallflame.executor import win32

    hwnd = hwnd or win32.target_window()  # never hallflame's own overlay
    if hwnd is None:
        return Snapshot("(no app window)", [])
    try:
        win = auto.ControlFromHandle(hwnd)
        snap = _walk(win, hwnd, max_depth)
    except Exception:  # window closed between finding and reading it
        return Snapshot("(window just closed)", [])
    # Chromium apps (Chrome, Edge, Electron) build their accessibility tree lazily on first query.
    if len(snap.elements) < 10 and win.ClassName.startswith("Chrome_WidgetWin"):
        time.sleep(0.4)
        snap = _walk(win, hwnd, max_depth)
    return snap


def _walk(win, hwnd: int, max_depth: int) -> Snapshot:
    import uiautomation as auto

    focused_text, focused = focused_description()
    try:
        focused_rid = focused.GetRuntimeId() if focused else None
    except Exception:
        focused_rid = None

    # Browsers (Chrome/Edge/Electron): also read page text — headings, labels, paragraphs — so the
    # planner can understand web pages from the accessibility tree, not only from screenshots.
    is_browser = (win.ClassName or "").startswith("Chrome_WidgetWin")
    wanted = INTERACTIVE | PAGE_TEXT if is_browser else INTERACTIVE
    text_budget = MAX_PAGE_TEXT

    elements: list[Element] = []
    for ctrl, _depth in auto.WalkControl(win, maxDepth=max_depth + (20 if is_browser else 0)):
        try:
            kind = ctrl.ControlTypeName
            if kind not in wanted or ctrl.IsOffscreen:
                continue
            if kind in PAGE_TEXT:
                if text_budget <= 0 or len((ctrl.Name or "").strip()) < 2:
                    continue
                text_budget -= 1
            r = ctrl.BoundingRectangle
            if r.width() <= 0 or r.height() <= 0:
                continue
            elements.append(Element(len(elements) + 1, ctrl.ControlTypeName, (ctrl.Name or "")[:80],
                                    (r.left, r.top, r.right, r.bottom), ctrl,
                                    _value(ctrl), _states(ctrl, focused_rid)))
        except Exception:
            continue  # elements can vanish mid-walk
    return Snapshot(win.Name or "(untitled)", elements, hwnd, focused_text, is_browser)
