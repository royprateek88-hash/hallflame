"""The Start menu's app list (shell:AppsFolder): spoken name → launch id.

Covers Store apps (Calculator, WhatsApp, Settings: their id is an AUMID) and desktop apps alike.
Reading it takes ~1 s, so it is read once on a background thread and cached.
"""

from __future__ import annotations

import threading
import time

_apps: dict[str, tuple[str, str]] = {}  # lowercased name -> (display name, AppsFolder id); replaced whole
_lock = threading.Lock()
_loading: threading.Event | None = None  # set when the read in progress ends
_loaded_at: float | None = None          # when the last good read ended
_patience_at = 0.0                       # don't wait again before this: one wait per request is enough

STALE_AFTER = 30.0  # an unknown name re-reads a list older than this (the app may be newly installed)


def _read() -> dict[str, tuple[str, str]]:
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    apps: dict[str, tuple[str, str]] = {}
    shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
    items = shell.NameSpace("shell:AppsFolder").Items()
    for i in range(items.Count):
        item = items.Item(i)
        name, path = str(item.Name or "").strip(), str(item.Path or "").strip()
        if name and path:
            apps.setdefault(name.lower(), (name, path))
    return apps


def _load(done: threading.Event) -> None:
    global _apps, _loading, _loaded_at
    apps: dict[str, tuple[str, str]] = {}
    try:
        apps = _read()
    except Exception:
        pass  # keep the old list; open_app still has its own list, App Paths and PATH
    with _lock:
        if apps:  # swapped in one go, so nobody ever reads a half-filled list
            _apps, _loaded_at = apps, time.monotonic()
        _loading = None
    done.set()


def _start() -> threading.Event:
    """Begin reading the list, or join the read already running."""
    global _loading
    with _lock:
        if _loading is None:
            _loading = threading.Event()
            threading.Thread(target=_load, args=(_loading,), name="startapps", daemon=True).start()
        return _loading


def reading() -> bool:
    """The list is being read right now, so a missing name proves nothing yet."""
    return _loading is not None


def warm() -> None:
    """Start reading the app list in the background, unless we have it (a failed read is tried again)."""
    if _loaded_at is None:
        _start()


def _wait(done: threading.Event, timeout: float) -> None:
    """Wait for a read, but only once per request: opening one app looks names up several times, and a
    slow PC must not make each of them wait."""
    global _patience_at
    if time.monotonic() < _patience_at:
        return
    if not done.wait(timeout):
        _patience_at = time.monotonic() + 5.0


def all_apps(timeout: float = 5.0) -> dict[str, tuple[str, str]]:
    if _loaded_at is None:
        _wait(_start(), timeout)
    return _apps


def refresh(timeout: float = 3.0) -> bool:
    """Read the list again if it is old. True if it was: a name that wasn't there may be now."""
    if _loaded_at is None or time.monotonic() - _loaded_at < STALE_AFTER:
        return False
    before = _loaded_at
    _wait(_start(), timeout)
    return _loaded_at != before


_NOISE = ("microsoft ", "windows ")


def lookup(name: str, exact_only: bool = False, apps: dict | None = None) -> tuple[str, str] | None:
    """(display name, AppsFolder id) for a spoken app name. Exact or prefix matches only:
    a fuzzy match could launch the wrong app."""
    q = " ".join(name.lower().split())
    if not q:
        return None
    apps = all_apps() if apps is None else apps
    if q in apps:
        return apps[q]
    for key, val in apps.items():  # 'teams' -> 'Microsoft Teams', 'edge' -> 'Microsoft Edge'
        if any(key == p + q for p in _NOISE):
            return val
    if exact_only:
        return None
    starts = sorted((k for k in apps if k.startswith(q + " ")), key=len)  # 'whatsapp' -> 'WhatsApp Beta'
    return apps[starts[0]] if starts else None


def suggestions(name: str, apps: dict | None = None) -> list[str]:
    import difflib

    apps = all_apps(0.5) if apps is None else apps
    return [apps[k][0] for k in difflib.get_close_matches(name.lower(), list(apps), n=3, cutoff=0.6)]
