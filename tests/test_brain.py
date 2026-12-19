"""Planner, assistant, workflows, backends and echo guard — no desktop or network needed."""

import asyncio
import time

import pytest

from hallflame.agent.backends import ToolCall, Turn, json_schema
from hallflame.agent.workflows import Recorder, Step, Store, Workflow, replay, resolve
from hallflame.perception.uia import Element, Snapshot


# ------------------------------------------------------------------ fakes

class FakeAgent:
    """Stands in for agent.core.Agent: scripted screen states, records calls."""

    def __init__(self, screens=None, results=None):
        import threading

        self.screens = list(screens or ["Window: App"])
        self.results = dict(results or {})
        self.calls: list[tuple[str, dict]] = []
        self.statuses: list[str] = []
        self.cancel = threading.Event()
        self.paused = threading.Event()
        self.stopped = threading.Event()
        self.task_running = False
        self.mode = "do"
        self.extra_instructions: list[str] = []
        self.drawn = []
        self._snapshot = None
        self.observe_hints = []

    @property
    def last_snapshot(self):
        return self._snapshot

    def status(self, t):
        self.statuses.append(t)

    def add_instruction(self, t):
        self.extra_instructions.append(t)

    def take_instructions(self):
        out, self.extra_instructions = self.extra_instructions, []
        return out

    def clear_drawings(self):
        self.drawn = []

    def blocked(self):
        if self.cancel.is_set():
            return "cancelled: stop"
        return None

    async def observe(self, with_screenshot=None, step=1, hint=""):
        from hallflame.agent.core import Observation

        self.observe_hints.append((with_screenshot, hint))
        await asyncio.sleep(0)  # yield like the real observe does
        text = self.screens[0] if len(self.screens) == 1 else self.screens.pop(0)
        return Observation(text, b"jpeg")

    async def call(self, name, args):
        self.calls.append((name, dict(args)))
        return self.results.get(name, f"ok {name}")


class ScriptedBackend:
    name = "scripted"

    def __init__(self, script):
        self.script = list(script)
        self.seen: list[list[Turn]] = []

    async def next_actions(self, history):
        self.seen.append(list(history))
        name, args = self.script.pop(0)
        calls = [] if name is None else [ToolCall(f"id{len(self.seen)}", name, args)]
        return Turn(role="model", tool_calls=calls, raw=None)


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ planner

def test_planner_runs_until_done_and_logs_progress():
    from hallflame.agent.planner import Planner

    agent = FakeAgent()
    backend = ScriptedBackend([
        ("open_app", {"name": "notepad", "why": "need notepad"}),
        ("type_text", {"text": "hi", "why": "type it"}),
        ("done", {"summary": "typed hi", "success": True}),
    ])
    out = run(Planner(agent, backend).run("open notepad and type hi"))
    assert out == "done: typed hi"
    assert [c[0] for c in agent.calls] == ["open_app", "type_text"]
    assert all("why" not in a for _n, a in agent.calls), "`why` is for the log, not the action"
    last_user = [t for t in backend.seen[-1] if t.role == "user"][-1]
    assert "1. open_app" in last_user.text and "need notepad" in last_user.text
    assert "TASK: open notepad and type hi" in last_user.text
    assert last_user.tool_results and last_user.tool_results[0][1] == "ok type_text"
    assert agent.task_running is False


def test_planner_warns_when_stuck():
    from hallflame.agent.planner import Planner

    agent = FakeAgent()
    script = [("scroll", {"direction": "down"})] * 3 + [("done", {"summary": "gave up", "success": False})]
    backend = ScriptedBackend(script)
    out = run(Planner(agent, backend).run("find x"))
    assert out == "failed: gave up"
    final = [t for t in backend.seen[-1] if t.role == "user"][-1]
    assert "WARNING: your last 3 actions were identical" in final.text


def test_planner_ask_user_and_cancel():
    from hallflame.agent.planner import Planner

    agent = FakeAgent()
    out = run(Planner(agent, ScriptedBackend([("ask_user", {"question": "Which file?"})])).run("open the file"))
    assert out == "question for the user: Which file?"

    agent = FakeAgent(results={"click": "ok"})
    backend = ScriptedBackend([("click", {"element_id": 1})])

    async def go():
        planner = Planner(agent, backend)
        orig = agent.call

        async def call_then_cancel(n, a):
            r = await orig(n, a)
            agent.cancel.set()
            return r
        agent.call = call_then_cancel
        return await planner.run("x")
    assert run(go()).startswith("cancelled")


