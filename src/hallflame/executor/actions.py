"""Perform real input on the desktop. Every action reports what actually happened."""

from __future__ import annotations

import subprocess
import time

from hallflame.executor import chrome, win32
from hallflame.perception import uia
from hallflame.perception.screen import Shot
from hallflame.perception.uia import Snapshot


def _center(rect: tuple[int, int, int, int]) -> tuple[int, int]:
    left, top, right, bottom = rect
    return (left + right) // 2, (top + bottom) // 2


def _element(snapshot: Snapshot | None, element_id: int):
    return snapshot.elements.get(int(element_id)) if snapshot else None


def click(snapshot: Snapshot | None, element_id: int, double: bool = False) -> str:
    el = _element(snapshot, element_id)
    if el is None:
        return f"error: no element [{element_id}] on screen now; look again"
    if win32.ensure_target_focused() is None:
        return "error: couldn't bring the app window to the front"
    x, y = _center(el.rect)
    if not _on_screen(x, y) and el.kind in INVOKABLE and _invoke(el.control):
        return f"clicked {el.describe()} (it was off-screen, pressed it directly)"
    # Always the real mouse: the cursor glides to the target and clicks, like a person.
    win32.click_at(x, y, double=double)
    return f"clicked {el.describe()}"


def _on_screen(x: int, y: int) -> bool:
    w = win32.user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
    h = win32.user32.GetSystemMetrics(79)
    left = win32.user32.GetSystemMetrics(76)
    top = win32.user32.GetSystemMetrics(77)
    return left <= x < left + w and top <= y < top + h


INVOKABLE = {"ButtonControl", "HyperlinkControl", "MenuItemControl", "SplitButtonControl"}


def _invoke(ctrl) -> bool:
    """Press a button through UI Automation: works even if the mouse would miss or it's partly covered."""
    import uiautomation as auto

    try:
        pattern = ctrl.GetPattern(auto.PatternId.InvokePattern)
        if pattern is None:
            return False
        pattern.Invoke()
        return True
    except Exception:
        return False


def click_at(shot: Shot | None, x: float, y: float, double: bool = False) -> str:
    if shot is None:
        return "error: no screenshot available to click on"
    if win32.ensure_target_focused() is None:
        return "error: couldn't bring the app window to the front"
    sx, sy = shot.to_screen(x, y)
    win32.click_at(sx, sy, double=double)
    return f"clicked screen point ({x:.0f},{y:.0f})"


def type_text(text: str, force: bool = False) -> str:
    hwnd = win32.ensure_target_focused()
    if hwnd is None:
        return "error: couldn't bring an app window to the front to type into"
    focus_desc, focused = uia.focused_description()
    if not force and focused is not None and focused.ControlTypeName not in uia.TEXT_INPUT:
        return (f"error: nothing typeable is focused (focus is on {focus_desc}). "
                "Use type_into(element_id, text) on the text field, or click it first. "
                "Use force=true only for apps without fields (terminals, games).")
    before = _read_value(focused)
    how = _enter_text(text, terminal=force)
    return _verify(focused, before, text, f"typed {len(text)} characters into "
                   f"{focus_desc or win32._title(hwnd)} ({how})")


def type_into(snapshot: Snapshot | None, element_id: int, text: str, clear: bool | None = None) -> str:
    """Type into a specific field. Single-line fields are cleared first by default;
    documents (Notepad, Word…) never are — text goes in at the cursor, nothing gets wiped."""
    el = _element(snapshot, element_id)
    if el is None:
        return f"error: no element [{element_id}] on screen now; look again"
    if win32.ensure_target_focused() is None:
        return "error: couldn't bring the app window to the front"
    is_document = el.kind == "DocumentControl"
    if clear is None:
        clear = not is_document
    try:
        el.control.SetFocus()
    except Exception:
        pass
    if not is_document:  # clicking a document would move the cursor to a random spot
        win32.click_at(*_center(el.rect))
    time.sleep(0.12)
    if clear:
        win32.press_combo("ctrl+a")
        win32.press_combo("backspace")
        time.sleep(0.05)
    before = "" if clear else _read_value(el.control)
    how = _enter_text(text)
    return _verify(el.control, before, text, f"typed into [{element_id}] ({how})")


