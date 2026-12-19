import asyncio

from hallflame.agent.core import Agent
from hallflame.agent.tools import DECLARATIONS
from hallflame.perception.uia import Element, Snapshot
from hallflame.safety.gate import needs_approval


def test_gate_flags_risky_clicks():
    assert needs_approval("click", {}, "Send") == 'click "Send"'
    assert needs_approval("click", {}, "Delete file")
    assert needs_approval("click", {}, "Open") is None
    assert needs_approval("type_text", {"text": "x"}, "Password") == "type into a password field"
    assert needs_approval("hotkey", {"keys": "Shift+Delete"}) == "press Shift+Delete"
    assert needs_approval("hotkey", {"keys": "ctrl+s"}) is None


def test_tool_names_unique_and_dispatchable():
    names = [d["name"] for d in DECLARATIONS]
    assert len(names) == len(set(names))
    assert set(names) == {"look", "click", "type_text", "hotkey", "scroll", "open_app", "wait",
                          "list_windows", "focus_window", "close_window", "chrome_profiles", "open_chrome"}
    import inspect
    from hallflame.agent import core
    src = inspect.getsource(core._dispatch)
    for n in names:
        if n != "look":
            assert f'"{n}"' in src, f"{n} not dispatched"


def test_snapshot_text():
    snap = Snapshot("Notepad", [Element(1, "ButtonControl", "Save", (0, 0, 10, 10), None)])
    assert snap.to_text() == 'Window: Notepad\n[1] Button "Save"'


def _agent(approve: bool):
    async def ask(_reason):
        return approve
    return Agent(ask, lambda _s: None)


def test_denied_click_is_not_executed():
    agent = _agent(approve=False)
    clicked = []

    class Ctrl:
        def Click(self, **_):
            clicked.append(True)

    agent._snapshot = Snapshot("Mail", [Element(1, "ButtonControl", "Send", (0, 0, 1, 1), Ctrl())])
    result = asyncio.run(agent.call("click", {"element_id": 1}))
    assert result.startswith("denied")
    assert not clicked


def test_paused_and_stopped_block_actions():
    agent = _agent(approve=True)
    agent.paused.set()
    assert asyncio.run(agent.call("hotkey", {"keys": "ctrl+s"})).startswith("paused")
    agent.stopped.set()
    assert asyncio.run(agent.call("hotkey", {"keys": "ctrl+s"})).startswith("stopped")


def test_parse_combo():
    from hallflame.executor.win32 import parse_combo
    assert parse_combo("alt+f4") == [0x12, 0x73]
    assert parse_combo("Ctrl + Shift + T") == [0x11, 0x10, ord("T")]
    assert parse_combo("enter") == [0x0D]
    import pytest
    with pytest.raises(ValueError):
        parse_combo("ctrl+banana")


def test_chrome_profiles(tmp_path):
    import json
    from hallflame.executor import chrome
    (tmp_path / "Local State").write_text(json.dumps({"profile": {"info_cache": {
        "Default": {"name": "Personal", "user_name": "me@example.com"},
        "Profile 1": {"name": "Work", "user_name": "me@work.example"}}}}), encoding="utf-8")
    ps = chrome.profiles(tmp_path)
    assert chrome.match_profile("work", ps)["dir"] == "Profile 1"
    assert chrome.match_profile("me@example.com", ps)["dir"] == "Default"
    assert chrome.match_profile("pers", ps)["dir"] == "Default"
    assert chrome.match_profile("nobody", ps) is None


def test_prompt_talk_levels():
    from hallflame.agent.tools import system_prompt
    assert "EXACT words" in system_prompt()
    assert "as little as possible" in system_prompt("brief")
    assert system_prompt("nonsense") == system_prompt("brief")
