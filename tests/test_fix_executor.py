"""Executor fixes (group D1). Everything that would touch the real desktop is monkeypatched:
no keys are pressed, nothing is launched, no volume/brightness/lock changes."""

import threading
from types import SimpleNamespace

import pytest

from hallflame.executor import actions, startapps, system, win32
from hallflame.perception.uia import Element, Snapshot


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(actions.time, "sleep", lambda s: None)


# ---------- key combos ----------

def test_parse_combo_aliases_media_and_plus():
    p = win32.parse_combo
    assert p("ctrl++") == p("ctrl+plus") == [0x11, 0xBB]
    assert p("windows+d") == [0x5B, ord("D")]
    assert p("arrowdown") == [0x28] and p("pgdn") == [0x22]
    assert p("volume up") == [0xAF] and p("volumedown") == [0xAE] and p("mute") == [0xAD]
    assert p("media_play_pause") == p("playpause") == [0xB3]
    assert p("next") == [0xB0] and p("previous") == [0xB1]
    assert p("ctrl+?") == [0x11, 0x10, 0xBF], "characters that need Shift get Shift"
    assert p("Ctrl + Shift + T") == [0x11, 0x10, ord("T")]
    with pytest.raises(ValueError):
        p("ctrl+banana")
    assert win32.is_global_combo("volumeup") and win32.is_global_combo("win+d")
    assert not win32.is_global_combo("ctrl+c")


def test_hotkey_media_skips_focus_and_win_l_really_locks(monkeypatch):
    pressed, locked = [], []
    monkeypatch.setattr(win32, "press_combo", pressed.append)
    monkeypatch.setattr(win32, "lock_workstation", lambda: locked.append(1) or True)
    monkeypatch.setattr(win32, "ensure_target_focused", lambda: pytest.fail("media keys need no focus"))
    assert actions.hotkey("volumeup", times=3) == "pressed volumeup 3 times"
    assert pressed == ["volumeup"] * 3
    assert actions.hotkey("win+l") == "locked the PC" and locked == [1]
    assert len(pressed) == 3, "Win+L is not injected (Windows ignores it)"


# ---------- typing ----------

class FakeCtrl:
    def __init__(self, kind, cls="", text=None, value=None, name=""):
        self.ControlTypeName, self.ClassName, self.Name = kind, cls, name
        self.NativeWindowHandle = 0
        self._text, self._value = text, value
        self.BoundingRectangle = SimpleNamespace(left=0, top=0, right=100, bottom=20)

    def SetFocus(self):
        pass

    def GetTextPattern(self):
        if self._text is None:
            return None
        return SimpleNamespace(DocumentRange=SimpleNamespace(GetText=lambda n: self._text))

    def GetValuePattern(self):
        if self._value is None:
            raise RuntimeError("no ValuePattern")
        return SimpleNamespace(Value=self._value)


@pytest.fixture
def typing(monkeypatch, no_sleep):
    keys, clicks = [], []
    monkeypatch.setattr(win32, "ensure_target_focused", lambda: 1)
    monkeypatch.setattr(win32, "press_combo", keys.append)
    monkeypatch.setattr(win32, "click_at", lambda *a, **k: clicks.append(a))
    monkeypatch.setattr(win32, "paste_text", lambda text: True)
    return keys, clicks


@pytest.mark.parametrize("kind,cls,cleared", [
    ("EditControl", "", True),                 # a single-line field: replace its text
    ("ComboBoxControl", "", True),
    ("DocumentControl", "RichEditD2DPT", False),  # Notepad's editor: never wiped
    ("EditControl", "RICHEDIT50W", False),     # a multi-line rich edit
])
def test_type_into_clears_only_single_line_fields(typing, kind, cls, cleared):
    keys, _ = typing
    ctrl = FakeCtrl(kind, cls, text="hello", value="hello")
    snap = Snapshot("w", [Element(1, kind, "f", (0, 0, 100, 20), ctrl)])
    actions.type_into(snap, 1, "hello", None)
    assert ("ctrl+a" in keys) is cleared
    keys.clear()
    actions.type_into(snap, 1, "hello", True)
    assert "ctrl+a" in keys, "clear=True is explicit"


