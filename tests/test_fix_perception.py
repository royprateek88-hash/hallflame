"""UIA tree reading without a real window: fake cached/live elements stand in for COM."""

import uiautomation as auto

from hallflame.perception import uia
from hallflame.perception.uia import _Cached, _cached_nodes, _collect, _live_nodes

CT = auto.ControlType
NOT_SUPPORTED = object()  # stands in for UIA's ReservedNotSupportedValue


class Rect:
    def __init__(self, l, t, r, b):
        self.left, self.top, self.right, self.bottom = l, t, r, b


class Arr:
    def __init__(self, items):
        self.items = items
        self.Length = len(items)

    def __bool__(self):
        return True

    def GetElement(self, i):
        return self.items[i]


class FakeElem:
    """Quacks like a cache-built IUIAutomationElement (and like a uiautomation Control, for WalkControl)."""

    def __init__(self, ct, name="", children=(), rect=(0, 0, 10, 10), offscreen=False, enabled=True,
                 rid=(1,), props=None):
        self.CachedControlType, self.CachedName = ct, name
        self.CachedBoundingRectangle, self.CachedIsOffscreen, self.CachedIsEnabled = Rect(*rect), offscreen, enabled
        self.children, self.rid, self.props, self.parent = list(children), rid, props or {}, None
        for c in self.children:
            c.parent = self

    def GetCachedChildren(self):
        return Arr(self.children) if self.children else None

    def GetCachedPropertyValue(self, pid):
        assert pid == auto.PropertyId.RuntimeIdProperty
        return list(self.rid)  # comtypes hands back a sequence, GetRuntimeId a list: compare as tuples

    def GetCachedPropertyValueEx(self, pid, ignore_default):
        assert ignore_default
        return self.props.get(pid, NOT_SUPPORTED)

    # The navigation auto.WalkControl uses, to check _cached_nodes visits the same nodes in the same order.
    def GetFirstChildControl(self):
        return self.children[0] if self.children else None

    def GetNextSiblingControl(self):
        sib = self.parent.children if self.parent else []
        i = next(k for k, c in enumerate(sib) if c is self)
        return sib[i + 1] if i + 1 < len(sib) else None


def tree():
    P = auto.PropertyId
    return FakeElem(CT.WindowControl, "Win", [
        FakeElem(CT.PaneControl, "pane", [
            FakeElem(CT.ButtonControl, "OK", enabled=False),
            FakeElem(CT.GroupControl, "g", [
                FakeElem(CT.EditControl, "Search", props={P.ValueValueProperty: "cats\ndogs"}, rid=(42, 7)),
                FakeElem(CT.CheckBoxControl, "Wrap", props={P.ToggleToggleStateProperty: 1}),
                FakeElem(CT.CheckBoxControl, "No pattern"),  # non-conformant: must not claim "unchecked"
                FakeElem(CT.PaneControl, "deep", [FakeElem(CT.ButtonControl, "Deep button")]),
            ]),
            FakeElem(CT.ButtonControl, "Offscreen", offscreen=True, children=[
                FakeElem(CT.ButtonControl, "Visible child of offscreen")]),
            FakeElem(CT.ButtonControl, "Zero", rect=(5, 5, 5, 20)),
            FakeElem(CT.ListItemControl, "Row", props={P.SelectionItemIsSelectedProperty: True}),
            FakeElem(CT.TextControl, "x"),  # too short for page text
            FakeElem(CT.TextControl, "Heading one"),
            FakeElem(CT.TextControl, "Heading two"),
            FakeElem(CT.SliderControl, "Volume", props={P.ValueValueProperty: "30"}),
            FakeElem(CT.ButtonControl, "No value", props={P.ValueValueProperty: "ignored"}),
        ]),
    ])


def describe(elements):
    return [e.describe() for e in elements]


def test_cached_nodes_visit_the_same_nodes_in_the_same_order_as_walkcontrol():
    root = tree()
    for depth in (1, 2, 3, 4, 40):
        walked = [c for c, _ in auto.WalkControl(root, maxDepth=depth)]
        cached = [n.e for n in _cached_nodes(root, depth)]
        assert cached == walked, depth


def test_collect_filters_numbers_and_describes_like_before():
    els = _collect(_cached_nodes(tree(), 40), is_browser=False, focused_rid=(42, 7))
    assert describe(els) == [
        '[1] Button "OK" (disabled)',
        '[2] Edit "Search" value="cats⏎dogs" (FOCUSED)',
        '[3] CheckBox "Wrap" (checked)',
        '[4] CheckBox "No pattern"',
        '[5] Button "Deep button"',
        '[6] Button "Visible child of offscreen"',  # offscreen parents are still descended
        '[7] ListItem "Row" (selected)',
        '[8] Slider "Volume" value="30"',
        '[9] Button "No value"',
    ]
    assert els[1].is_text_input and els[0].rect == (0, 0, 10, 10)