def _enter_text(text: str, terminal: bool = False) -> str:
    """Paste when possible (exact and instant in every app tested); type slowly otherwise."""
    if not terminal and win32.paste_text(text):
        return "pasted"
    win32.type_slow(text)
    return "typed"


def _read_value(ctrl) -> str | None:
    """Read a field's text. TextPattern first: Notepad's ValuePattern drops the end of the text
    when it contains emoji (it counts characters, not UTF-16 units)."""
    if ctrl is None:
        return None
    try:
        tp = ctrl.GetTextPattern()
        if tp is not None:
            return tp.DocumentRange.GetText(-1) or ""
    except Exception:
        pass
    try:
        return ctrl.GetValuePattern().Value or ""
    except Exception:
        return None


def _contains(field: str, text: str) -> bool:
    """Does the field contain `text`? Tolerates apps (Windows 11 Notepad) whose accessibility API
    counts emoji as one character and so cuts off the last UTF-16 units of the field."""
    norm = lambda s: s.replace("\r\n", "\n").replace("\r", "\n")  # noqa: E731
    field, text = norm(field), norm(text)
    if text in field:
        return True
    wide = sum(1 for ch in text if ord(ch) > 0xFFFF)
    if not wide:
        return False
    strip = lambda s: "".join(ch for ch in s if ord(ch) <= 0xFFFF and not 0xD800 <= ord(ch) <= 0xDFFF)  # noqa: E731
    head = strip(text)[: max(0, len(strip(text)) - wide)]
    return bool(head) and head in strip(field)


def _verify(ctrl, before: str | None, text: str, done_msg: str) -> str:
    time.sleep(0.15)
    after = _read_value(ctrl)
    if after is None or before is None:
        return done_msg + " — couldn't read the field back; check the screenshot"
    if _contains(after, text):
        return done_msg + " — verified, the text is there exactly"
    return (f"warning: {done_msg}, but the field now shows \"{after[-160:]}\" — "
            "the text didn't go in exactly; check it")


def hotkey(keys: str) -> str:
    try:
        win32.parse_combo(keys)
    except ValueError as exc:
        return f"error: {exc}"
    if win32.ensure_target_focused() is None:
        return "error: couldn't bring an app window to the front"
    win32.press_combo(keys)
    return f"pressed {keys}"


def _scroll_pattern(ctrl, search_children: bool):
    import uiautomation as auto

    def ok(c):
        try:
            p = c.GetPattern(auto.PatternId.ScrollPattern)
            return p if p and p.VerticallyScrollable else None
        except Exception:
            return None

    node = ctrl
    for _ in range(8):  # the element itself, then its ancestors
        if node is None:
            break
        p = ok(node)
        if p:
            return p
        node = node.GetParentControl()
    if search_children:
        for c, _d in auto.WalkControl(ctrl, maxDepth=12):
            p = ok(c)
            if p:
                return p
    return None


def scroll(snapshot: Snapshot | None, direction: str, pages: int = 1, element_id: int | None = None) -> str:
    import uiautomation as auto

    pages = max(1, min(int(pages or 1), 10))
    down = direction != "up"
    el = _element(snapshot, element_id) if element_id is not None else None
    hwnd = win32.ensure_target_focused()
    if hwnd is None:
        return "error: couldn't bring an app window to the front"
    from hallflame.perception.screen import window_rect

    target = el.control if el else auto.ControlFromHandle(hwnd)
    pattern = _scroll_pattern(target, search_children=el is None)  # only used to *measure* the position
    rect = el.rect if el else window_rect(hwnd)
    before = _percent(pattern)

    # The real mouse wheel, over the target — the cursor glides there first, like a person.
    win32.glide_to(*_center(rect))
    win32.wheel_at(*_center(rect), notches=(-5 if down else 5) * pages)
    time.sleep(0.15)

    after = _percent(pattern)
    if before is None or after is None:
        return f"scrolled {direction} with the mouse wheel — check the screen to see what moved"
    if abs(after - before) < 0.5:
        edge = "bottom" if down else "top"
        return f"no movement: already at the {edge} ({after:.0f}%). Scrolling further won't help."
    return f"scrolled {direction}: {before:.0f}% → {after:.0f}%"