def test_type_into_rechecks_the_element(typing):
    class Gone(FakeCtrl):
        @property
        def BoundingRectangle(self):
            raise RuntimeError("element not available")

        @BoundingRectangle.setter
        def BoundingRectangle(self, v):
            pass

    snap = Snapshot("w", [Element(1, "EditControl", "f", (0, 0, 10, 10), Gone("EditControl"))])
    assert "gone" in actions.type_into(snap, 1, "x")
    assert "gone" in actions.click(snap, 1)


def test_click_uses_the_live_rect(typing, monkeypatch):
    _, clicks = typing
    monkeypatch.setattr(actions, "_on_screen", lambda x, y: True)
    ctrl = FakeCtrl("ButtonControl")
    ctrl.BoundingRectangle = SimpleNamespace(left=200, top=300, right=220, bottom=320)  # it moved
    snap = Snapshot("w", [Element(1, "ButtonControl", "Go", (0, 0, 10, 10), ctrl)])
    assert actions.click(snap, 1).startswith("clicked")
    assert clicks == [(210, 310)]


def test_omnibox_placeholder_is_not_a_failure(no_sleep):
    # ValuePattern first for Edit fields; the placeholder read-back is "couldn't read", not a warning
    ok = FakeCtrl("EditControl", text="Address and search bar", value="youtube.com", name="Address and search bar")
    assert "verified" in actions._verify(ok, "", "youtube.com", "typed")
    ph = FakeCtrl("EditControl", text="Address and search bar", value="Address and search bar",
                  name="Address and search bar")
    out = actions._verify(ph, "", "youtube.com", "typed")
    assert not out.startswith("warning") and "couldn't read" in out


def test_typing_fallback_is_one_at_a_time_and_cancellable(monkeypatch):
    sent = []
    monkeypatch.setattr(win32, "_send", lambda evs: sent.append(len(evs)))
    monkeypatch.setattr(win32.time, "sleep", lambda s: None)
    assert win32.type_slow("abc") == 3 and sent == [1] * 6
    stop = threading.Event()
    stop.set()
    assert win32.type_slow("abc", cancel=stop) == 0
    monkeypatch.setattr(win32, "paste_text", lambda t: False)
    monkeypatch.setattr(win32, "type_slow", lambda t, cancel=None: 2)
    assert actions._enter_text("abcd").startswith("cancelled after 2 of 4")


def test_type_text_error_is_neutral(monkeypatch):
    monkeypatch.setattr(win32, "ensure_target_focused", lambda: 1)
    monkeypatch.setattr(actions.uia, "focused_description", lambda: ("Button \"Jax\"", FakeCtrl("ButtonControl")))
    out = actions.type_text("hi")
    assert out.startswith("error: nothing typeable is focused") and "nothing was typed" in out
    assert "type_into" not in out and "click it first" not in out


# ---------- windows ----------

def _fake_windows(monkeypatch, windows, procs, minimized=(), topmost=(), fg=0, classes=None):
    monkeypatch.setattr(win32, "list_windows", lambda: list(windows))
    monkeypatch.setattr(win32, "process_name", lambda h: procs.get(h, ""))
    monkeypatch.setattr(win32, "is_minimized", lambda h: h in minimized)
    monkeypatch.setattr(win32, "is_topmost", lambda h: h in topmost)
    monkeypatch.setattr(win32, "is_cloaked", lambda h: False)
    monkeypatch.setattr(win32, "class_name", lambda h: (classes or {}).get(h, "Chrome_WidgetWin_1"))
    monkeypatch.setattr(win32, "_pid", lambda h: 999 if h == 99 else h + 1000)
    monkeypatch.setattr(win32.user32, "GetForegroundWindow", lambda: fg)


def test_find_window_prefers_the_app_over_a_mention(monkeypatch):
    windows = [(1, "Figma user management action columns — Claude"), (2, "Cars 91 - Figma")]
    _fake_windows(monkeypatch, windows, {1: "claude.exe", 2: "figma.exe"}, minimized={2})
    assert win32.find_window("Figma")[0] == 2
    assert win32.find_window("figma user management action columns — claude")[0] == 1


