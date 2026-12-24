"""Perform real input on the desktop. Every action reports what actually happened."""

from __future__ import annotations

import os
import re
import shutil
import time
import winreg

from hallflame.executor import chrome, startapps, win32
from hallflame.perception import uia
from hallflame.perception.screen import Shot
from hallflame.perception.uia import Snapshot
from hallflame.safety.gate import SHELLS


def _center(rect: tuple[int, int, int, int]) -> tuple[int, int]:
    left, top, right, bottom = rect
    return (left + right) // 2, (top + bottom) // 2


def _element(snapshot: Snapshot | None, element_id: int):
    return snapshot.elements.get(int(element_id)) if snapshot else None


def _fresh_rect(el) -> tuple[int, int, int, int] | None | str:
    """Where the element is *now*: rects are seconds old by the time the planner acts, and lazy pages
    shift. Returns the live rect, None if the element has no size now, or "gone" if it no longer exists."""
    if el.control is None:
        return el.rect
    try:
        r = el.control.BoundingRectangle
        rect = (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        return "gone"
    return rect if rect[2] > rect[0] and rect[3] > rect[1] else None


def click(snapshot: Snapshot | None, element_id: int, double: bool = False) -> str:
    el = _element(snapshot, element_id)
    if el is None:
        return f"error: no element [{element_id}] on screen now; look again"
    if win32.ensure_target_focused() is None:
        return "error: couldn't bring the app window to the front"
    rect = _fresh_rect(el)
    if rect == "gone":
        return f"error: [{element_id}] {el.describe()} is gone from the screen; look again"
    if rect is None:
        if el.kind in INVOKABLE and _invoke(el.control):
            return f"clicked {el.describe()} (it isn't visible, pressed it directly)"
        return f"error: [{element_id}] {el.describe()} isn't visible now (hidden or collapsed); look again"
    x, y = _center(rect)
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


def type_text(text: str, force: bool = False, cancel=None) -> str:
    hwnd = win32.ensure_target_focused()
    if hwnd is None:
        return "error: couldn't bring an app window to the front to type into"
    focus_desc, focused = uia.focused_description()
    if not force and focused is not None and focused.ControlTypeName not in uia.TEXT_INPUT:
        # Neutral wording: this goes to the voice model as well as the planner.
        return (f"error: nothing typeable is focused (focus is on {focus_desc}), so nothing was typed. "
                "It needs a specific text field; if it isn't clear which one, ask the user rather than "
                "clicking around. (force=true is only for apps without fields, like terminals and games.)")
    before = _read_value(focused)
    how = _enter_text(text, terminal=force, cancel=cancel)
    return _verify(focused, before, text, f"{_typed_desc(how, text)} into "
                   f"{focus_desc or win32._title(hwnd)} ({how})")


def _typed_desc(how: str, text: str) -> str:
    return f"typed {len(text)} characters" if not how.startswith("cancelled") else "typed part of the text"


MULTILINE_CLASSES = ("richedit", "scintilla")  # Win11 Notepad's editor is RichEditD2DPT
ES_MULTILINE = 0x4


def _is_multiline(el) -> bool:
    """A document / multi-line editor: clearing it would wipe the user's whole text."""
    if el.kind == "DocumentControl":
        return True
    ctrl = el.control
    try:
        cls = (ctrl.ClassName or "").lower()
        if any(c in cls for c in MULTILINE_CLASSES):
            return True
        hwnd = ctrl.NativeWindowHandle
        return bool(hwnd) and cls == "edit" and bool(win32.user32.GetWindowLongW(hwnd, -16) & ES_MULTILINE)
    except Exception:
        return False


def type_into(snapshot: Snapshot | None, element_id: int, text: str, clear: bool | None = None,
              cancel=None) -> str:
    """Type into a specific field. clear=None: single-line fields (Edit/ComboBox) are cleared first;
    documents and multi-line editors (Notepad, Word, rich edits) never are — text goes in at the cursor,
    nothing gets wiped. clear=True/False forces it."""
    el = _element(snapshot, element_id)
    if el is None:
        return f"error: no element [{element_id}] on screen now; look again"
    if win32.ensure_target_focused() is None:
        return "error: couldn't bring the app window to the front"
    rect = _fresh_rect(el)
    if rect == "gone":
        return f"error: [{element_id}] {el.describe()} is gone from the screen; look again"
    multiline = _is_multiline(el)
    if clear is None:
        clear = el.kind in ("EditControl", "ComboBoxControl") and not multiline
    try:
        focused = bool(el.control.SetFocus() or el.control.HasKeyboardFocus)
    except Exception:
        focused = False
    if rect is None and not focused:  # hidden or collapsed since the reading: the keys (and the clearing!)
        return f"error: [{element_id}] {el.describe()} isn't visible now; look again"  # would hit another field
    # Clicking a document would move its cursor to a random spot: only when it can't be focused otherwise.
    if rect is not None and (not multiline or not focused):
        win32.click_at(*_center(rect))
    time.sleep(0.12)
    if clear:
        win32.press_combo("ctrl+a")
        win32.press_combo("backspace")
        time.sleep(0.05)
    before = "" if clear else _read_value(el.control)
    how = _enter_text(text, cancel=cancel)
    return _verify(el.control, before, text, f"typed into [{element_id}] ({how})")


def _enter_text(text: str, terminal: bool = False, cancel=None) -> str:
    """Paste when possible (exact and instant in every app tested). Otherwise type, one character at a time."""
    if not terminal and win32.paste_text(text):
        return "pasted"
    done = win32.type_slow(text, cancel=cancel)
    total = len(text.replace("\r\n", "\n"))
    return "typed" if done >= total else f"cancelled after {done} of {total} characters"


def _read_values(ctrl) -> list[str] | None:
    """Every reading of a field's text we can get. Documents: TextPattern first (Notepad's ValuePattern
    drops the end of text with emoji). Edit/ComboBox: ValuePattern first (a browser omnibox's TextPattern
    can show its placeholder mid-edit)."""
    if ctrl is None:
        return None

    def text_pattern():
        tp = ctrl.GetTextPattern()
        return None if tp is None else tp.DocumentRange.GetText(-1) or ""

    def value_pattern():
        return ctrl.GetValuePattern().Value or ""

    try:
        kind = ctrl.ControlTypeName
    except Exception:
        kind = ""
    order = (value_pattern, text_pattern) if kind in ("EditControl", "ComboBoxControl") else (text_pattern, value_pattern)
    out = []
    for read in order:
        try:
            v = read()
        except Exception:
            continue
        if v is not None:
            out.append(v)
    return out or None


def _read_value(ctrl) -> str | None:
    values = _read_values(ctrl)
    return values[0] if values else None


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
    after = None
    for _ in range(4):  # most apps show the text within ~50 ms; slow ones get up to ~0.25 s
        time.sleep(0.06)
        values = _read_values(ctrl)
        if values and any(_contains(v, text) for v in values):
            return done_msg + " — verified, the text is there exactly"
        after = values[0] if values else None
    if after is None or before is None:
        return done_msg + " — couldn't read the field back; check the screenshot"
    try:
        name = (ctrl.Name or "").strip()
    except Exception:
        name = ""
    if name and after.strip() == name:  # the field's placeholder / label, not its content
        return done_msg + " — couldn't read the field back (it shows its placeholder); check the screenshot"
    return (f"warning: {done_msg}, but the field now shows \"{after[-160:]}\" — "
            "the text didn't go in exactly; check it")


def hotkey(keys: str, times: int = 1) -> str:
    try:
        vks = win32.parse_combo(keys)
        global_keys = win32.is_global_combo(keys)
    except ValueError as exc:
        return f"error: {exc}"
    if vks == [0x5B, ord("L")]:  # Windows ignores an injected Win+L
        return "locked the PC" if win32.lock_workstation() else "error: Windows refused to lock the PC"
    if vks == [0x12, 0x73] and win32.desktop_in_front():  # Alt+F4 on the desktop asks to shut Windows down
        return "error: no app window is in front to close; say which window"
    # Media/volume keys and Win+… go to the shell: focusing a window first is useless and can fail.
    if not global_keys and win32.ensure_target_focused() is None:
        return "error: couldn't bring an app window to the front"
    times = max(1, min(int(times or 1), 50))
    for _ in range(times):
        win32.press_combo(keys)
    return f"pressed {keys}" + (f" {times} times" if times > 1 else "")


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


def _pattern_at(x: int, y: int):
    """The scroll container under the wheel point (the one the wheel will actually move)."""
    import uiautomation as auto

    try:
        ctrl = auto.ControlFromPoint(x, y)
        if ctrl is None or ctrl.ProcessId == os.getpid():  # hallflame's own overlay is under the point
            return None
        return _scroll_pattern(ctrl, search_children=False)
    except Exception:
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

    rect = el.rect if el else window_rect(hwnd)
    if el:
        fresh = _fresh_rect(el)
        rect = fresh if isinstance(fresh, tuple) else rect
    cx, cy = _center(rect)
    # Only used to *measure* the position: the container under the wheel, else the nearest scrollable one.
    pattern = (_scroll_pattern(el.control, search_children=False) if el else _pattern_at(cx, cy)) \
        or _scroll_pattern(el.control if el else auto.ControlFromHandle(hwnd), search_children=True)
    before = _percent(pattern)

    # The real mouse wheel, over the target — the cursor glides there first, like a person.
    win32.glide_to(cx, cy)
    win32.wheel_at(cx, cy, notches=(-5 if down else 5) * pages)
    time.sleep(0.15)

    after = _percent(pattern)
    if before is None or after is None:
        return f"scrolled {direction} with the mouse wheel — check the screen to see what moved"
    if abs(after - before) < 0.5:
        if down and after >= 99.5:
            return f"no movement: already at the bottom ({after:.0f}%). Scrolling further won't help."
        if not down and after <= 0.5:
            return f"no movement: already at the top ({after:.0f}%). Scrolling further won't help."
        return f"scrolled {direction} with the mouse wheel — couldn't confirm movement; check the screen"
    return f"scrolled {direction}: {before:.0f}% → {after:.0f}%"


def _percent(pattern) -> float | None:
    try:
        value = float(pattern.VerticalScrollPercent) if pattern is not None else None
    except Exception:
        return None
    return None if value is None or value < 0 else value  # -1 = UIA_ScrollPatternNoScroll


class App:
    """A spoken app name: how to recognise its windows, and how to launch it.

    launch: tried in order — "app:<Start menu name>" (Store apps by AUMID, desktop apps too),
    an .exe (App Paths / PATH), or a registered URI ("ms-settings:")."""

    def __init__(self, procs: tuple[str, ...], names: tuple[str, ...], launch: tuple[str, ...]):
        self.procs, self.names, self.launch = procs, names, launch


_OUTLOOK = App(("olk.exe", "outlook.exe"), ("outlook",), ("app:outlook", "outlook.exe", "olk.exe"))
APPS: dict[str, App] = {
    "notepad": App(("notepad.exe",), ("notepad",), ("notepad.exe",)),
    "chrome": App(("chrome.exe",), ("google chrome",), ("chrome.exe", "app:google chrome")),
    "google chrome": App(("chrome.exe",), ("google chrome",), ("chrome.exe", "app:google chrome")),
    "edge": App(("msedge.exe",), ("microsoft edge",), ("msedge.exe", "app:microsoft edge")),
    "microsoft edge": App(("msedge.exe",), ("microsoft edge",), ("msedge.exe", "app:microsoft edge")),
    "firefox": App(("firefox.exe",), ("mozilla firefox",), ("firefox.exe", "app:firefox")),
    "explorer": App(("explorer.exe",), ("file explorer",), ("explorer.exe",)),
    "file explorer": App(("explorer.exe",), ("file explorer",), ("explorer.exe",)),
    "calc": App(("calculatorapp.exe",), ("calculator",), ("calc.exe", "app:calculator")),
    "calculator": App(("calculatorapp.exe",), ("calculator",), ("calc.exe", "app:calculator")),
    "settings": App(("systemsettings.exe",), ("settings",), ("ms-settings:",)),
    "word": App(("winword.exe",), ("word",), ("winword.exe", "app:word")),
    "excel": App(("excel.exe",), ("excel",), ("excel.exe", "app:excel")),
    "powerpoint": App(("powerpnt.exe",), ("powerpoint",), ("powerpnt.exe", "app:powerpoint")),
    "outlook": _OUTLOOK,
    "mail": _OUTLOOK,
    "calendar": App(("olk.exe", "outlook.exe"), ("calendar", "outlook"),
                    ("app:calendar", "outlookcal:", "app:outlook", "outlook.exe", "olk.exe")),
    "vs code": App(("code.exe",), ("visual studio code",), ("app:visual studio code", "code.exe")),
    "visual studio code": App(("code.exe",), ("visual studio code",), ("app:visual studio code", "code.exe")),
    "code": App(("code.exe",), ("visual studio code",), ("app:visual studio code", "code.exe")),
    "spotify": App(("spotify.exe",), ("spotify", "spotify premium", "spotify free"), ("app:spotify", "spotify.exe")),
    "teams": App(("ms-teams.exe", "teams.exe"), ("microsoft teams",), ("app:microsoft teams", "ms-teams.exe")),
    "microsoft teams": App(("ms-teams.exe", "teams.exe"), ("microsoft teams",), ("app:microsoft teams", "ms-teams.exe")),
    "paint": App(("mspaint.exe",), ("paint",), ("app:paint", "mspaint.exe")),
    "whatsapp": App(("whatsapp.exe", "whatsapp.root.exe"), ("whatsapp",), ("app:whatsapp", "whatsapp:")),
    "camera": App(("windowscamera.exe",), ("camera",), ("app:camera", "microsoft.windows.camera:")),
    "photos": App(("photos.exe",), ("photos",), ("app:photos", "ms-photos:")),
    "clock": App(("time.exe",), ("clock",), ("app:clock", "ms-clock:")),
    "alarms": App(("time.exe",), ("clock",), ("app:clock", "ms-clock:")),
    "task manager": App(("taskmgr.exe",), ("task manager",), ("taskmgr.exe",)),
    "snipping tool": App(("snippingtool.exe",), ("snipping tool",), ("app:snipping tool", "ms-screenclip:")),
    "terminal": App(("windowsterminal.exe",), ("terminal",), ("wt.exe", "app:terminal")),
    "windows terminal": App(("windowsterminal.exe",), ("terminal",), ("wt.exe", "app:terminal")),
    "command prompt": App(("cmd.exe",), ("command prompt",), ("cmd.exe",)),
}
# How ordinary browser windows are titled (Edge puts a zero-width space in its name). Installed web apps
# ("YouTube Music") run in the same process without this suffix.
_BROWSER_SUFFIX = re.compile(r"(google chrome|microsoft\W*edge|mozilla firefox|firefox|brave|opera|vivaldi)"
                             r"(\W*(incognito|inprivate|private browsing|private|guest))?\W*$", re.I)
BROWSERS = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "brave.exe": "Brave",
            "opera.exe": "Opera", "vivaldi.exe": "Vivaldi"}