def _percent(pattern) -> float | None:
    try:
        return float(pattern.VerticalScrollPercent) if pattern is not None else None
    except Exception:
        return None


# Spoken app names → (process names, window-title hints). Used to find an already-open window.
APPS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "notepad": (("notepad.exe",), ("notepad",)),
    "chrome": (("chrome.exe",), ("google chrome",)),
    "google chrome": (("chrome.exe",), ("google chrome",)),
    "edge": (("msedge.exe",), ("microsoft edge",)),
    "microsoft edge": (("msedge.exe",), ("microsoft edge",)),
    "firefox": (("firefox.exe",), ("mozilla firefox",)),
    "explorer": (("explorer.exe",), ("file explorer",)),
    "file explorer": (("explorer.exe",), ("file explorer",)),
    "calc": ((), ("calculator",)),
    "calculator": ((), ("calculator",)),
    "settings": ((), ("settings",)),
    "word": (("winword.exe",), (" - word",)),
    "excel": (("excel.exe",), (" - excel",)),
    "powerpoint": (("powerpnt.exe",), (" - powerpoint",)),
    "outlook": (("outlook.exe", "olk.exe"), ("outlook",)),
    "vs code": (("code.exe",), ("visual studio code",)),
    "code": (("code.exe",), ("visual studio code",)),
    "spotify": (("spotify.exe",), ("spotify",)),
    "teams": (("ms-teams.exe", "teams.exe"), ("microsoft teams",)),
    "paint": (("mspaint.exe",), (" - paint",)),
    "whatsapp": (("whatsapp.exe", "whatsapp.root.exe"), ("whatsapp",)),
}


def find_running(name: str) -> tuple[int, str] | None:
    """An already-open window of the app the user named (None for files, folders, URLs, URIs)."""
    key = name.strip().lower().removesuffix(".exe")
    if not key or any(c in key for c in ":/\\") or "." in key:
        return None
    procs, hints = APPS.get(key, ((f"{key}.exe",), (key,)))
    windows = win32.list_windows()
    for hwnd, title in windows:  # front-most first
        if procs and win32.process_name(hwnd) in procs:
            if procs == ("explorer.exe",) and win32.class_name(hwnd) != "CabinetWClass":
                continue  # explorer.exe also owns the taskbar/desktop
            return hwnd, title
    for hwnd, title in windows:
        t = title.lower()
        if any(t == h or t.endswith(h) or t.startswith(h) for h in hints):
            return hwnd, title
    return None


CONSOLE_PROCS = ("cmd.exe", "conhost.exe", "openconsole.exe", "windowsterminal.exe", "powershell.exe", "pwsh.exe")


def _is_console(hwnd: int) -> bool:
    """A console / terminal window: never the app we just launched (unless the user asked for a terminal)."""
    return win32.process_name(hwnd) in CONSOLE_PROCS or win32.class_name(hwnd) == "ConsoleWindowClass"


