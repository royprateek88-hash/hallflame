"""Tests for pill Presence states, private apps list, screen feed mute/pause, and eye toggle."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from hallflame.overlay.presence import HEAR_CHUNKS, HEAR_HOLD, WORD_REST, Presence
from hallflame.perception import private


# ---------------------------------------------------------------- presence state machine

def test_presence_priority_and_word_folding():
    p = Presence()
    assert p.state(10.0) == "listening"
    assert p.word(10.0) == "Listening"
    assert p.word(10.0 + WORD_REST + 0.1) == ""
    assert p.word(10.0 + WORD_REST + 0.1, hover=True) == "Listening"

    p.muted = True
    assert p.state(11.0) == "muted"
    assert p.word(11.0) == "Mic off"

    p.voice = "thinking"
    assert p.state(11.1) == "thinking"  # e.g. typed command while muted

    p.net = "offline"
    assert p.state(11.2) == "offline"   # network overrides muted/thinking
    p.net = "connecting"
    assert p.state(11.3) == "connecting"

    p.flash("error", now=12.0)
    assert p.state(12.1) == "error"
    p.flash("done", now=12.2)
    assert p.state(12.3) == "error", "done must not cover an error"

    p.task = True
    assert p.state(12.4) == "working"
    p.paused = True
    assert p.state(12.5) == "paused"
    p.approval = True
    assert p.state(12.6) == "approval"


def test_presence_hearing_debounce_and_hold():
    p = Presence()
    p.level(0.5, now=1.0)  # single spike (click/cough)
    assert p.state(1.0) == "listening"
    p.level(0.5, now=1.1)  # HEAR_CHUNKS = 2
    assert p.state(1.1) == "hearing"
    assert p.state(1.1 + HEAR_HOLD - 0.1) == "hearing"
    assert p.state(1.1 + HEAR_HOLD + 0.1) == "listening"


def test_presence_acting_busy_flag():
    p = Presence()
    assert not p.busy
    p.acting = True
    assert p.busy and p.state(1.0) == "working"
    p.acting = False
    assert not p.busy


# ---------------------------------------------------------------- private apps

def test_private_matching_and_scrub(monkeypatch):
    private.set_apps(["1Password", "keepassxc.exe", "HDFC Bank", " bad,name#1\n"])
    try:
        assert "bad name 1" in private.apps()
        assert private.matching("1Password.exe", "Vault") == "1Password"
        assert private.matching("chrome.exe", "Sign in - 1Password") == "1Password"
        assert private.matching("keepassxc.exe", "db.kdbx") == "keepassxc.exe"
        assert private.matching("keepassxc.exe.bak", "db") is None
        assert private.matching("chrome.exe", "HDFC Bank NetBanking") == "HDFC Bank"
        assert private.matching("notepad.exe", "notes.txt") is None
        assert private.matching("chrome.exe", "myhdfcbanking") is None

        scrubbed = private.scrub("Open: Secret Vault, Vault", ["Vault", "Secret Vault"])
        assert scrubbed == "Open: (private window), (private window)"
    finally:
        private.set_apps(())


def test_private_agent_refuses_look_tools(monkeypatch):
    from hallflame.agent.core import Agent

    private.set_apps(["1Password"])
    try:
        monkeypatch.setattr("hallflame.executor.win32.process_name", lambda _h: "1Password.exe")
        monkeypatch.setattr("hallflame.executor.win32._title", lambda _h: "Vault")
        monkeypatch.setattr("hallflame.agent.core._front_window", lambda: 123)

        async def deny(_r):
            return False

        agent = Agent(deny, lambda _s: None)
        res = asyncio.run(agent.call("type_text", {"text": "secret"}))
        assert res == private.REFUSED
    finally:
        private.set_apps(())


def test_private_uia_and_screen_capture(monkeypatch):
    from PIL import Image

    from hallflame.perception import screen, uia

    private.set_apps(["SecretApp"])
    try:
        monkeypatch.setattr("hallflame.executor.win32.process_name", lambda h: "SecretApp.exe" if h == 10 else "notepad.exe")
        monkeypatch.setattr("hallflame.executor.win32._title", lambda h: "SecretApp" if h == 10 else "Notes")
        monkeypatch.setattr(screen, "make_dpi_aware", lambda: None)
        monkeypatch.setattr(screen, "window_rect", lambda h: (0, 0, 100, 100) if h == 20 else (10, 10, 50, 50))
        monkeypatch.setattr("hallflame.executor.win32.windows_above", lambda _h: [10])
        monkeypatch.setattr(screen, "grab", lambda *_a: Image.new("RGB", (100, 100), (255, 255, 255)))

        assert uia.capture(hwnd=10).window_title == private.TITLE
        assert screen.capture(10) is None
        shot = screen.capture(20)
        assert shot is not None
        import io

        img = Image.open(io.BytesIO(shot.jpeg))
        assert img.getpixel((25, 25))[0] < 10, "private window above must be blacked out"
        assert img.getpixel((80, 80))[0] > 240, "uncovered area stays intact"
    finally:
        private.set_apps(())


# ---------------------------------------------------------------- screen feed pause on mute

def test_screenfeed_pauses_when_muted_and_clears_state():
    from hallflame.voice.screenfeed import ScreenFeed

    agent = SimpleNamespace(task_running=False, acting=threading.Event(), last_snapshot=None)
    muted = {"on": False}
    feed = ScreenFeed(agent, enabled=True)
    feed.muted = lambda: muted["on"]
    assert feed.sharing is True
    assert not feed._hands_off()

    muted["on"] = True
    assert feed.sharing is False
    assert feed._hands_off()
    assert asyncio.run(feed.look_now()) == ""

    muted["on"] = False
    feed.enabled = False
    assert feed.sharing is False
    assert feed._hands_off()


# ---------------------------------------------------------------- assistant instant busy callback

def test_assistant_shown_instant_reports_busy_and_outcome(tmp_path):
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Store

    events = []

    class FakeAgent:
        def __init__(self):
            self.task_running = False
            self.task_text = ""
            self.cancel = threading.Event()
            self.stopped = threading.Event()
            self.acting = threading.Event()
            self.last_snapshot = None

        async def call(self, name, args):
            return "error: nope" if name == "open_app" and args.get("name") == "bad" else "done"

        def user_stop(self):
            self.cancel.set()

    class DummyBackend:
        pass

    async def go():
        assistant = Assistant(FakeAgent(), Planner(FakeAgent(), DummyBackend()), Store(tmp_path))
        assistant.on_busy = lambda on, outcome: events.append((on, outcome))
        await assistant.handle("press_keys", {"keys": "ctrl+c"}, lambda _t: asyncio.sleep(0))
        assert events[0] == (True, "") and events[-1] == (False, "done")
        events.clear()
        await assistant.handle("open_app", {"name": "bad"}, lambda _t: asyncio.sleep(0))
        assert events[0] == (True, "") and events[-1] == (False, "error")

    asyncio.run(go())


# ---------------------------------------------------------------- overlay eye, acting, paused

def test_overlay_eye_acting_and_paused():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from hallflame.overlay.window import Overlay

    QApplication.instance() or QApplication(sys.argv)
    shared = []

    class DummyPrivate:
        def names(self):
            return ("1Password", "keepassxc.exe")

        def front(self):
            return ("notepad.exe", "Notepad")

        def toggle(self, _name):
            pass

    o = Overlay(on_text=lambda _t: None, on_stop=lambda: None, on_mute=lambda _m: None,
                on_share=shared.append, private=DummyPrivate())
    o.eye.toggle()
    assert shared == [False] and not o.eye.isHidden()
    o.eye.toggle()
    assert shared == [False, True]

    o.acting_changed.emit(True, "")
    assert o.presence.busy and o.orb.state == "working"
    o.paused_changed.emit(True)
    assert o.orb.state == "paused"
    o.paused_changed.emit(False)
    assert o.orb.state == "working"
    o.acting_changed.emit(False, "done")
    assert not o.presence.busy and o.orb.state == "done"
