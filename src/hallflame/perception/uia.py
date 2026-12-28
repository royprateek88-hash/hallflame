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


CHROMIUM_CLASS = "Chrome_WidgetWin"
TREE_SCOPE_SUBTREE = 7  # TreeScope_Element | TreeScope_Children | TreeScope_Descendants


def _value(p, kind: str) -> str:
    try:
        if kind in TEXT_INPUT or kind == "SliderControl":
            return p.value() or ""
    except Exception:
        pass
    return ""


def _states(p, kind: str, focused_rid) -> list[str]:
    states = []
    try:  # one try on purpose: a failing read drops the states after it, as it always has
        if not p.enabled():
            states.append("disabled")
        if focused_rid is not None and tuple(p.runtime_id()) == focused_rid:
            states.append("FOCUSED")
        if kind in ("CheckBoxControl",):
            states.append("checked" if p.toggle_state() == 1 else "unchecked")
        if kind in ("ListItemControl", "TabItemControl", "RadioButtonControl", "DataItemControl"):
            if p.is_selected():
                states.append("selected")
    except Exception:
        pass
    return states


def _collect(nodes, is_browser: bool, focused_rid) -> list[Element]:
    """Filter and number nodes (in document order) into Elements. Both tree readers below feed this, so the
    cached and live paths can't drift apart in what the model sees."""
    # Browsers (Chrome/Edge/Electron): also read page text — headings, labels, paragraphs — so the
    # planner can understand web pages from the accessibility tree, not only from screenshots.
    wanted = INTERACTIVE | PAGE_TEXT if is_browser else INTERACTIVE
    text_budget = MAX_PAGE_TEXT
    elements: list[Element] = []
    for p in nodes:
        try:
            kind = p.kind
            if kind not in wanted or p.offscreen():
                continue
            name = p.name() or ""
            if kind in PAGE_TEXT:
                if text_budget <= 0 or len(name.strip()) < 2:
                    continue
                text_budget -= 1
            left, top, right, bottom = p.rect()
            if right - left <= 0 or bottom - top <= 0:
                continue
            elements.append(Element(len(elements) + 1, kind, name[:80], (left, top, right, bottom), p.control,
                                    _value(p, kind), _states(p, kind, focused_rid)))
        except Exception:
            continue  # elements can vanish mid-walk
    return elements


class _Cached:
    """A node read from a cache-built element: every property is already in-process."""

    def __init__(self, e, ct: int):
        from uiautomation import PropertyId
        from uiautomation import uiautomation as u

        self.e, self.ct, self.P = e, ct, PropertyId
        self.kind = u.ControlTypeNames[ct]

    def _pattern_prop(self, pid, typ):
        # ignoreDefaultValue=True: without it UIA answers a default (ToggleState 2, "") for a missing pattern,
        # where the live path's pattern lookup fails. With it we get the "not supported" sentinel instead.
        v = self.e.GetCachedPropertyValueEx(pid, True)
        if not isinstance(v, typ):  # the sentinel (an IUnknown): the element lacks that pattern
            raise LookupError(pid)
        return v

    def offscreen(self): return self.e.CachedIsOffscreen
    def name(self): return self.e.CachedName
    def enabled(self): return self.e.CachedIsEnabled
    def runtime_id(self): return self.e.GetCachedPropertyValue(self.P.RuntimeIdProperty)
    def value(self): return self._pattern_prop(self.P.ValueValueProperty, str)
    def toggle_state(self): return self._pattern_prop(self.P.ToggleToggleStateProperty, int)
    def is_selected(self): return self._pattern_prop(self.P.SelectionItemIsSelectedProperty, (bool, int))

    def rect(self):
        r = self.e.CachedBoundingRectangle
        return r.left, r.top, r.right, r.bottom

    @property
    def control(self):  # wrapping makes no COM call; the element stays live for actions (Invoke, SetFocus...)
        from uiautomation import uiautomation as u

        return u.ControlConstructors[self.ct](element=self.e)


class _Live:
    """A node read with one cross-process call per property (the fallback path)."""

    def __init__(self, ctrl, kind: str):
        self.control, self.kind = ctrl, kind

    def offscreen(self): return self.control.IsOffscreen
    def name(self): return self.control.Name
    def enabled(self): return self.control.IsEnabled
    def runtime_id(self): return self.control.GetRuntimeId()
    def value(self): return self.control.GetValuePattern().Value
    def toggle_state(self): return self.control.GetTogglePattern().ToggleState
    def is_selected(self): return self.control.GetSelectionItemPattern().IsSelected

    def rect(self):
        r = self.control.BoundingRectangle
        return r.left, r.top, r.right, r.bottom


def _cache_request(client):
    from uiautomation import PropertyId as P

    cr = client.IUIAutomation.CreateCacheRequest()
    for pid in (P.NameProperty, P.ClassNameProperty, P.ControlTypeProperty, P.BoundingRectangleProperty,
                P.IsOffscreenProperty, P.IsEnabledProperty, P.RuntimeIdProperty, P.ValueValueProperty,
                P.ToggleToggleStateProperty, P.SelectionItemIsSelectedProperty):
        cr.AddProperty(pid)
    # The whole raw subtree, so the walk below keeps the exact order, depth limit and offscreen-subtree
    # descent of the old one-node-at-a-time walk, but costs one round trip to the app instead of ~8 per node.
    cr.TreeScope = TREE_SCOPE_SUBTREE
    cr.TreeFilter = client.IUIAutomation.RawViewCondition
    return cr


