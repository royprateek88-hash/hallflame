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

    async def _run(self, fn, *args):  # never touch the real desktop from unit tests
        return False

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
    from hallflame.voice.echo import BARGE_CHUNKS, EchoGuard

    talking = [False]
    barged = []
    g = EchoGuard(enabled=True, speaking=lambda: talking[0], on_barge_in=lambda: barged.append(1))
    chunk = b"\x01\x02" * 800
    assert g.filter(chunk, level=400) == chunk, "not speaking: mic passes through"
    talking[0] = True
    for _ in range(10):  # hallflame's own voice echoing back at a steady level → muted
        assert g.filter(chunk, level=400) == bytes(len(chunk))
    assert not barged
    out = [g.filter(chunk, level=5000) for _ in range(BARGE_CHUNKS)]  # the user talks over it, loudly
    assert barged == [1]
    assert out[-1] == chunk * BARGE_CHUNKS, "the held start of the user's words is sent too"
    assert g.filter(chunk, level=400) == chunk, "after a barge-in the mic stays open"
    g.new_reply()
    assert g.filter(chunk, level=400) == bytes(len(chunk)), "guarded again for the next reply"
    off = EchoGuard(enabled=False, speaking=lambda: True)
    assert off.filter(chunk, level=400) == chunk


def test_player_flush_is_instant():
    from hallflame.voice.echo import Player

    p = Player(24_000)
    p.write(b"\x00\x01" * 24_000)  # one second queued
    assert p.pending_seconds == pytest.approx(1.0)
    p.flush()
    assert p.pending_seconds == 0
    out = bytearray(960)
    p.write(b"\x05\x00" * 100)
    p._callback(memoryview(out), 480, None, None)
    assert bytes(out[:200]) == b"\x05\x00" * 100 and bytes(out[200:]) == bytes(760)


def test_voice_never_answers_a_cancelled_call():
    from hallflame.voice.live import LiveVoice, voice_tools

    decls = {d["name"]: d for d in voice_tools(True)[0]["function_declarations"]}
    assert decls["do_task"]["behavior"] == "NON_BLOCKING" and "behavior" not in decls["open_app"]

    class Session:
        def __init__(self):
            self.responses, self.texts = [], []

        async def send_tool_response(self, function_responses):
            self.responses += function_responses

        async def send_client_content(self, turns, turn_complete):
            self.texts.append(turns.parts[0].text)

    class FC:
        def __init__(self, id_, name):
            self.id, self.name = id_, name

    lv = LiveVoice.__new__(LiveVoice)
    lv.non_blocking, lv._cancelled = True, set()
    lv._pending_calls, lv._ran, lv._redone, lv._pending_updates, lv._turn_at = set(), {}, {}, [], None
    lv._quiet_until = 0.0
    lv._long, lv._explaining, lv._explained = None, None, []
    lv.settings = type("S", (), {"talk": "silent"})()
    s = Session()
    lv._session = s
    run(lv._replier(s, FC("a", "do_task"))("done: ok"))
    assert [r.id for r in s.responses] == ["a"] and s.responses[0].scheduling is not None
    lv._quiet_until = 0.0  # (skip the moment the model gets to start on that answer)
    lv._cancelled.add("b")
    run(lv._replier(s, FC("b", "do_task"))("done: saved"))
    assert [r.id for r in s.responses] == ["a"], "cancelled call must not be answered (server closes with 1008)"
    assert "do_task finished: done: saved" in s.texts[-1]
    new = Session()
    lv._session = new  # reconnected while the task ran
    run(lv._replier(s, FC("c", "open_app"))("opened"))
    assert not new.responses and new.texts, "after a reconnect the result is told as text"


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
                               ("open_url", {"url": "https://youtube.com"}), ("hotkey", {"keys": "ctrl+s"}),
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


def test_open_app_switches_to_running_window(monkeypatch):
    from hallflame.executor import actions, win32

    windows = [(1, "notes.txt - Notepad"), (2, "Inbox - Google Chrome"), (3, "Downloads - File Explorer")]
    procs = {1: "notepad.exe", 2: "chrome.exe", 3: "explorer.exe"}
    monkeypatch.setattr(win32, "list_windows", lambda: windows)
    monkeypatch.setattr(win32, "process_name", lambda h: procs.get(h, ""))
    monkeypatch.setattr(win32, "class_name", lambda h: "CabinetWClass")
    focused, launched = [], []
    monkeypatch.setattr(win32, "focus", lambda h: focused.append(h) or True)
    monkeypatch.setattr(win32, "shell_open", lambda *a, **k: launched.append(a) or 0)
    monkeypatch.setattr(actions.time, "sleep", lambda s: None)

    assert "already open" in actions.open_app("Notepad") and focused == [1]
    assert "already open" in actions.open_app("chrome") and focused == [1, 2]
    assert "already open" in actions.open_app("file explorer") and focused == [1, 2, 3]
    assert not launched
    actions.open_app("notepad", new_window=True)
    actions.open_app("https://youtube.com")
    actions.open_app("ms-settings:display")
    assert len(launched) == 3, "new_window, URLs and URIs always launch"
    assert actions.find_running("excel") is None