def _app_key(name: str) -> str:
    return " ".join(name.strip().lower().removesuffix(".exe").split())


def _is_location(name: str) -> bool:
    """A file, folder, URL or URI rather than an app name."""
    return any(c in name for c in ":/\\")


def find_running(name: str) -> tuple[int, str] | None:
    """An already-open window of the app the user named (None for files, folders, URLs, URIs)."""
    key = _app_key(name)
    if not key or _is_location(key) or "." in key:
        return None
    app = APPS.get(key) or App((f"{key.replace(' ', '')}.exe",), (key,), ())
    windows = win32.list_windows()
    for hwnd, title in windows:  # front-most first
        if win32.process_name(hwnd) in app.procs:
            if app.procs == ("explorer.exe",) and win32.class_name(hwnd) != "CabinetWClass":
                continue  # explorer.exe also owns the taskbar/desktop
            return hwnd, title
    # By title: exact name, or the app suffix ('notes.txt - Notepad') / leading name ('Spotify - song').
    # A bare substring isn't enough ('mail' is not 'Mailchimp — Chrome'), and a browser tab
    # mentioning the app ('Settings - Google Chrome') isn't the app.
    best, best_score = None, 0
    for hwnd, title in windows:
        score = max(win32.title_score(title, n) for n in app.names)
        if score >= 60 and score > best_score and not (win32.process_name(hwnd) in BROWSERS
                                                          and _BROWSER_SUFFIX.search(title)):
            best, best_score = (hwnd, title), score
    return best


