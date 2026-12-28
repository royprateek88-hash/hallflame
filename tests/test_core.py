import asyncio
import inspect
import json

import pytest

from hallflame.agent.core import Agent
from hallflame.perception.uia import Element, Snapshot
from hallflame.safety.gate import needs_approval


def test_gate_flags_risky_actions():
    assert needs_approval("click", {}, "Send") == 'click "Send"'
    assert needs_approval("click", {}, "Delete file")
    assert needs_approval("click", {}, "Open") is None
    assert needs_approval("click_at", {"label": "Send button"}, "Send button")
    assert needs_approval("type_text", {"text": "x"}, "Password") == "type into a password field"
    assert needs_approval("type_into", {}, "Password")
    assert needs_approval("hotkey", {"keys": "Shift+Delete"}) == "press Shift+Delete"
    assert needs_approval("hotkey", {"keys": "ctrl+s"}) is None
    assert needs_approval("open_app", {"name": "powershell"}) == "open a command shell (powershell)"
    assert needs_approval("open_app", {"name": "cmd"})
    assert needs_approval("open_app", {"name": "notepad"}) is None
    assert needs_approval("type_text", {"text": "dir"}, "", "Windows PowerShell")
    assert needs_approval("type_into", {"text": "x"}, "Search", "Notepad") is None


def test_tool_names_unique_and_dispatchable():
    from hallflame.agent import core
    from hallflame.agent.tools import PLANNER_DECLARATIONS, SYSTEM_NAMES, VOICE_DECLARATIONS

    names = [d["name"] for d in PLANNER_DECLARATIONS]
    assert len(names) == len(set(names))
    assert {d["name"] for d in VOICE_DECLARATIONS} == {
        "do_task", "add_to_task", "stop_task", "save_workflow", "run_workflow", "list_workflows",
        "learn_skill", "get_skill", "list_skills", "forget_skill", "remember", "recall", "forget_memory", "research",
        "set_reminder", "list_reminders", "answer_reminder", "cancel_reminder",
        "open_app", "close_window", "window_state", "switch_to", "click_mark", "click_on", "type_in", "type_here",
        "press_keys", "scroll", "open_chrome", "open_url", *SYSTEM_NAMES}
    src = inspect.getsource(core._dispatch)
    for n in names:
        if n not in ("done", "ask_user", *SYSTEM_NAMES) and n not in core.GUIDE_TOOLS:  # system: by table
            assert f'"{n}"' in src, f"{n} not dispatched"


def test_snapshot_text():
    snap = Snapshot("Notepad", [Element(1, "ButtonControl", "Save", (0, 0, 10, 10), None),
                                Element(2, "EditControl", "Name", (0, 0, 10, 10), None, "Bob", ["FOCUSED"])],
                    focused='Edit "Name" (text field)')
    assert snap.to_text().splitlines() == [
        "Window: Notepad", 'Keyboard focus: Edit "Name" (text field)',
        '[1] Button "Save"', '[2] Edit "Name" value="Bob" (FOCUSED)']


def _agent(approve: bool):
    async def ask(_reason):
        return approve
    return Agent(ask, lambda _s: None)


def test_denied_click_is_not_executed():
    agent = _agent(approve=False)
    agent._snapshot = Snapshot("Mail", [Element(1, "ButtonControl", "Send", (0, 0, 1, 1), None)])
    result = asyncio.run(agent.call("click", {"element_id": 1}))
    assert result.startswith("denied")


def test_cancel_and_stop_block_actions():
    agent = _agent(approve=True)
    agent.cancel.set()
    assert asyncio.run(agent.call("hotkey", {"keys": "ctrl+s"})).startswith("cancelled")
    agent.stopped.set()
    assert asyncio.run(agent.call("hotkey", {"keys": "ctrl+s"})).startswith("stopped")


def test_parse_combo():
    from hallflame.executor.win32 import parse_combo

    assert parse_combo("alt+f4") == [0x12, 0x73]
    assert parse_combo("Ctrl + Shift + T") == [0x11, 0x10, ord("T")]
    assert parse_combo("enter") == [0x0D]
    with pytest.raises(ValueError):
        parse_combo("ctrl+banana")