def test_new_request_replaces_running_task(tmp_path):
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner

    async def go():
        agent = FakeAgent()
        gate = asyncio.Event()

        class SlowBackend(ScriptedBackend):
            async def next_actions(self, history):
                if len(self.seen) == 0:
                    await gate.wait()  # first task hangs until cancelled
                return await super().next_actions(history)

        backend = SlowBackend([("click", {"element_id": 1}), ("done", {"summary": "second", "success": True})])
        assistant = Assistant(agent, Planner(agent, backend), Store(tmp_path))
        replies = {}

        def rep(k):
            async def r(t):
                replies.setdefault(k, []).append(t)
            return r

        await assistant.handle("do_task", {"task": "first"}, rep("first"))
        await asyncio.sleep(0)

        async def release():  # the cancel takes effect when the model call returns
            await asyncio.sleep(0.05)
            gate.set()
        asyncio.create_task(release())
        await assistant.handle("do_task", {"task": "second"}, rep("second"))
        await assistant._task
        assert replies["first"][0].startswith("cancelled"), replies
        assert replies["second"] == ["done: second"], "the newest request runs instead of queueing"
    run(go())


def test_intent_rules_block_unrequested_save_and_close():
    from hallflame.safety.intent import blocked

    assert blocked("type hello in notepad", "hotkey", {"keys": "ctrl+s"})
    assert blocked("type hello, don't save it", "hotkey", {"keys": "ctrl+s"}).startswith("blocked: the user said NOT")
    assert blocked("type hello and save it", "hotkey", {"keys": "ctrl+s"}) is None
    assert blocked("type hello", "click", {}, "Save")
    assert blocked("type hello", "click", {}, "Don't save") is None, "declining a save prompt is fine"
    assert blocked("minimize notepad", "close_window", {})
    assert blocked("minimize notepad", "hotkey", {"keys": "alt+f4"})
    assert blocked("close notepad", "close_window", {}) is None
    assert blocked("quit chrome", "hotkey", {"keys": "alt+f4"}) is None
    assert blocked("open settings", "click", {}, "Settings") is None


def test_agent_enforces_intent_rules():
    from hallflame.agent.core import Agent

    async def ask(_r):
        return True
    agent = Agent(ask, lambda _s: None)
    agent.task_text = "type hello world, do not save"
    assert run(agent.call("hotkey", {"keys": "ctrl+s"})).startswith("blocked")
    agent.task_text = "minimize this"
    assert run(agent.call("close_window", {"title": ""})).startswith("blocked")


def test_find_named_prefers_the_right_control():
    from hallflame.agent.core import find_named

    snap = Snapshot("App", [
        Element(1, "TextControl", "Save your work", (0, 0, 1, 1), None),
        Element(2, "ButtonControl", "Save", (0, 0, 1, 1), None),
        Element(3, "ButtonControl", "Save as…", (0, 0, 1, 1), None),
        Element(4, "EditControl", "Search mail", (0, 0, 1, 1), None),
        Element(5, "ListItemControl", "Item 150", (0, 0, 1, 1), None),
    ])
    assert find_named(snap, "save").id == 2
    assert find_named(snap, "the Save button").id == 2
    assert find_named(snap, "item 150").id == 5
    assert find_named(snap, "search box", text_field=True).id == 4
    assert find_named(snap, "", text_field=True).id == 4, "the only text box"
    assert find_named(snap, "delete") is None