CONSOLE_PROCS = ("cmd.exe", "conhost.exe", "openconsole.exe", "windowsterminal.exe", "powershell.exe", "pwsh.exe")
SHELL_META = set("&|<>^%\"")


def _is_console(hwnd: int) -> bool:
    """A console / terminal window: never the app we just launched (unless the user asked for a terminal)."""
    return win32.process_name(hwnd) in CONSOLE_PROCS or win32.class_name(hwnd) == "ConsoleWindowClass"


def _app_path(exe: str) -> str | None:
    """How to launch an .exe, if it's installed: its name when App Paths registers it (how Win+R finds
    winword.exe; Windows also handles packaged apps like Notepad that way), else its full PATH location."""
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"):
                return exe
        except OSError:
            pass
    return shutil.which(exe)


def _uri_registered(uri: str) -> bool:
    """Is the URI scheme handled by an app? (An unknown scheme opens a 'look for an app in the Store' prompt.)"""
    scheme = uri.split(":", 1)[0]
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme) as k:
            winreg.QueryValueEx(k, "URL Protocol")
        return True
    except OSError:
        return scheme.lower() in ("ms-settings", "http", "https", "shell")


def _resolve(candidate: str) -> tuple[str, str | None] | None:
    """(what to ShellExecute, Start-menu display name) for one launch candidate; None if not installed."""
    if candidate.startswith("app:"):
        hit = startapps.lookup(candidate[4:], exact_only=True)
        return (f"shell:AppsFolder\\{hit[1]}", hit[0]) if hit else None
    if candidate.endswith(":"):
        return (candidate, None) if _uri_registered(candidate) else None
    path = _app_path(candidate)
    return (path, None) if path else None