def test_planner_nudges_when_model_returns_no_tool_call():
    from hallflame.agent.planner import Planner

    agent = FakeAgent()
    backend = ScriptedBackend([(None, {}), ("done", {"summary": "ok", "success": True})])
    assert run(Planner(agent, backend).run("x")) == "done: ok"
    last_user = [t for t in backend.seen[-1] if t.role == "user"][-1]
    assert "Respond with a tool call." in last_user.text


def test_planner_passes_user_followups_and_guide_mode():
    from hallflame.agent.planner import Planner

    agent = FakeAgent()
    backend = ScriptedBackend([("highlight", {"element_id": 2, "label": "Click here"}),
                               ("done", {"summary": "guided", "success": True})])
    planner = Planner(agent, backend)

    async def go():
        agent.add_instruction("stale")  # from before the task: must be dropped
        task = asyncio.create_task(planner.run("show me how to save", mode="guide"))
        await asyncio.sleep(0)
        agent.add_instruction("use the File menu")
        return await task
    assert run(go()) == "done: guided"
    texts = [t.text for t in backend.seen[-1] if t.role == "user"]
    assert "GUIDE MODE" in texts[0]
    assert any("User added: use the File menu" in t for t in texts)
    assert not any("stale" in t for t in texts)
    assert agent.mode == "do", "mode resets after the task"


# ------------------------------------------------------------------ agent core (guide restrictions)

def test_guide_mode_blocks_acting_tools():
    from hallflame.agent.core import Agent

    async def ask(_r):
        return True
    agent = Agent(ask, lambda _s: None)
    agent.mode = "guide"
    assert run(agent.call("click", {"element_id": 1})).startswith("error: guide mode")
    agent._snapshot = Snapshot("App", [Element(1, "ButtonControl", "Save", (10, 10, 50, 30), None)])
    drawn = []
    agent._draw = drawn.append
    assert run(agent.call("highlight", {"element_id": 1, "label": "Click Save"})).startswith("highlighted")
    assert drawn[-1][0].kind == "box" and drawn[-1][0].text == "Click Save"
    assert run(agent.call("clear_drawings", {})) == "cleared" and drawn[-1] == []


def test_screenshot_policy_by_speed():
    from hallflame.agent.core import Agent

    agent = Agent(lambda _r: None, lambda _s: None, speed="fast")
    rich = Snapshot("App", [Element(i, "ButtonControl", f"b{i}", (0, 0, 1, 1), None) for i in range(1, 20)])
    poor = Snapshot("App", [])
    assert agent._wants_screenshot(rich, step=1, hint="")
    assert not agent._wants_screenshot(rich, step=2, hint="clicked")
    assert agent._wants_screenshot(rich, step=2, hint="error: nope")
    assert agent._wants_screenshot(poor, step=2, hint="")
    web = Snapshot("Page - Google Chrome", list(rich.elements.values()), is_browser=True)
    assert agent._wants_screenshot(web, step=2, hint="clicked"), "web pages are visual"
    agent.speed = "careful"
    assert agent._wants_screenshot(rich, step=2, hint="clicked")


# ------------------------------------------------------------------ workflows

def _snap(*named):
    return Snapshot("App", [Element(i, kind, name, (0, 0, 10, 10), None) for i, (kind, name) in enumerate(named, 1)])


def test_recorder_keeps_element_identity_not_ids(tmp_path):
    agent = FakeAgent()
    agent._snapshot = _snap(("EditControl", "Name"), ("ButtonControl", "Save"))
    rec = Recorder(agent)
    rec.start("fill form")
    rec.record("type_into", {"element_id": 1, "text": "Bob"}, "typed into [1] — verified")
    rec.record("click", {"element_id": 2}, "clicked [2]")
    rec.record("click", {"element_id": 9}, "error: no element")       # failed: skipped
    rec.record("highlight", {"element_id": 2}, "highlighted")          # drawing: skipped
    rec.finish(True)
    wf = rec.last_success
    assert [s.tool for s in wf.steps] == ["type_into", "click"]
    assert wf.steps[0].element == {"kind": "EditControl", "name": "Name"}
    assert "element_id" not in wf.steps[0].args and wf.steps[0].args["text"] == "Bob"

    store = Store(tmp_path)
    wf.name = "Fill Form"
    store.save(wf)
    assert store.names() == ["Fill Form"]
    loaded = store.load("fill form")
    assert loaded.steps[1].element["name"] == "Save"
    assert store.load("fill") is not None, "loose name match"
    assert store.load("nothing") is None