def _children(arr):
    if arr:  # NULL when the node has no children
        for i in range(arr.Length):
            yield arr.GetElement(i)


def _cached_nodes(root, max_depth: int, depth: int = 1):
    """Pre-order over the cached tree, matching auto.WalkControl's depth rule (children are depth 1)."""
    from uiautomation import uiautomation as u

    for e in _children(root.GetCachedChildren()):
        ct = e.CachedControlType
        if ct in u.ControlConstructors:
            yield _Cached(e, ct)
        if depth < max_depth:
            yield from _cached_nodes(e, max_depth, depth + 1)


def _live_nodes(walker, elem, max_depth: int, depth: int = 1):
    """Pre-order raw-view walk where a node vanishing mid-walk only loses that node's subtree (or the rest of
    its siblings), never the elements already read — auto.WalkControl let that error end the whole capture."""
    from uiautomation import uiautomation as u

    try:
        child = walker.GetFirstChildElement(elem)
    except Exception:
        return
    while child:
        try:
            ct = child.CurrentControlType
            if ct in u.ControlConstructors:
                yield _Live(u.ControlConstructors[ct](element=child), u.ControlTypeNames[ct])
        except Exception:
            pass
        if depth < max_depth:
            yield from _live_nodes(walker, child, max_depth, depth + 1)
        try:
            child = walker.GetNextSiblingElement(child)
        except Exception:
            return


def _walk_cached(hwnd: int, max_depth: int, focused_text: str, focused_rid) -> Snapshot:
    from uiautomation import uiautomation as u

    client = u._AutomationClient.instance()  # holds the CUIAutomation8 client (and its timeouts) after set_timeouts
    root = client.IUIAutomation.ElementFromHandleBuildCache(hwnd, _cache_request(client))
    is_browser = (root.CachedClassName or "").startswith(CHROMIUM_CLASS)
    nodes = _cached_nodes(root, max_depth + (20 if is_browser else 0))
    return Snapshot(root.CachedName or "(untitled)", _collect(nodes, is_browser, focused_rid), hwnd,
                    focused_text, is_browser)


def _walk_live(hwnd: int, max_depth: int, focused_text: str, focused_rid) -> Snapshot:
    import uiautomation as auto
    from uiautomation import uiautomation as u

    win = auto.ControlFromHandle(hwnd)
    is_browser = (win.ClassName or "").startswith(CHROMIUM_CLASS)
    walker = u._AutomationClient.instance().ViewWalker
    nodes = _live_nodes(walker, win.Element, max_depth + (20 if is_browser else 0))
    elements = _collect(nodes, is_browser, focused_rid)
    return Snapshot(win.Name or "(untitled)", elements, hwnd, focused_text, is_browser)


def _walk(hwnd: int, max_depth: int) -> Snapshot:
    import logging

    focused_text, focused = focused_description()
    try:
        focused_rid = tuple(focused.GetRuntimeId()) if focused else None
    except Exception:
        focused_rid = None
    try:
        return _walk_cached(hwnd, max_depth, focused_text, focused_rid)
    except Exception as exc:  # noqa: BLE001 - e.g. the app timed out on the bulk read: try node by node
        logging.getLogger(__name__).info("cached UIA read failed (%s); walking node by node", exc)
        return _walk_live(hwnd, max_depth, focused_text, focused_rid)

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


def _unreadable_title(hwnd: int) -> str:
    import ctypes

    # A live window we couldn't read is a hung app, not a closed one; saying "closed" made the planner reopen it.
    alive = ctypes.windll.user32.IsWindow(hwnd)
    return "(app not responding)" if alive else "(window just closed)"


def capture(max_depth: int = 40, hwnd: int | None = None) -> Snapshot:
    import time

    from hallflame.executor import win32

    hwnd = hwnd or win32.target_window()  # never hallflame's own overlay
    if hwnd is None:
        return Snapshot("(no app window)", [])
    from hallflame.perception import private

    if private.is_private(hwnd):  # one of the apps the user told hallflame never to look at
        return Snapshot(private.TITLE, [], hwnd)
    try:
        snap = _walk(hwnd, max_depth)
    except Exception:  # window closed (or stopped answering) between finding and reading it
        return Snapshot(_unreadable_title(hwnd), [])
    # Chromium apps (Chrome, Edge, Electron) build their accessibility tree lazily on first query.
    if len(snap.elements) < 10 and snap.is_browser:
        time.sleep(0.4)
        try:
            snap = _walk(hwnd, max_depth)
        except Exception:  # it closed during the pause: the first read is still the best we have
            pass
    # the page changed to a private one, or the app was put on the list, while it was read
    if private.is_private(hwnd) or private.matching("", snap.window_title):
        return Snapshot(private.TITLE, [], hwnd)
    return snap