def _resolve_app(name: str) -> tuple[str, str, App] | None:
    """Spoken name -> (launch target, display name, App). Known names first, then the Start menu,
    then App Paths/PATH ('figma.exe'), then a Start-menu name starting with it."""
    key = _app_key(name)
    app = APPS.get(key)
    if app:
        for cand in app.launch:
            if (hit := _resolve(cand)):
                return hit[0], hit[1] or name, app
        return None
    generic = App((f"{key.replace(' ', '')}.exe",), (key,), ())
    if (hit := startapps.lookup(key, exact_only=True)):
        return f"shell:AppsFolder\\{hit[1]}", hit[0], App(generic.procs, (key, hit[0].lower()), ())
    for exe in (name.strip(), f"{key}.exe"):
        if " " not in exe and (path := _app_path(exe)):
            return path, name, App(generic.procs + (os.path.basename(path).lower(),), generic.names, ())
    if (hit := startapps.lookup(key)):
        return f"shell:AppsFolder\\{hit[1]}", hit[0], App(generic.procs, (key, hit[0].lower()), ())
    return None


_launched: dict[str, float] = {}  # app key -> when we launched it (a repeat call waits instead of relaunching)
RELAUNCH_GUARD = 15.0


def _wait_for_window(before: set[int], app: App | None, pid: int, wants_console: bool,
                     seconds: float = 3.0) -> tuple[int, str] | None:
    """A window that appeared since `before` (new, or a Store-app frame that uncloaked) and belongs to the
    launched app: its process, the launched pid, its name in the title, or it came to the front."""
    for _ in range(int(seconds / 0.1)):
        time.sleep(0.1)
        fg = win32.user32.GetForegroundWindow()
        for hwnd, title in win32.list_windows():
            if hwnd in before or (not wants_console and _is_console(hwnd)):
                continue
            if app is None or hwnd == fg or win32._pid(hwnd) == pid or win32.process_name(hwnd) in app.procs \
                    or any(win32.title_score(title, n) >= 50 for n in app.names):
                return hwnd, title
    return None