def test_find_running_needs_a_real_title_match(monkeypatch):
    windows = [(1, "Mailchimp — Google Chrome"), (2, "Settings - Google Chrome"), (3, "chrome.py - Visual Studio Code")]
    _fake_windows(monkeypatch, windows, {1: "chrome.exe", 2: "chrome.exe", 3: "code.exe"})
    assert actions.find_running("mailchimp") is None
    assert actions.find_running("settings") is None, "a browser tab isn't the Settings app"
    assert actions.find_running("chrome")[0] == 1


def test_target_window_skips_pets_but_not_the_desktop(monkeypatch):
    windows = [(1, "Jax"), (2, "Inbox - Google Chrome")]
    monkeypatch.setattr(win32.os, "getpid", lambda: 999)
    _fake_windows(monkeypatch, windows, {1: "jax.exe", 2: "chrome.exe"}, topmost={1}, fg=99)  # hallflame in front
    assert win32.target_window() == 2
    _fake_windows(monkeypatch, windows, {1: "jax.exe", 2: "chrome.exe"}, topmost={1}, fg=50, classes={50: "WorkerW"})
    assert win32.target_window() == 50 and win32.desktop_in_front(), "its icons can be read and clicked"


def test_blind_minimize_and_close_dont_cascade(monkeypatch):
    shown, closed = [], []
    target = iter([10, 11, 12])
    monkeypatch.setattr(actions, "_last_blind", None)
    monkeypatch.setattr(win32, "desktop_in_front", lambda: False)
    monkeypatch.setattr(win32, "target_window", lambda: next(target))
    monkeypatch.setattr(win32, "_title", lambda h: f"win{h}")
    monkeypatch.setattr(win32, "is_minimized", lambda h: False)
    monkeypatch.setattr(win32.user32, "ShowWindow", lambda h, s: shown.append(h))
    assert actions.window_state("minimize") == 'minimized "win10"'
    assert actions.window_state("minimize") == 'already minimized "win10"'
    assert shown == [10], "the retry must not minimize the next window"
    monkeypatch.setattr(win32, "close", closed.append)
    monkeypatch.setattr(win32, "wait_closed", lambda h: True)
    assert actions.close_window() == 'closed "win11"'
    assert actions.close_window().startswith("already closed") and closed == [11]
    monkeypatch.setattr(actions, "_last_blind", None)
    monkeypatch.setattr(win32, "desktop_in_front", lambda: True)
    assert actions.close_window().startswith("error: the desktop is in front")


# ---------- launching ----------

