"""Fixes that cross module borders: whose words the hard rules read, and what dispatch passes on."""

import threading

from hallflame.agent import core
from hallflame.agent.assistant import rule_text
from hallflame.safety.intent import blocked


def test_latest_words_decide_save():
    save = ("hotkey", {"keys": "ctrl+s"})
    assert blocked("type hi, don't save it", *save)
    assert blocked("don't save it\nok, now save it", *save) is None
    assert blocked("save it\nno wait, don't save it", *save)
    assert blocked("write a note / write a note but don't save it", *save), "same line: don't wins"
    assert blocked("don't save it\nscroll down", *save), "unrelated words don't lift a don't"


def test_latest_words_decide_close():
    close = ("close_window", {})
    assert blocked(rule_text("close this\nminimize this window", ""), *close), "an older 'close' ended"
    assert blocked("Close Notepad and Calculator\nalso minimize Chrome", *close) is None, "one task: both count"
    assert blocked("minimize this\nnow close it", *close) is None
    assert blocked("isko band karo\nband mat karo", *close)
    assert blocked("close this window\nclose this tab", *close), "a tab isn't the window"


def test_dispatch_passes_cancel_and_repeat(monkeypatch):
    seen = {}
    monkeypatch.setattr(core.actions, "type_text", lambda t, force=False, cancel=None: seen.update(cancel=cancel) or "ok")
    monkeypatch.setattr(core.actions, "hotkey", lambda k, times=1: seen.update(times=times) or "ok")
    stop = threading.Event()
    core._dispatch("type_text", {"text": "x"}, None, None, stop)
    core._dispatch("hotkey", {"keys": "tab", "times": 3}, None, None)
    assert seen == {"cancel": stop, "times": 3}
    core._dispatch("hotkey", {"keys": "tab"}, None, None)
    assert seen["times"] == 1