def open_app(name: str, new_window: bool = False) -> str:
    """Switch to the app if it's already open (like a person would); launch it otherwise."""
    name = name.strip()
    if re.match(r"(?i)^(https?://|www\.)", name):
        return open_url(name)
    if not name:
        return "error: no app name given"
    if not _is_location(name) and any(c in SHELL_META for c in name):
        return f"error: '{name}' isn't an app name (it contains shell characters); nothing was launched"
    key = _app_key(name)
    if not new_window:
        found = find_running(name)
        if found:
            _launched.pop(key, None)
            ok = win32.focus(found[0])
            return (f'"{found[1]}" was already open — switched to it' if ok
                    else f'"{found[1]}" is already open, but Windows refused to bring it to the front')
    wants_console = bool(SHELLS.search(key))
    if _is_location(name):  # a file, folder or URI: Windows picks the handler
        if re.match(r"^[a-z][a-z0-9.+-]+:(?!\\)", name, re.I) and not _uri_registered(name):
            return f"error: no app on this PC handles '{name.split(':', 1)[0]}:' links; nothing was opened"
        target, display, app = name, name, None
        if "://" not in name:
            target = os.path.expanduser(os.path.expandvars(name))  # %USERPROFILE%\\Downloads, ~/Desktop
    else:
        resolved = _resolve_app(name)
        if resolved is None and startapps.refresh():  # installed since we read the Start menu?
            resolved = _resolve_app(name)
        if resolved is None:
            if startapps.reading():
                return "error: still reading the list of installed apps; nothing was launched. Try again in a few seconds."
            close = startapps.suggestions(key)
            return (f"error: no app called '{name}' is installed; nothing was launched"
                    + (f". Similar apps: {', '.join(close)}" if close else ""))
        target, display, app = resolved
        # A short name ("registry", "command") that turns out to be a shell: the approval check saw only the name.
        if not SHELLS.search(key):
            if SHELLS.search(display):
                return f"error: that would open '{display}'; nothing was launched. If they want it, call open_app with that full name."
            if SHELLS.search(base := re.split(r"[\\/]", target)[-1]):
                return f"error: '{display}' opens a command shell ({base}); nothing was launched."
        last = _launched.get(key)
        if not new_window and last and time.monotonic() - last < RELAUNCH_GUARD:
            # Launched moments ago and still no window: a cold start. Don't start a second copy.
            for _ in range(30):
                time.sleep(0.1)
                if (got := find_running(name)):
                    _launched.pop(key, None)
                    win32.focus(got[0])
                    return f'{display} is open now: window "{got[1]}"'
            return f"warning: {display} is still starting (launched {time.monotonic() - last:.0f}s ago); not launching it twice"
    before = {h for h, _t in win32.list_windows()}
    try:
        pid = win32.shell_open(target)
    except OSError as exc:
        return f"error: Windows couldn't open '{name}': {exc.strerror or exc}"
    if app is not None:
        _launched[key] = time.monotonic()
    got = _wait_for_window(before, app, pid, wants_console)
    if got:
        _launched.pop(key, None)  # it's up: if the user closes it, "open it again" must launch it
        return f'opened {display}: new window "{got[1]}"'
    if app is None:
        return f"opened {display} (it may have opened in a window that was already open)"
    return (f"warning: launched {display}, but no window has appeared yet — it may still be loading, "
            "or it reused a window that was already open")