@pytest.fixture
def launcher(monkeypatch, no_sleep):
    launched = []
    monkeypatch.setattr(win32, "shell_open", lambda *a: launched.append(a) or 0)
    monkeypatch.setattr(win32, "focus", lambda h: True)
    monkeypatch.setattr(actions, "_launched", {})
    monkeypatch.setattr(startapps, "all_apps", lambda timeout=3.0: {
        "calculator": ("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
        "whatsapp": ("WhatsApp", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"),
        "microsoft teams": ("Microsoft Teams", "MSTeams_8wekyb3d8bbwe!MSTeams")})
    monkeypatch.setattr(actions, "_app_path", lambda exe: None)  # nothing on PATH / App Paths
    return launched


def test_open_app_unknown_app_is_an_error_not_a_launch(launcher, monkeypatch):
    _fake_windows(monkeypatch, [], {})
    out = actions.open_app("nosuchapp")
    assert out.startswith("error: no app called 'nosuchapp' is installed") and not launcher
    assert actions.open_app("notepad&calc").startswith("error") and not launcher


def test_open_app_launches_store_apps_by_aumid_and_sees_the_frame(launcher, monkeypatch):
    windows = []
    _fake_windows(monkeypatch, windows, {})
    # The Store frame was cloaked (so not listed) before the launch, and shows up after it.
    monkeypatch.setattr(win32, "shell_open", lambda *a: launcher.append(a) or windows.append((5, "WhatsApp")) or 0)
    assert actions.open_app("WhatsApp") == 'opened WhatsApp: new window "WhatsApp"'
    assert launcher == [("shell:AppsFolder\\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",)]
    assert actions._resolve_app("teams")[0] == "shell:AppsFolder\\MSTeams_8wekyb3d8bbwe!MSTeams"


def test_open_app_slow_start_warns_and_never_launches_twice(launcher, monkeypatch):
    _fake_windows(monkeypatch, [(1, "Notes - Notepad")], {1: "notepad.exe"}, fg=1)
    out = actions.open_app("calculator")
    assert out.startswith("warning: launched Calculator") and len(launcher) == 1
    assert actions.open_app("calculator").startswith("warning: Calculator is still starting")
    assert len(launcher) == 1


def test_open_app_unrelated_window_is_not_the_app(launcher, monkeypatch):
    windows = [(1, "Notes - Notepad")]
    _fake_windows(monkeypatch, windows, {1: "notepad.exe", 7: "toast.exe"}, fg=1)
    monkeypatch.setattr(win32, "shell_open", lambda *a: windows.append((7, "New message")) or 0)
    assert actions.open_app("calculator").startswith("warning")


def test_open_url_uses_the_browser_in_front_and_keeps_ampersands(launcher, monkeypatch):
    windows = [(1, "Inbox - Google Chrome"), (2, "Untitled - Work - Microsoft Edge")]
    titles = {1: "Inbox - Google Chrome"}
    _fake_windows(monkeypatch, windows, {1: "chrome.exe", 2: "msedge.exe"}, fg=1)
    monkeypatch.setattr(win32, "process_path", lambda h: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(win32, "_title", lambda h: titles[h])

    def opened(*a):
        launcher.append(a)
        titles[1] = "lofi - YouTube - Google Chrome"

    monkeypatch.setattr(win32, "shell_open", opened)
    url = "https://www.youtube.com/results?search_query=lofi&sp=CAI"
    assert actions.open_url(url) == f'opened {url} in Chrome: "lofi - YouTube - Google Chrome"'
    assert launcher == [(r"C:\Chrome\chrome.exe", f'"{url}"')]


def test_open_url_reports_loading_honestly(launcher, monkeypatch):
    _fake_windows(monkeypatch, [(2, "Untitled - Work - Microsoft Edge")], {2: "msedge.exe"}, fg=0)
    monkeypatch.setattr(win32, "process_path", lambda h: "")
    monkeypatch.setattr(win32, "_title", lambda h: "Untitled - Work - Microsoft Edge")
    out = actions.open_url("youtube.com")
    assert launcher == [("https://youtube.com",)]
    assert "still loading" in out and not out.startswith('opened https://youtube.com in Edge: "Untitled')
    assert actions.open_url("javascript:alert(1)").startswith("error")


# ---------- scroll / guide mode ----------

def test_scroll_claims_an_edge_only_at_the_edge(monkeypatch, no_sleep):
    monkeypatch.setattr(win32, "ensure_target_focused", lambda: 1)
    monkeypatch.setattr(win32, "glide_to", lambda *a: None)
    monkeypatch.setattr(win32, "wheel_at", lambda *a, **k: None)
    monkeypatch.setattr("hallflame.perception.screen.window_rect", lambda h: (0, 0, 100, 100))
    pos = {"v": 0.0}
    monkeypatch.setattr(actions, "_pattern_at", lambda x, y: SimpleNamespace(VerticalScrollPercent=pos["v"]))
    out = actions.scroll(None, "down")
    assert "bottom" not in out and "couldn't confirm" in out
    pos["v"] = 100.0
    assert actions.scroll(None, "down").startswith("no movement: already at the bottom")
    pos["v"] = -1  # NoScroll
    assert "check the screen" in actions.scroll(None, "down")


def test_guide_fingerprint_ignores_live_page_text(monkeypatch):
    clock = {"t": "0:41"}

    def capture(max_depth=25):
        return Snapshot("YouTube", [Element(1, "TextControl", clock["t"], (0, 0, 1, 1), None),
                                    Element(2, "SliderControl", "Seek", (0, 0, 1, 1), None, value=clock["t"]),
                                    Element(3, "EditControl", "Email", (0, 0, 1, 1), None, value=clock.get("e", ""))])

    monkeypatch.setattr(actions.uia, "capture", capture)
    before = actions._screen_fingerprint()
    clock["t"] = "0:42"
    assert actions._screen_fingerprint() == before
    clock["e"] = "me@example.com"
    assert actions._screen_fingerprint() != before, "typing into a field is a change"


# ---------- system tools ----------

def test_system_tools_contract():
    assert system.BY_NAME and len(system.BY_NAME) == len(system.SYSTEM_TOOLS)
    for t in system.SYSTEM_TOOLS:
        assert set(t) >= {"name", "description", "parameters", "required", "fn"}
        assert all(v in ("STRING", "INTEGER", "BOOLEAN") for v in t["parameters"].values())
        assert set(t["required"]) <= set(t["parameters"]) and callable(t["fn"])
    assert {n for n, t in system.BY_NAME.items() if t.get("risky")} == {"lock_pc", "sleep_pc"}
    assert not any(w in n for n in system.BY_NAME for w in ("shutdown", "restart"))


class FakeVolume:
    def __init__(self, level=0.46, muted=True):
        self.level, self.muted = level, muted

    def GetMasterVolumeLevelScalar(self):
        return self.level

    def SetMasterVolumeLevelScalar(self, v, ctx):
        self.level = v

    def GetMute(self):
        return self.muted

    def SetMute(self, m, ctx):
        self.muted = bool(m)


def test_volume_reports_real_values(monkeypatch):
    vol = FakeVolume()
    monkeypatch.setattr(system, "_endpoint", lambda: vol)
    monkeypatch.setattr(win32, "tap", lambda *a: pytest.fail("no keys when Core Audio works"))
    assert system.volume_get() == "volume 46%, muted"
    assert system.volume_set(40) == "volume 40%"
    assert system.volume_up() == "volume 50%" and system.volume_down(amount=70) == "volume 0%"
    assert system.volume_mute() == "muted (volume 0%, muted)"


def test_volume_falls_back_to_keys(monkeypatch):
    taps = []
    monkeypatch.setattr(system, "_endpoint", lambda: (_ for _ in ()).throw(OSError("no audio")))
    monkeypatch.setattr(win32, "tap", lambda vk, times=1: taps.append((vk, times)))
    assert "4 times" in system.volume_down(8) and taps == [(0xAE, 4)]
    assert system.media_next() == "sent next track to the media player" and taps[-1] == (0xB0, 1)


def test_settings_pages_and_folders(monkeypatch):
    opened = []
    monkeypatch.setattr(win32, "shell_open", lambda t, p="": opened.append(t) or 0)
    assert system.open_settings("Wi-Fi settings") == "opened Settings at the wifi page"
    assert system.open_settings("bluetooth") and system.open_folder("Downloads folder")
    assert opened == ["ms-settings:network-wifi", "ms-settings:bluetooth", "shell:Downloads"]
    assert system.open_settings("nuclear launch").startswith("error: no Settings page")


def test_startapps_lookup_is_exact_or_prefix_only():
    apps = {"microsoft teams": ("Microsoft Teams", "T"), "whatsapp beta": ("WhatsApp Beta", "W"),
            "mailchimp": ("Mailchimp", "M")}
    assert startapps.lookup("teams", apps=apps) == ("Microsoft Teams", "T")
    assert startapps.lookup("whatsapp", apps=apps) == ("WhatsApp Beta", "W")
    assert startapps.lookup("mail", apps=apps) is None


def test_open_chrome_without_profile_uses_last_used(tmp_path, monkeypatch):
    import json

    from hallflame.executor import chrome

    launched = []
    monkeypatch.setattr(chrome, "chrome_exe", lambda: tmp_path / "chrome.exe")
    monkeypatch.setattr(chrome.subprocess, "Popen", lambda args: launched.append(args))
    state = {"profile": {"last_used": "Profile 1", "info_cache": {
        "Default": {"name": "Personal"}, "Profile 1": {"name": "Roy", "user_name": "roy@example.com"}}}}
    (tmp_path / "Local State").write_text(json.dumps(state), encoding="utf-8")
    assert chrome.open_profile("", user_data=tmp_path) == 'opened Chrome as "Roy"'
    assert launched[-1][1] == "--profile-directory=Profile 1"
    (tmp_path / "Local State").write_text(json.dumps({"profile": {"info_cache": {}}}), encoding="utf-8")
    assert chrome.open_profile("", "https://a.com/?x=1&y=2", user_data=tmp_path) == \
        'opened Chrome as "Default" at https://a.com/?x=1&y=2'
    assert launched[-1][1:] == ["--profile-directory=Default", "https://a.com/?x=1&y=2"]
