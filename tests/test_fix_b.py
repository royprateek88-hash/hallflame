"""Group B fixes: agent core (approval/pause/wait/observe reuse), planner timings, workflows, Gemini backend."""

import asyncio
import sys
import time
from types import SimpleNamespace

import pytest

from hallflame.agent import core
from hallflame.agent.core import Agent, Observation
from hallflame.perception.uia import Element, Snapshot


def run(coro):
    return asyncio.run(coro)


class Ctrl:
    """Stands in for a live uiautomation control."""

    def __init__(self, kind, name, offscreen=False):
        self.ControlTypeName, self.Name, self.IsOffscreen = kind, name, offscreen


def _agent(ask=None):
    async def approve(_reason):
        return True
    agent = Agent(ask or approve, lambda _s: None)

    async def direct(fn, *args):  # no COM worker thread in unit tests
        return fn(*args)
    agent._run = direct
    return agent


@pytest.fixture
def dispatched(monkeypatch):
    calls = []

    def fake(name, args, snapshot, shot, cancel=None):
        calls.append((name, dict(args), snapshot))
        return f"ok {name}"
    monkeypatch.setattr(core, "_dispatch", fake)
    return calls


# ------------------------------------------------------------------ approval (agent-speed#1, perception#3)

def test_stop_during_approval_wins_over_a_late_allow(dispatched):
    async def ask(_reason):
        agent.cancel.set()  # the user said "stop" while the card was up...
        return True         # ...then clicked Allow on the leftover card
    agent = _agent(ask)
    agent._snapshot = Snapshot("Mail", [Element(1, "ButtonControl", "Send", (0, 0, 1, 1), Ctrl("ButtonControl", "Send"))])
    assert run(agent.call("click", {"element_id": 1})).startswith("cancelled")
    assert dispatched == []


def test_approved_click_uses_the_snapshot_it_was_approved_on(dispatched):
    send = Element(1, "ButtonControl", "Send", (0, 0, 1, 1), Ctrl("ButtonControl", "Send"))
    approved_on = Snapshot("Mail", [send])

    async def ask(_reason):  # the screen feed re-reads (and renumbers) while the user decides
        agent._snapshot = Snapshot("Mail", [Element(1, "ButtonControl", "Delete all", (0, 0, 1, 1), None)])
        return True
    agent = _agent(ask)
    agent._snapshot = approved_on
    assert run(agent.call("click", {"element_id": 1})) == "ok click"
    assert dispatched[0][2] is approved_on


def test_approved_element_that_changed_is_not_clicked(dispatched):
    ctrl = Ctrl("ButtonControl", "Send")

    async def ask(_reason):
        ctrl.Name = "Delete all"  # the same control now means something else
        return True
    agent = _agent(ask)
    agent._snapshot = Snapshot("Mail", [Element(1, "ButtonControl", "Send", (0, 0, 1, 1), ctrl)])
    assert "changed or disappeared" in run(agent.call("click", {"element_id": 1}))
    assert dispatched == []


# ------------------------------------------------------------------ pause (agent-speed#8, system-tasks#15)

def test_pause_never_falls_through_into_acting(dispatched, monkeypatch):
    monkeypatch.setattr(core, "PAUSE_LIMIT", 0.2)
    agent = _agent()
    agent.paused.set()
    assert run(agent.call("hotkey", {"keys": "ctrl+c"})).startswith("paused")
    assert dispatched == []
    assert agent.paused_seconds >= 0.2


def test_planner_act_time_excludes_the_pause():
    from test_brain import FakeAgent, ScriptedBackend

    from hallflame.agent.planner import Planner

    class PausingAgent(FakeAgent):
        paused_seconds = 0.0

        async def call(self, name, args):
            await asyncio.sleep(0.3)  # "held for the user's mouse"
            self.paused_seconds += 0.3
            return await super().call(name, args)

    p = Planner(PausingAgent(), ScriptedBackend([("hotkey", {"keys": "a"}), ("done", {"summary": "ok"})]))
    run(p.run("press a"))
    assert p.timings[0][2] < 0.2