def _browser_window() -> tuple[int, str] | None:
    """The browser the user is working in: the foreground window if it's a browser, else the most
    recently active browser window."""
    fg = win32.user32.GetForegroundWindow()
    if fg and win32.process_name(fg) in BROWSERS:
        return fg, win32.process_name(fg)
    for hwnd, _title in win32.list_windows():
        proc = win32.process_name(hwnd)
        if proc in BROWSERS:
            return hwnd, proc
    return None


_LOADING_TITLES = {"", "untitled", "new tab", "about:blank", "loading", "loading…", "loading..."}


def _page_title(title: str) -> str:
    return title.split(" - ")[0].strip() if " - " in title else title.strip()


def open_url(url: str) -> str:
    """Open a web address in the browser the user is working in (a new tab of its last-active window),
    else the default browser. No shell parsing, so '&' and the rest of the URL survive."""
    url = url.strip()
    if not re.match(r"(?i)^https?://", url):
        if re.match(r"^[\w-]+(\.[\w-]+)+([/?#:].*)?$", url):  # 'youtube.com/…' without a scheme
            url = "https://" + url
        else:
            return f"error: '{url}' isn't a web address (http/https); nothing was opened"
    url = url.replace('"', "%22").replace(" ", "%20")
    host = re.sub(r"(?i)^https?://", "", url).split("/")[0].lower()
    browser = _browser_window()
    exe = win32.process_path(browser[0]) if browser else ""
    snapshot = {h: t for h, t in win32.list_windows()}
    try:
        if exe:
            win32.shell_open(exe, f'"{url}"')  # adds a tab to that browser's last-active window/profile
        else:
            win32.shell_open(url)
    except OSError as exc:
        return f"error: couldn't open {url}: {exc.strerror or exc}"
    name = BROWSERS.get(browser[1], "the browser") if browser else "the default browser"
    # Report the page honestly: wait (≤1.5 s) for the browser's front window to show a real page title.
    title = ""
    for _ in range(15):
        time.sleep(0.1)
        fg = win32.user32.GetForegroundWindow()
        proc = win32.process_name(fg) if fg else ""
        if proc not in BROWSERS:
            continue
        name = BROWSERS[proc]
        title = win32._title(fg)
        page = _page_title(title).lower()
        loading = page in _LOADING_TITLES or page in (host, url.lower()) or page.startswith(("http:", "https:"))
        if title != snapshot.get(fg) and not loading:
            return f'opened {url} in {name}: "{title}"'
    return f"opened {url} in {name}; the page is still loading" + (f' (window shows "{title}")' if title else "")