def test_screen_feed_sends_changes_only():
    from hallflame.agent.core import Observation
    from hallflame.voice import screenfeed
    from hallflame.voice.screenfeed import ScreenFeed, element_digest

    snap = Snapshot("Notepad", [Element(1, "DocumentControl", "Text editor", (0, 0, 1, 1), None),
                                Element(2, "ButtonControl", "", (0, 0, 1, 1), None)])
    assert element_digest(snap).splitlines() == ["Window: Notepad", "Keyboard focus: unknown",
                                                 '[1] Document "Text editor"'], "unnamed items are left out"

    import io

    from PIL import Image

    def jpeg(color):
        b = io.BytesIO()
        Image.new("RGB", (64, 36), color).save(b, "JPEG")
        return b.getvalue()

    frames = [jpeg((255, 255, 255)), jpeg((255, 255, 255)), jpeg((0, 0, 0))]

    class Agent:
        task_running = False
        last_snapshot = snap

        async def observe(self, with_screenshot=True):
            return Observation("x", frames.pop(0) if frames else jpeg((0, 0, 0)))

    class Session:
        def __init__(self):
            self.video, self.text = 0, 0

        async def send_realtime_input(self, video):
            self.video += 1

        async def send_client_content(self, turns, turn_complete):
            assert turn_complete is False, "screen updates must not make the model reply"
            self.text += 1

    async def go():
        screenfeed.INTERVAL = 0.01
        screenfeed.REREAD = 0  # always re-read the element list

        async def peek():  # the frame comes from a quick capture of the front window
            return frames.pop(0) if frames else jpeg((0, 0, 0))
        feed, s = ScreenFeed(Agent(), peek=peek), Session()
        task = asyncio.create_task(feed.run(s))
        await asyncio.sleep(0.2)
        task.cancel()
        return s
    s = run(go())
    assert s.video == 2, "identical frames are sent once; a changed frame is sent again"
    assert s.text == 1, "the element list is sent only when it changes"


def test_agent_waits_while_paused():
    from hallflame.agent.core import Agent

    async def go():
        agent = Agent(lambda _r: None, lambda _s: None)
        agent.paused.set()
        call = asyncio.create_task(agent.call("wait", {"seconds": 0}))
        await asyncio.sleep(0.3)
        assert not call.done(), "paused: the action waits instead of running"
        agent.paused.clear()
        return await asyncio.wait_for(call, 3)
    assert run(go()).startswith("waited")


def test_click_mark_refuses_stale_numbers(tmp_path):
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner

    shown = Snapshot("Form", [Element(10, "ButtonControl", "Save", (0, 0, 10, 10), None)], hwnd=1)
    current = {"snap": shown}

    agent = FakeAgent()

    async def observe(with_screenshot=None, step=1, hint=""):
        agent._snapshot = current["snap"]
    agent.observe = observe
    assistant = Assistant(agent, Planner(agent, ScriptedBackend([])), Store(tmp_path))
    assistant.shown = lambda: shown

    # same window, element moved to a new id → clicks the right one
    current["snap"] = Snapshot("Form", [Element(3, "EditControl", "Name", (0, 0, 5, 5), None),
                                        Element(4, "ButtonControl", "Save", (0, 0, 10, 10), None)], hwnd=1)
    assert run(assistant._resolve_mark(10)) == 4
    # another window came to the front → refuses (this is how a wrong click happened once)
    current["snap"] = Snapshot("Chrome", [Element(10, "ButtonControl", "AI Mode", (0, 0, 10, 10), None)], hwnd=2)
    out = run(assistant._resolve_mark(10))
    assert isinstance(out, str) and "Nothing was clicked" in out
    # element gone → refuses
    current["snap"] = Snapshot("Form", [Element(10, "ButtonControl", "Cancel", (0, 0, 10, 10), None)], hwnd=1)
    assert "isn't on the screen anymore" in run(assistant._resolve_mark(10))
    assert "no [99]" in run(assistant._resolve_mark(99))


def test_dictated_text_stays_exact():
    from hallflame.agent.exact import exact_in_task, exact_text

    said = 'Type "Hello {world} (a+b)^2 नमस्ते" into the Name box'
    assert exact_text("Hello {world} (H+b)^2 नमस्ते", said) == "Hello {world} (a+b)^2 नमस्ते", "miscopy fixed"
    assert exact_text("Hello {world} (a+b)^2 नमस्ते", said) == "Hello {world} (a+b)^2 नमस्ते"
    assert exact_text("something else entirely", said) == "something else entirely", "not a copy: keep it"
    assert exact_text("hello wrld", "type hello world in the search box") == "hello world"
    assert exact_in_task('type "Hello {world} (H+b)^2 नमस्ते" in Name', said) == \
        'type "Hello {world} (a+b)^2 नमस्ते" in Name'


def test_new_key_is_saved_where_it_is_read(tmp_path, monkeypatch):
    from hallflame import config

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / ".env").write_text("HALLFLAME_TALK=silent\nGEMINI_API_KEY=old\n", encoding="utf-8")
    path = config.save_user_setting("GEMINI_API_KEY", "new-key")
    assert path == tmp_path / ".env", "the dev .env provides the key, so it's updated there"
    assert "GEMINI_API_KEY=new-key" in path.read_text(encoding="utf-8")
    assert "HALLFLAME_TALK=silent" in path.read_text(encoding="utf-8"), "other settings kept"
    (tmp_path / ".env").unlink()
    path = config.save_user_setting("GEMINI_API_KEY", "k2")
    assert path == tmp_path / "appdata" / "hallflame" / ".env", "no dev .env: the app's own settings file"