def test_planner_turns_a_tool_crash_into_an_error_result():
    from test_brain import FakeAgent, ScriptedBackend

    from hallflame.agent.planner import Planner

    class Crashy(FakeAgent):
        async def call(self, name, args):
            raise TypeError("boom")

    backend = ScriptedBackend([("click", {"element_id": None}), ("done", {"summary": "ok"})])
    assert run(Planner(Crashy(), backend).run("x")).startswith("done")
    assert backend.seen[1][-1].tool_results[0][1].startswith("error: TypeError")


# ------------------------------------------------------------------ wait / bad args (agent-speed#7, #9)

def test_wait_is_cancellable_and_off_the_worker(dispatched):
    agent = _agent()

    async def go():
        async def stop_soon():
            await asyncio.sleep(0.2)
            agent.cancel.set()
        asyncio.ensure_future(stop_soon())
        t0 = time.monotonic()
        result = await agent.call("wait", {"seconds": 8})
        return result, time.monotonic() - t0
    result, took = run(go())
    assert result.startswith("cancelled") and took < 1
    agent.cancel.clear()
    assert run(agent.call("wait", {"seconds": 0})) == "waited 0.0s"  # the planner's screenshot request
    assert dispatched == []


def test_wait_for_user_sees_cancel_between_readings(monkeypatch):
    agent = _agent()
    monkeypatch.setattr(core.actions, "_screen_fingerprint", lambda: "same", raising=False)
    agent.mode = "guide"

    async def go():
        asyncio.get_running_loop().call_later(0.2, agent.cancel.set)
        return await agent.call("wait_for_user", {"seconds": 60})
    assert run(go()).startswith("cancelled")


def test_null_or_garbage_arguments_become_an_error_result(dispatched):
    agent = _agent()
    agent._snapshot = Snapshot("App", [Element(1, "ButtonControl", "OK", (0, 0, 1, 1), None)])
    assert run(agent.call("click", {"element_id": None})).startswith("error: bad arguments for click")
    assert run(agent.call("wait", {"seconds": "soon"})).startswith("error: bad arguments for wait")
    assert dispatched == []


# ------------------------------------------------------------------ _dispatch contracts 1-3

def test_dispatch_contracts(monkeypatch):
    seen = {}
    monkeypatch.setattr(core.actions, "type_into", lambda snap, eid, text, clear=None, cancel=None: seen.setdefault("clear", clear) or "t")
    monkeypatch.setattr(core.actions, "open_url", lambda url: f"opened {url}", raising=False)
    core._dispatch("type_into", {"element_id": 1, "text": "x"}, None, None)
    assert seen["clear"] is None, "no clear argument: let type_into decide"
    seen.clear()
    core._dispatch("type_into", {"element_id": 1, "text": "x", "clear": False}, None, None)
    assert seen["clear"] is False
    assert core._dispatch("open_url", {"url": "https://a.com"}, None, None) == "opened https://a.com"

    import hallflame.executor as executor

    fake = SimpleNamespace(BY_NAME={"set_volume": {"name": "set_volume", "parameters": {"level": "INTEGER"},
                                                   "required": ["level"], "fn": lambda level: f"volume {level}"}})
    monkeypatch.setitem(sys.modules, "hallflame.executor.system", fake)
    monkeypatch.setattr(executor, "system", fake, raising=False)
    assert core._dispatch("set_volume", {"level": 30, "said": "x"}, None, None) == "volume 30"
    assert core._dispatch("nope", {}, None, None).startswith("error: unknown tool")


# ------------------------------------------------------------------ find_named (voice-behaviour#3)