def test_chrome_profiles(tmp_path):
    from hallflame.executor import chrome

    (tmp_path / "Local State").write_text(json.dumps({"profile": {"info_cache": {
        "Default": {"name": "Personal", "user_name": "me@example.com"},
        "Profile 1": {"name": "Work", "user_name": "me@work.example"}}}}), encoding="utf-8")
    ps = chrome.profiles(tmp_path)
    assert chrome.match_profile("work", ps)["dir"] == "Profile 1"
    assert chrome.match_profile("me@example.com", ps)["dir"] == "Default"
    assert chrome.match_profile("pers", ps)["dir"] == "Default"
    assert chrome.match_profile("nobody", ps) is None


def test_voice_prompt():
    from hallflame.agent.tools import system_prompt

    assert "word for word" in system_prompt()
    assert "say NOTHING" in system_prompt(), "default: no confirmation after tasks"
    assert "as little as possible" in system_prompt("brief")
    assert system_prompt("nonsense") == system_prompt("silent")


def test_takeover_only_real_moves_during_task():
    from hallflame.safety.takeover import TakeoverWatcher

    fired, running = [], [False]
    w = TakeoverWatcher(fired.append, lambda: running[0], lambda: False)
    w.handle_move(0, 0, False); w.handle_move(100, 100, False)
    assert not fired, "no task running: moving the mouse must not stop anything"
    running[0] = True
    w.handle_move(0, 0, True); w.handle_move(500, 500, True)
    assert not fired, "injected (agent) moves are ignored"
    w.handle_move(0, 0, False); w.handle_move(5, 5, False)
    assert not fired, "tiny jitter ignored"
    w.handle_move(60, 60, False)
    assert fired == ["you moved the mouse"]


def test_user_mouse_pauses_then_resumes():
    from hallflame.safety.takeover import TakeoverWatcher

    events = []
    w = TakeoverWatcher(events.append, lambda: True, lambda: False,
                        on_pause=lambda: events.append("pause"), on_resume=lambda: events.append("resume"))
    w.handle_move(0, 0, False)
    w.handle_move(80, 80, False)
    assert events == ["pause"]
    w.check_resume(now=w._last_user_move + 0.5)
    assert events == ["pause"], "still moving / just stopped: stay paused"
    w.check_resume(now=w._last_user_move + 2.0)
    assert events == ["pause", "resume"]

def test_stuck_fingerprint_and_history_trim():
    from hallflame.agent.backends import Turn
    from hallflame.agent.planner import _fingerprint, _shrink

    assert _fingerprint("scroll", {"direction": "down"}, "A") == _fingerprint("scroll", {"direction": "down"}, "A")
    assert _fingerprint("scroll", {"direction": "down"}, "A") != _fingerprint("scroll", {"direction": "down"}, "B")
    hist = [Turn("user", text=f"TASK: t\nCurrent state (step {i}):\nWindow: W{i}", image=b"x") for i in range(4)]
    _shrink(hist)
    assert [t.image is not None for t in hist] == [False, False, False, True]
    assert hist[0].text == "[older state: Window: W0]"
    assert hist[3].text.startswith("TASK")


def test_single_esc_hushes_double_esc_cancels():
    from hallflame.safety.takeover import TakeoverWatcher

    fired, hushed = [], []
    w = TakeoverWatcher(fired.append, lambda: True, lambda: False, on_esc=lambda: hushed.append(1))
    w.handle_esc()
    assert hushed == [1] and not fired
    w.handle_esc()
    assert fired == ["you pressed Esc twice"]
    w.handle_esc(injected=True)
    assert len(hushed) == 2, "hallflame's own key presses are ignored"


def test_chat_is_not_a_screen_task():
    from hallflame.agent.assistant import is_chat_only

    for chat in ("chat with user", "Chat with the user.", "talk to me", "respond to the user", "say hi", "greet"):
        assert is_chat_only(chat), chat
    for work in ("open notepad and chat about cats", "reply to the last email", "type hello in chat",
                 "talk to Asha on WhatsApp", "respond to the Teams message"):
        assert not is_chat_only(work), work
