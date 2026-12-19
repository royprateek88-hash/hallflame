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
    assert set(names) == {"look", "click", "type_text", "hotkey", "scroll", "open_app", "wait"}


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