def test_page_document_is_not_a_text_field():
    page = Element(1, "DocumentControl", "Jax", (0, 0, 1, 1), None, "http://tauri.localhost/")
    assert core.find_named(Snapshot("Jax", [page]), "", text_field=True) is None
    assert core.find_named(Snapshot("Jax", [page]), "box", text_field=True) is None
    editor = Element(2, "DocumentControl", "Text editor", (0, 0, 1, 1), None, "hello")
    assert core.find_named(Snapshot("Notepad", [editor]), "", text_field=True) is editor
    search = Element(3, "EditControl", "", (0, 0, 1, 1), None)
    assert core.find_named(Snapshot("Page", [page, search]), "search box", text_field=True) is search


# ------------------------------------------------------------------ observe reuse (agent-speed#3)

def _fake_screen(monkeypatch, delay=0.0):
    captures = []
    snap = Snapshot("App", [Element(i, "ButtonControl", f"b{i}", (0, 0, 1, 1), None) for i in range(1, 12)], hwnd=7)

    def capture(*_a, **_k):
        captures.append(1)
        if delay:
            time.sleep(delay)
        return snap
    monkeypatch.setattr(core.uia, "capture", capture)
    monkeypatch.setattr(core.screen, "capture", lambda hwnd: SimpleNamespace(jpeg=b"jpg"))
    monkeypatch.setattr(core.actions, "list_windows", lambda: "- App")
    from hallflame.executor import win32
    monkeypatch.setattr(win32, "target_window", lambda: 7)
    return captures


def test_first_look_reuses_a_fresh_reading(monkeypatch):
    captures = _fake_screen(monkeypatch)
    agent = _agent()
    first = run(agent.observe(with_screenshot=True))
    again = run(agent.observe())  # e.g. planner step 1 right after the screen feed looked
    assert again is first and len(captures) == 1
    run(agent.observe(step=2))  # later steps always follow an action: always read again
    assert len(captures) == 2
    agent.last_action_end = time.monotonic()
    run(agent.observe(with_screenshot=False))
    assert len(captures) == 3, "an action happened since: read again"


def test_concurrent_looks_share_one_capture(monkeypatch):
    captures = _fake_screen(monkeypatch, delay=0.1)
    agent = _agent()

    async def threaded(fn, *args):
        return await asyncio.to_thread(fn, *args)
    agent._run = threaded

    async def go():
        return await asyncio.gather(agent.observe(with_screenshot=True), agent.observe(with_screenshot=False))
    a, b = run(go())
    assert a is b and len(captures) == 1


def test_screenshot_after_navigation():
    agent = Agent(lambda _r: None, lambda _s: None, speed="fast")
    rich = Snapshot("App", [Element(i, "ButtonControl", f"b{i}", (0, 0, 1, 1), None) for i in range(1, 20)])
    assert agent._wants_screenshot(rich, step=2, hint='opened notepad: new window "Untitled - Notepad"')
    assert agent._wants_screenshot(rich, step=2, hint='focused "Inbox - Outlook"')
    assert agent._wants_screenshot(rich, step=2, hint='clicked [4] Hyperlink "Docs"')
    assert not agent._wants_screenshot(rich, step=2, hint='clicked [4] Button "Bold"')


def test_background_search_skips_hidden_windows(monkeypatch):
    from hallflame.executor import win32

    probed = []
    monkeypatch.setattr(win32, "list_windows", lambda: [(1, "Front"), (2, "Minimized"), (3, "Back")])
    monkeypatch.setattr(core, "_hidden", lambda hwnd: hwnd == 2)
    monkeypatch.setattr(core.uia, "capture", lambda depth, hwnd: probed.append(hwnd) or Snapshot("x", [], hwnd=hwnd))
    agent = _agent()
    agent._snapshot = Snapshot("Front", [], hwnd=1)
    assert run(agent._find_in_other_windows("Save", text_field=False)) is None
    assert probed == [3]


# ------------------------------------------------------------------ workflows (agent-speed#6)