def list_windows() -> str:
    wins = win32.list_windows()
    return "\n".join(f"- {title}" for _h, title in wins) or "no open windows"


def focus_window(title: str) -> str:
    app = APPS.get(_app_key(title))
    found = win32.find_window(title, app.procs if app else ())
    if not found:
        return f"error: no window matching '{title}'. Open windows:\n{list_windows()}"
    ok = win32.focus(found[0])
    return f'focused "{found[1]}"' if ok else f'error: Windows refused to focus "{found[1]}"'


_PAST = {"minimize": "minimized", "maximize": "maximized", "restore": "restored", "close": "closed"}
# The last action on "the current window" (empty title): (action, hwnd, name, when). A repeated or
# retried call must not walk on to the next window in the z-order and minimize/close that too.
_last_blind: tuple[str, int, str, float] | None = None
REPEAT_GUARD = 2.0
_STILL_OPEN = 'asked "{}" to close, but it is still open (maybe a save prompt — look at the screen)'


def _current_window(action: str, title: str, hwnd: int | None) -> tuple[int | None, str | None]:
    """(hwnd, None) to act on, or (None, result) when there's nothing (more) to do."""
    global _last_blind
    if hwnd:
        return (hwnd, None) if win32.user32.IsWindow(hwnd) else (None, "error: that window is gone (already closed)")
    if title:
        app = APPS.get(_app_key(title))
        found = win32.find_window(title, app.procs if app else ())
        if found is None:
            return None, f"error: no window matching '{title}'. Open windows:\n{list_windows()}"
        return found[0], None
    if _last_blind and _last_blind[0] == action and time.monotonic() - _last_blind[3] < REPEAT_GUARD:
        if action == "close" and win32.user32.IsWindow(_last_blind[1]) and win32.user32.IsWindowVisible(_last_blind[1]):
            return None, _STILL_OPEN.format(_last_blind[2])
        return None, f'already {_PAST[action]} "{_last_blind[2]}"'
    if win32.desktop_in_front():
        return None, "error: the desktop is in front, no app window is current; say which window"
    hwnd = win32.target_window()
    if hwnd is None:
        return None, f"error: no app window is open. Open windows:\n{list_windows()}"
    return hwnd, None