def test_resolve_and_replay():
    snap = _snap(("ButtonControl", "Cancel"), ("ButtonControl", "Save changes"))
    assert resolve(snap, {"kind": "ButtonControl", "name": "Save changes"}) == 2
    assert resolve(snap, {"kind": "ButtonControl", "name": "Save"}) == 2  # loose
    assert resolve(snap, {"kind": "EditControl", "name": "Save"}) is None

    agent = FakeAgent()

    async def observe(with_screenshot=None, step=1, hint=""):
        agent._snapshot = snap
    agent.observe = observe
    wf = Workflow("save", "save it", [Step("hotkey", {"keys": "ctrl+s"}),
                                       Step("click", {}, {"kind": "ButtonControl", "name": "Save changes"})])
    ok, report = run(replay(agent, wf, settle=0))
    assert ok, report
    assert agent.calls == [("hotkey", {"keys": "ctrl+s"}), ("click", {"element_id": 2})]

    wf_missing = Workflow("x", "x", [Step("click", {}, {"kind": "ButtonControl", "name": "Nope"})])
    import hallflame.agent.workflows as w
    orig_sleep = asyncio.sleep

    async def fast_sleep(_s):
        await orig_sleep(0)
    w_asyncio = __import__("asyncio")
    w_asyncio_sleep, w_asyncio.sleep = w_asyncio.sleep, fast_sleep
    try:
        ok, report = run(replay(agent, wf_missing, settle=0))
    finally:
        w_asyncio.sleep = w_asyncio_sleep
    assert not ok and "couldn't find" in report


# ------------------------------------------------------------------ assistant (voice tool handlers)

def test_assistant_tools(tmp_path):
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner

    async def go():
        agent = FakeAgent()
        agent._snapshot = _snap(("ButtonControl", "Save"))
        gate = asyncio.Event()

        class SlowBackend(ScriptedBackend):
            async def next_actions(self, history):
                await gate.wait()
                return await super().next_actions(history)

        backend = SlowBackend([("click", {"element_id": 1}), ("done", {"summary": "saved", "success": True})])
        assistant = Assistant(agent, Planner(agent, backend), Store(tmp_path))
        replies: dict[str, list[str]] = {}

        def rep(name):
            async def r(text):
                replies.setdefault(name, []).append(text)
            return r

        await assistant.handle("save_workflow", {"name": "x"}, rep("save0"))
        assert replies["save0"][0].startswith("nothing to save")
        await assistant.handle("add_to_task", {"text": "hi"}, rep("add0"))
        assert replies["add0"][0].startswith("no task is running")

        await assistant.handle("do_task", {"task": "save the file"}, rep("do"))
        assert "do" not in replies, "do_task answers when the task finishes, not immediately"
        await assistant.handle("do_task", {"task": "another"}, rep("busy"))
        assert replies["busy"][0].startswith("busy")
        await assistant.handle("add_to_task", {"text": "quickly"}, rep("add"))
        assert replies["add"] == ["added to the running task"]
        gate.set()
        await assistant._task
        assert replies["do"] == ["done: saved"]

        await assistant.handle("save_workflow", {"name": "Save file"}, rep("save"))
        assert "saved routine 'Save file' (1 steps)" in replies["save"][0]
        await assistant.handle("list_workflows", {}, rep("list"))
        assert replies["list"] == ["saved routines: Save file"]

        async def observe(with_screenshot=None, step=1, hint=""):
            agent._snapshot = _snap(("ButtonControl", "Save"))
        agent.observe = observe
        agent.calls.clear()
        await assistant.handle("run_workflow", {"name": "save file"}, rep("run"))
        await assistant._task
        assert replies["run"][0].startswith("done: replayed")
        assert agent.calls == [("click", {"element_id": 1})]

        await assistant.handle("run_workflow", {"name": "unknown"}, rep("unk"))
        await assistant._task
        assert replies["unk"][0].startswith("no routine called 'unknown'")
        await assistant.handle("stop_task", {}, rep("stop"))
        assert replies["stop"] == ["nothing was running"]
    run(go())