def open_app(name: str, new_window: bool = False) -> str:
    """Switch to the app if it's already open (like a person would); launch it otherwise."""
    if not new_window:
        found = find_running(name)
        if found:
            ok = win32.focus(found[0])
            return (f'"{found[1]}" was already open — switched to it' if ok
                    else f'"{found[1]}" is already open, but Windows refused to bring it to the front')
    before = {h for h, _t in win32.list_windows()}
    wants_console = name.strip().lower().removesuffix(".exe") in ("cmd", "powershell", "pwsh", "terminal", "wt",
                                                                  "windows terminal", "command prompt")
    # 'start' resolves App Paths and Start-menu registered names (notepad, explorer, ms-settings:).
    # CREATE_NO_WINDOW: without it the windowed .exe flashes a console (Terminal) for `cmd`, and that console
    # was then mistaken for the app's new window (and typed into).
    subprocess.Popen(["cmd", "/c", "start", "", name], shell=False,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(20):  # up to ~3s for a window to appear
        time.sleep(0.15)
        new = [t for h, t in win32.list_windows() if h not in before and (wants_console or not _is_console(h))]
        if new:
            return f'opened {name}: new window "{new[0]}"'
    return f"launched {name}; no new window yet (it may reuse an existing window or still be loading)"


def list_windows() -> str:
    wins = win32.list_windows()
    return "\n".join(f"- {title}" for _h, title in wins) or "no open windows"


def focus_window(title: str) -> str:
    found = win32.find_window(title)
    if not found:
        return f"error: no window matching '{title}'. Open windows:\n{list_windows()}"
    ok = win32.focus(found[0])
    return f'focused "{found[1]}"' if ok else f'error: Windows refused to focus "{found[1]}"'


def window_state(action: str, title: str = "") -> str:
    """minimize | maximize | restore a window (by title, or the current one). Never closes anything."""
    found = win32.find_window(title) if title else None
    hwnd = found[0] if found else (None if title else win32.target_window())
    if hwnd is None:
        return f"error: no window matching '{title}'. Open windows:\n{list_windows()}"
    name = win32._title(hwnd)
    show = {"minimize": 6, "maximize": 3, "restore": 9}.get(action)  # SW_MINIMIZE / SW_MAXIMIZE / SW_RESTORE
    if show is None:
        return f"error: unknown window action {action!r}"
    win32.user32.ShowWindow(hwnd, show)
    if action != "minimize":
        win32.focus(hwnd)
    past = {"minimize": "minimized", "maximize": "maximized", "restore": "restored"}[action]
    return f'{past} "{name}"'


def close_window(title: str = "") -> str:
    found = win32.find_window(title) if title else None
    hwnd = found[0] if found else (None if title else win32.target_window())
    if hwnd is None:
        return f"error: no window matching '{title}'. Open windows:\n{list_windows()}"
    name = win32._title(hwnd)
    win32.close(hwnd)
    time.sleep(0.4)
    still = any(h == hwnd for h, _t in win32.list_windows())
    return (f'asked "{name}" to close, but it is still open (maybe a save prompt — look at the screen)'
            if still else f'closed "{name}"')


def chrome_profiles() -> str:
    return chrome.describe_profiles()


def open_chrome(profile: str, url: str = "") -> str:
    out = chrome.open_profile(profile, url)
    time.sleep(1.0)
    return out


def _screen_fingerprint() -> str:
    snap = uia.capture(max_depth=25)
    parts = [snap.window_title, snap.focused] + [f"{e.kind}|{e.name}|{e.value}|{','.join(e.states)}"
                                                  for e in snap.elements.values()]
    return "\n".join(parts)


def wait_for_change(seconds: float, cancel=None) -> str:
    """Guide mode: wait until the user changes something on screen (or time runs out)."""
    seconds = min(max(seconds, 1), 120)
    before = _screen_fingerprint()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cancel is not None and cancel.is_set():
            return "cancelled"
        time.sleep(0.7)
        if _screen_fingerprint() != before:
            time.sleep(0.5)  # let it settle
            return "the screen changed — check whether the user did the step"
    return f"no change after {seconds:.0f}s — the user may be stuck; re-explain or ask_user"


def wait(seconds: float) -> str:
    time.sleep(min(max(seconds, 0), 10))
    return f"waited {seconds}s"


def scroll_into_view(kind: str, name: str) -> bool:
    """Find an element in the front window even if it's scrolled out of sight, and scroll it into view."""
    import uiautomation as auto

    hwnd = win32.target_window()
    if hwnd is None or not name:
        return False
    try:
        win = auto.ControlFromHandle(hwnd)
        for ctrl, _depth in auto.WalkControl(win, maxDepth=25):
            if ctrl.ControlTypeName == kind and (ctrl.Name or "") == name:
                pattern = ctrl.GetPattern(auto.PatternId.ScrollItemPattern)
                if pattern is None:
                    return False
                pattern.ScrollIntoView()
                return True
    except Exception:
        return False
    return False