def test_routines_skip_blocked_steps_and_replay_under_their_own_request():
    from test_brain import FakeAgent

    from hallflame.agent.workflows import Recorder, Step, Workflow, replay

    agent = FakeAgent()
    rec = Recorder(agent)
    rec.start("minimize notepad")
    rec.record("close_window", {}, "blocked: the user didn't ask to close anything")
    rec.record("type_into", {"text": "x"}, "warning: the field shows something else")
    rec.record("window_state", {"action": "minimize"}, 'minimized "Notepad"')
    rec.finish(True)
    assert [s.tool for s in rec.last_success.steps] == ["type_into", "window_state"], "a warning did run"

    agent.task_text = "close chrome"  # the last instant command
    agent.results["close_window"] = "blocked: the user didn't ask to close anything"
    old = Workflow("tidy", "minimize notepad", [Step("close_window", {}), Step("window_state", {"action": "minimize"})])
    seen = []
    orig = agent.call

    async def call(name, args):
        seen.append(agent.task_text)
        return await orig(name, args)
    agent.call = call
    ok, report = run(replay(agent, old, settle=0))
    assert not ok and "blocked" in report, "a blocked step hands over to the planner"
    assert seen == ["minimize notepad"]


# ------------------------------------------------------------------ Gemini backend (agent-speed#5)

def _gemini(behaviour):
    from google.genai import types

    from hallflame.agent import backends

    b = backends.GeminiBackend.__new__(backends.GeminiBackend)
    b.types, b.models, b._cooldown, b.config, b.name = types, ["a", "b"], {}, None, "gemini:a"
    b._slow = {}
    calls, cancelled = [], []

    async def generate_content(model, contents, config):
        calls.append(model)
        try:
            return await behaviour(model)
        except asyncio.CancelledError:
            cancelled.append(model)
            raise
    b.client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    return b, calls, cancelled


def _ok():
    from google.genai import types

    part = types.Part(function_call=types.FunctionCall(name="done", args={"summary": "ok"}))
    return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))])


def test_a_model_that_timed_out_is_not_retried(monkeypatch):
    from google.genai import errors

    from hallflame.agent import backends
    monkeypatch.setattr(backends, "REQUEST_TIMEOUT", 0.05)
    monkeypatch.setattr(backends, "BUSY_RETRY_WAITS", ())

    async def behaviour(model):
        if model == "a":
            raise errors.APIError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})
        await asyncio.sleep(10)
    b, calls, _ = _gemini(behaviour)
    with pytest.raises(RuntimeError, match="busy"):
        run(b.next_actions([]))
    assert calls == ["a", "b"], "b hung: no second full timeout on it"


def test_a_slow_model_is_hedged(monkeypatch):
    from hallflame.agent import backends
    monkeypatch.setattr(backends, "HEDGE_AFTER", 0.05)

    async def behaviour(model):
        if model == "a":
            await asyncio.sleep(10)
        return _ok()
    b, calls, cancelled = _gemini(behaviour)
    t0 = time.monotonic()
    turn = run(b.next_actions([]))
    assert turn.tool_calls[0].name == "done" and time.monotonic() - t0 < 5  # waiting for the slow model would take 10 s
    assert calls == ["a", "b"] and cancelled == ["a"]


def test_next_actions_has_a_total_cap(monkeypatch):
    from hallflame.agent import backends
    monkeypatch.setattr(backends, "REQUEST_TIMEOUT", 0.05)
    monkeypatch.setattr(backends, "TOTAL_TIMEOUT", 0.3)
    monkeypatch.setattr(backends, "BUSY_RETRY_WAITS", (1.0, 4.0))

    async def behaviour(_model):
        await asyncio.sleep(10)
    b, _calls, _ = _gemini(behaviour)
    t0 = time.monotonic()
    with pytest.raises(RuntimeError):
        run(b.next_actions([]))
    assert time.monotonic() - t0 < 1