# ------------------------------------------------------------------ backends

def test_json_schema_conversion():
    s = json_schema({"type": "OBJECT", "properties": {"a": {"type": "STRING"},
                                                      "b": {"type": "STRING", "enum": ["up", "down"]}},
                     "required": ["a"]})
    assert s == {"type": "object", "properties": {"a": {"type": "string"},
                                                  "b": {"type": "string", "enum": ["up", "down"]}},
                 "required": ["a"]}


def _history():
    call = ToolCall("call_1", "click", {"element_id": 3})
    return [Turn("user", text="TASK: x", image=b"\xff\xd8jpeg"),
            Turn("model", tool_calls=[call], raw="RAW"),
            Turn("user", text="state 2", tool_results=[(call, "clicked")])]


def test_claude_messages_shape():
    pytest.importorskip("anthropic")
    from hallflame.agent.backends import ClaudeBackend

    b = ClaudeBackend(api_key="test")
    msgs = b._messages(_history())
    assert msgs[0]["role"] == "user" and msgs[0]["content"][0]["type"] == "image"
    assert msgs[1] == {"role": "assistant", "content": "RAW"}
    assert msgs[2]["content"][0] == {"type": "tool_result", "tool_use_id": "call_1", "content": "clicked"}
    assert msgs[2]["content"][-1] == {"type": "text", "text": "state 2"}
    assert all(t["input_schema"]["type"] == "object" for t in b.tools)


def test_openai_messages_shape():
    pytest.importorskip("openai")
    from hallflame.agent.backends import OpenAIBackend

    b = OpenAIBackend("gpt-test", api_key="test")
    raw = {"role": "assistant", "content": "", "tool_calls": []}
    hist = _history()
    hist[1].raw = raw
    msgs = b._messages(hist)
    assert msgs[0]["role"] == "system"
    assert msgs[1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert msgs[2] is raw
    assert msgs[3] == {"role": "tool", "tool_call_id": "call_1", "content": "clicked"}


def test_gemini_contents_shape():
    from hallflame.agent.backends import GeminiBackend

    b = GeminiBackend("test-key", "gemini-x", ("gemini-y",))
    contents = b._contents(_history())
    assert contents[0].parts[0].text == "TASK: x" and contents[0].parts[1].inline_data is not None
    assert contents[1] == "RAW"
    assert contents[2].parts[0].function_response.name == "click"
    assert b.models == ["gemini-x", "gemini-y"]


def test_gemini_falls_back_when_busy():
    from google.genai import errors

    from hallflame.agent import backends

    b = backends.GeminiBackend("test-key", "main", ("backup",))
    used = []

    class Resp:
        candidates = []

    async def fake_generate(model, contents, config):
        used.append(model)
        if model == "main":
            raise errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})
        return Resp()

    b.client = type("C", (), {"aio": type("A", (), {"models": type("M", (), {
        "generate_content": staticmethod(fake_generate)})()})()})()
    run(b.next_actions([Turn("user", text="x")]))
    assert used == ["main", "backup"]
    used.clear()
    run(b.next_actions([Turn("user", text="x")]))
    assert used == ["backup"], "busy model is skipped during its cooldown"


# ------------------------------------------------------------------ echo guard

def test_echo_guard():
    from hallflame.voice.echo import EchoGuard

    g = EchoGuard(enabled=True, out_rate=24_000)
    chunk = b"\x01\x02" * 800
    assert g.filter(chunk) == chunk
    g.on_playback(24_000)  # one second of speech queued
    assert g.speaking and g.filter(chunk) == bytes(len(chunk))
    g.on_interrupted()
    time.sleep(0.4)
    assert g.filter(chunk) == chunk
    off = EchoGuard(enabled=False)
    off.on_playback(24_000)
    assert off.filter(chunk) == chunk