def window_state(action: str, title: str = "", hwnd: int | None = None) -> str:
    """minimize | maximize | restore a window (by title, by hwnd, or the current one). Never closes anything."""
    global _last_blind
    show = {"minimize": 6, "maximize": 3, "restore": 9}.get(action)  # SW_MINIMIZE / SW_MAXIMIZE / SW_RESTORE
    if show is None:
        return f"error: unknown window action {action!r}"
    target, result = _current_window(action, title, hwnd)
    if target is None:
        return result
    name = win32._title(target)
    if action == "minimize" and win32.is_minimized(target):
        return f'"{name}" is already minimized'
    win32.user32.ShowWindow(target, show)
    if action != "minimize":
        win32.focus(target)
    if not title and not hwnd:
        _last_blind = (action, target, name, time.monotonic())
    return f'{_PAST[action]} "{name}"'


def close_window(title: str = "", hwnd: int | None = None) -> str:
    global _last_blind
    target, result = _current_window("close", title, hwnd)
    if target is None:
        return result
    name = win32._title(target)
    win32.close(target)
    if not title and not hwnd:
        _last_blind = ("close", target, name, time.monotonic())
    if not win32.wait_closed(target):
        return _STILL_OPEN.format(name)
    return f'closed "{name}"'


def chrome_profiles() -> str:
    return chrome.describe_profiles()


def open_chrome(profile: str, url: str = "") -> str:
    def chrome_windows():
        return {h: t for h, t in win32.list_windows() if win32.process_name(h) == "chrome.exe"}

    before = chrome_windows()
    out = chrome.open_profile(profile, url)
    if out.startswith("error"):
        return out
    # Return as soon as Chrome shows it (a new window, or a new tab retitling a window), at most ~1 s.
    for _ in range(10):
        time.sleep(0.1)
        now = chrome_windows()
        if any(h not in before or before[h] != t for h, t in now.items()):
            break
    return out


def _screen_fingerprint() -> str:
    """What the user can change: the window, focus, and the interactive controls (their names, states,
    and the text in fields). Page text (Text/Header/Image) and slider values are left out: a ticking
    video time or a clock would count as 'the user did something' on the next poll."""
    snap = uia.capture(max_depth=25)
    parts = [snap.window_title, snap.focused]
    for e in snap.elements.values():
        if e.kind in uia.PAGE_TEXT:
            continue
        value = e.value if e.kind in uia.TEXT_INPUT else ""
        parts.append(f"{e.kind}|{e.name}|{value}|{','.join(e.states)}")
    return "\n".join(parts)


def wait_for_change(seconds: float, cancel=None) -> str:
    """Guide mode: wait until the user changes something on screen (or time runs out)."""
    seconds = min(max(seconds, 1), 120)
    before = _screen_fingerprint()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for _ in range(7):  # check cancel every 0.1 s, not once per (slow) screen walk
            if cancel is not None and cancel.is_set():
                return "cancelled"
            time.sleep(0.1)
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
