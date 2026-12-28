"""The text, address and links of the web page in front (Chrome, Edge, Brave…), read through UI Automation.

The element list the task brain normally gets is cut to what's visible and to short names; this is the whole page,
for research. Nothing is clicked or scrolled.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

MAX_CHARS = 9000
MAX_LINKS = 40
_DOCUMENT, _HYPERLINK = 50030, 50005       # UIA control types
_CONTROL_TYPE, _NAME, _VALUE = 30003, 30005, 30045
_TEXT_PATTERN = 10014
_SUBTREE, _DESCENDANTS = 7, 4


@dataclass
class Page:
    url: str
    title: str
    text: str
    links: list[tuple[str, str]] = field(default_factory=list)  # (name, address)


def clean(text: str) -> str:
    text = text.replace("\ufffc", " ").replace("\r", "\n").replace("\xa0", " ")
    lines, out = (" ".join(x.split()) for x in text.split("\n")), []
    for line in lines:
        if line and (not out or out[-1] != line):
            out.append(line)
    return "\n".join(out)


def _wake(hwnd: int) -> list[int]:
    """A browser that was just started builds its page tree only when something asks the page itself for it (seen: 9 s
    without one). Asks, and returns the page's own windows, front page first."""
    import ctypes
    from ctypes import wintypes

    user32, found = ctypes.windll.user32, []
    name, answer = ctypes.create_unicode_buffer(64), ctypes.c_size_t()

    def each(child, _):
        user32.GetClassNameW(wintypes.HWND(child), name, 64)
        if name.value == "Chrome_RenderWidgetHostHWND" and user32.IsWindowVisible(wintypes.HWND(child)):
            found.append(child)
        return True

    user32.EnumChildWindows(wintypes.HWND(hwnd), ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
    for child in found:
        for wanted in (1, -4):  # Chrome's own "is a screen reader there?" id, and the page (OBJID_CLIENT)
            user32.SendMessageTimeoutW(wintypes.HWND(child), 0x003D, ctypes.c_size_t(0), ctypes.c_ssize_t(wanted), 2, 200, ctypes.byref(answer))
    return found


def _document(client, hwnd: int):
    root = client.ElementFromHandle(hwnd)
    found = root.FindAll(_DESCENDANTS, client.CreatePropertyCondition(_CONTROL_TYPE, _DOCUMENT))
    best = None
    for i in range(found.Length):  # the page itself comes before its iframes; side panels have no web address
        doc = found.GetElement(i)
        url = str(doc.GetCurrentPropertyValue(_VALUE) or "")
        if re.match(r"https?://", url):
            return doc, url
        best = best or (doc, url)
    return best or (None, "")


def read(hwnd: int, wait: float = 6.0, not_url: str = "", stop=lambda: False) -> Page | None:
    """The page in window `hwnd`, once it has settled (its text stopped growing). None: no readable page.
    `not_url`: the page before a click or a load; keep waiting while it's still that one. `stop()`: nobody needs it any
    more. Runs on the UIA worker."""
    import comtypes.gen.UIAutomationClient as uia_gen
    import uiautomation as auto

    client = auto.uiautomation._AutomationClient.instance().IUIAutomation
    end, last, page = time.monotonic() + wait, None, None
    doc = None
    while not stop():
        try:
            doc, url = _document(client, hwnd)
            text = ""
            if not url:
                for child in _wake(hwnd)[:1]:
                    doc, url = _document(client, child)
            if doc is not None and url and url != not_url:
                unk = doc.GetCurrentPattern(_TEXT_PATTERN)
                if unk:
                    rng = unk.QueryInterface(uia_gen.IUIAutomationTextPattern).DocumentRange
                    text = clean(rng.GetText(MAX_CHARS * 3) or "")
            if len(text) > 200 and last and last[0] == url and abs(len(text) - last[1]) <= 0.03 * len(text):
                page = Page(url, str(doc.CurrentName or ""), text[:MAX_CHARS], _links(client, doc))
                break
            if text:
                page = Page(url, str(doc.CurrentName or ""), text[:MAX_CHARS])
            last = (url, len(text))
        except Exception:  # noqa: BLE001 - pages reload and vanish while they are read
            last = None
        if time.monotonic() > end:
            if page is not None and not page.links and doc is not None:
                page.links = _links(client, doc)
            break
        time.sleep(0.35)
    return page


def _links(client, doc) -> list[tuple[str, str]]:
    try:
        req = client.CreateCacheRequest()
        for p in (_NAME, _VALUE):
            req.AddProperty(p)
        found = doc.FindAllBuildCache(_DESCENDANTS, client.CreatePropertyCondition(_CONTROL_TYPE, _HYPERLINK), req)
        count = found.Length  # (a page that is just reloading gives a NULL list)
    except Exception:  # noqa: BLE001
        return []
    out, seen = [], set()
    for i in range(count):
        try:
            e = found.GetElement(i)
            name, url = clean(e.CachedName or "").replace("\n", " "), str(e.GetCachedPropertyValue(_VALUE) or "")
        except Exception:  # noqa: BLE001
            continue
        if re.match(r"https?://", url) and len(name) > 3 and url not in seen:
            seen.add(url)
            out.append((name[:90], url))
    return out