def test_depth_limit_still_applies():
    names = [e.name for e in _collect(_cached_nodes(tree(), 3), False, None)]
    assert "Search" in names and "Deep button" not in names


def test_browser_page_text_respects_budget_and_min_length(monkeypatch):
    monkeypatch.setattr(uia, "MAX_PAGE_TEXT", 1)
    els = _collect(_cached_nodes(tree(), 40), is_browser=True, focused_rid=None)
    assert [e.name for e in els if e.kind == "TextControl"] == ["Heading one"]


def test_long_names_are_cut_and_a_failing_node_is_skipped():
    class Boom(_Cached):
        def rect(self):
            raise OSError("element not available")

    good = FakeElem(CT.ButtonControl, "n" * 200)
    nodes = [Boom(FakeElem(CT.ButtonControl, "gone"), CT.ButtonControl), _Cached(good, CT.ButtonControl)]
    els = _collect(nodes, False, None)
    assert len(els) == 1 and els[0].id == 1 and els[0].name == "n" * 80


def test_unknown_control_type_is_skipped_but_its_children_are_kept():
    root = FakeElem(CT.WindowControl, "w", [FakeElem(999999, "weird", [FakeElem(CT.ButtonControl, "Kid")])])
    assert [n.e.CachedName for n in _cached_nodes(root, 40)] == ["Kid"]


class Node:
    def __init__(self, ct, name, children=(), dead=False):
        self.ct, self.name, self.children, self.dead = ct, name, list(children), dead

    @property
    def CurrentControlType(self):
        if self.dead:
            raise OSError("UIA_E_ELEMENTNOTAVAILABLE")
        return self.ct


class Walker:
    """Raw view walker over Nodes; navigating from a dead node raises, like UIA does."""

    def __init__(self, root):
        self.parent = {}
        stack = [root]
        while stack:
            n = stack.pop()
            for c in n.children:
                self.parent[id(c)] = n
                stack.append(c)

    def GetFirstChildElement(self, n):
        if n.dead:
            raise OSError("UIA_E_ELEMENTNOTAVAILABLE")
        return n.children[0] if n.children else None

    def GetNextSiblingElement(self, n):
        if n.dead:
            raise OSError("UIA_E_ELEMENTNOTAVAILABLE")
        sib = self.parent[id(n)].children
        i = sib.index(n)
        return sib[i + 1] if i + 1 < len(sib) else None


def test_live_walk_survives_an_element_vanishing_mid_walk():
    dying = Node(CT.PaneControl, "dying", [Node(CT.ButtonControl, "D"), Node(CT.ButtonControl, "E")])
    root = Node(CT.WindowControl, "w", [
        Node(CT.ButtonControl, "A"),
        Node(CT.PaneControl, "p", [Node(CT.ButtonControl, "B"), Node(CT.ButtonControl, "C")]),
        Node(CT.GroupControl, "g", [dying]),
        Node(CT.ButtonControl, "F"),
    ])
    walker = Walker(root)
    dying.dead = True  # removed from the app while we walk: its subtree (and later siblings) can't be read
    names = [n.control.Element.name for n in _live_nodes(walker, root, 40)]
    # auto.WalkControl raised out of the whole walk here; now only the dead subtree is lost.
    assert names == ["A", "p", "B", "C", "g", "F"]


def test_walk_falls_back_to_the_live_walk_when_the_cached_read_fails(monkeypatch):
    monkeypatch.setattr(uia, "focused_description", lambda: ("", None))

    def boom(*a):
        raise OSError("timed out")

    monkeypatch.setattr(uia, "_walk_cached", boom)
    monkeypatch.setattr(uia, "_walk_live", lambda *a: "live")
    assert uia._walk(123, 40) == "live"


def test_capture_keeps_first_read_if_the_chromium_rewalk_fails(monkeypatch):
    first = uia.Snapshot("Edge", [], 5, "", is_browser=True)
    calls = []

    def walk(hwnd, depth):
        calls.append(hwnd)
        if len(calls) > 1:
            raise OSError("window closed")
        return first

    monkeypatch.setattr(uia, "_walk", walk)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert uia.capture(hwnd=5) is first and len(calls) == 2


def test_capture_says_not_responding_for_a_live_window(monkeypatch):
    def boom(*a):
        raise OSError("timeout")

    monkeypatch.setattr(uia, "_walk", boom)
    monkeypatch.setattr("ctypes.windll.user32.IsWindow", lambda h: 1)
    assert uia.capture(hwnd=5).window_title == "(app not responding)"
    monkeypatch.setattr("ctypes.windll.user32.IsWindow", lambda h: 0)
    assert uia.capture(hwnd=5).window_title == "(window just closed)"