def test_settings_from_env(monkeypatch):
    from hallflame.config import Settings

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("HALLFLAME_PLANNER", "claude")
    monkeypatch.setenv("HALLFLAME_ECHO_GUARD", "off")
    monkeypatch.setenv("HALLFLAME_SPEED", "bogus")
    s = Settings.load()
    assert s.planner_provider == "claude" and s.echo_guard is False and s.speed == "fast"
    assert s.voice  # female default unless overridden


def test_planner_batches_actions_and_stops_at_first_failure():
    from hallflame.agent.planner import Planner

    class BatchBackend(ScriptedBackend):
        async def next_actions(self, history):
            self.seen.append(list(history))
            batch = self.script.pop(0)
            return Turn(role="model", tool_calls=[ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(batch)])

    agent = FakeAgent(results={"click": "error: no element [9]"})
    backend = BatchBackend([
        [("type_text", {"text": "a"}), ("hotkey", {"keys": "enter"})],   # both run
        [("click", {"element_id": 9}), ("hotkey", {"keys": "enter"})],   # click fails → enter skipped
        [("done", {"summary": "ok", "success": True})],
    ])
    assert run(Planner(agent, backend).run("x")) == "done: ok"
    assert [c[0] for c in agent.calls] == ["type_text", "hotkey", "click"]
    results = [r for t in backend.seen[-1] if t.role == "user" for _c, r in t.tool_results]
    assert results[-1].startswith("skipped")


def test_instant_commands_skip_the_planner(tmp_path):
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner

    async def go():
        agent = FakeAgent(results={"type_text": "typed 5 characters — verified"})
        backend = ScriptedBackend([])  # the planner must not be called at all
        assistant = Assistant(agent, Planner(agent, backend), Store(tmp_path))
        out: list[str] = []

        async def rep(t):
            out.append(t)
        await assistant.handle("open_app", {"name": "notepad"}, rep)
        await assistant.handle("type_here", {"text": "hello"}, rep)
        await assistant.handle("open_url", {"url": "youtube.com"}, rep)
        await assistant.handle("press_keys", {"keys": "ctrl+s"}, rep)
        await assistant.handle("switch_to", {"title": "Excel"}, rep)
        assert agent.calls == [("open_app", {"name": "notepad"}), ("type_text", {"text": "hello"}),
                               ("open_app", {"name": "https://youtube.com"}), ("hotkey", {"keys": "ctrl+s"}),
                               ("focus_window", {"title": "Excel"})]
        assert out[1] == "typed 5 characters — verified"
        assert backend.seen == []
    run(go())


def test_chain_backend_falls_through_and_gives_new_provider_a_fresh_view():
    from hallflame.agent.backends import ChainBackend

    class Flaky:
        def __init__(self, name, fail):
            self.name, self.fail, self.seen = name, fail, []

        async def next_actions(self, history):
            self.seen.append(list(history))
            if self.fail:
                raise RuntimeError("429 rate limit")
            return Turn("model", tool_calls=[ToolCall("x", "wait", {"seconds": 0})], raw=self.name)

    a, b = Flaky("a", fail=False), Flaky("b", fail=False)
    chain = ChainBackend([a, b])
    call = ToolCall("1", "click", {"element_id": 1})
    history = [Turn("user", text="TASK step 1", image=b"img")]
    run(chain.next_actions(history))
    assert len(a.seen) == 1 and not b.seen
    history += [Turn("model", tool_calls=[call], raw="a-raw"),
                Turn("user", text="TASK step 2", tool_results=[(call, "clicked")])]
    a.fail = True  # provider a hits its cap mid-task
    run(chain.next_actions(history))
    assert len(b.seen) == 1
    assert [t.text for t in b.seen[0]] == ["TASK step 2"], "b gets only the latest state, not a's raw turns"
    assert not b.seen[0][0].tool_results
    history += [Turn("model", tool_calls=[call], raw="b-raw"), Turn("user", text="TASK step 3")]
    run(chain.next_actions(history))
    assert len(a.seen) == 2, "a is cooling down, so it isn't retried"
    assert [t.raw for t in b.seen[1] if t.role == "model"] == ["b-raw"], "b sees its own turns only"
