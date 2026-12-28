"""Apps hallflame never looks at (password managers by default; the user edits the list).

Enforced where the screen is read, so it holds for the live screen feed, tasks and searches alike: a private
window has no elements and no picture, and if one lies on top of the window being captured it's blacked out.
hallflame can still open, switch to, minimize or close such an app when asked.
"""

from __future__ import annotations

import re

DEFAULT = ("1Password", "Bitwarden", "KeePass", "KeePassXC", "LastPass", "Dashlane")
TITLE = "(private window: the user told hallflame never to look at this app)"
REFUSED = "error: this app is on the user's private list, so hallflame doesn't look at it, click or type in it. Tell the user."
_UNSAFE = re.compile(r"[,#\"'`=\\$\r\n]+")

_names: tuple[str, ...] = ()


def set_apps(names) -> None:
    """Entries ending in .exe match that program; others match a program's name or a word in the window title
    ("WhatsApp", "HDFC Bank")."""
    global _names
    seen: dict[str, str] = {}
    for n in names:
        n = " ".join(_UNSAFE.sub(" ", str(n)).split())
        if n:
            seen.setdefault(n.lower(), n)
    _names = tuple(seen.values())


def apps() -> tuple[str, ...]:
    return _names


def matching(process: str, title: str) -> str | None:
    """The list entry that makes this window private, if any."""
    process, title = process.lower(), title.lower()
    stem = process.removesuffix(".exe")
    for name in _names:
        n = name.lower()
        if n.endswith(".exe"):
            if n == process:
                return name
        elif n.replace(" ", "") == stem or re.search(rf"(?<!\w){re.escape(n)}(?!\w)", title):
            return name
    return None


# words that say nothing about which app is meant ("Google Pay", "HDFC Bank")
_GENERIC = {"root", "desktop", "client", "google", "microsoft", "windows", "apple", "adobe", "bank", "mail", "chat", "store",
            "mobile", "online", "personal", "manager", "office", "notes", "note", "files", "file", "photos", "work", "home",
            "team", "project", "browser", "player", "studio", "secure", "account", "wallet", "money", "video", "music", "book"}
_ALSO = {"olk": "outlook", "winword": "word", "ms-teams": "teams", "msteams": "teams"}


def named_in(text: str) -> bool:
    """Is one of the private apps mentioned? The list may hold a program's file name (ms-teams.exe, whatsapp.root.exe)."""
    text = text.lower()
    for name in _names:
        stem = name.lower().removesuffix(".exe")
        for n in {stem, _ALSO.get(stem, stem), *(w for w in re.split(r"[\W_]+", stem) if len(w) > 3 and w not in _GENERIC)}:
            if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text):
                return True
    return False


def is_private(hwnd: int | None) -> bool:
    if not hwnd or not _names:
        return False
    from hallflame.executor import win32

    return matching(win32.process_name(hwnd), win32._title(hwnd)) is not None


def entry_for(hwnd: int | None) -> tuple[str, str] | None:
    """(list entry, name to show) for "never look at this app"; None if it can't be named."""
    from hallflame.executor import win32

    if not hwnd or win32.class_name(hwnd) in win32.DESKTOP_CLASSES:
        return None
    process, title = win32.process_name(hwnd), win32._title(hwnd)
    if process and process != "applicationframehost.exe":  # (the shared host of Store apps: use the title)
        return process, process.removesuffix(".exe").capitalize()
    name = " ".join(_UNSAFE.sub(" ", title).split())
    return (name, name) if name else None


def areas_over(hwnd: int, box: tuple[int, int, int, int]) -> list[tuple[int, int, int, int]]:
    """Screen rects of private windows lying on top of `hwnd` inside `box` (left, top, right, bottom)."""
    if not _names:
        return []
    from hallflame.executor import win32
    from hallflame.perception.screen import window_rect

    out = []
    for h in win32.windows_above(hwnd):
        left, top, right, bottom = window_rect(h)
        left, top, right, bottom = max(left, box[0]), max(top, box[1]), min(right, box[2]), min(bottom, box[3])
        if left < right and top < bottom and is_private(h):
            out.append((left, top, right, bottom))
    return out


def titles() -> list[str]:
    """Titles of the private windows open now (to keep them out of what the models are told)."""
    if not _names:
        return []
    from hallflame.executor import win32

    return [t for h, t in win32.list_windows() if t and matching(win32.process_name(h), t)]


def scrub(text: str, hidden: list[str]) -> str:
    for t in sorted(set(hidden), key=len, reverse=True):
        text = text.replace(t, "(private window)")
    return text
