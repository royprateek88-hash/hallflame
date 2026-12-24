"""Regressions found by reviewing the combined fixes: races and seams between modules. Fakes only."""

import asyncio
from types import SimpleNamespace

import pytest
from google.genai import errors

from hallflame.agent import backends, core
from hallflame.agent.assistant import is_chat_only, rule_text
from hallflame.executor import actions, win32
from hallflame.perception.uia import Element, Snapshot
from hallflame.safety.gate import needs_approval
from hallflame.safety.intent import blocked

from test_fix_a import FC, NS, Msg, SlowAgent, calls, cancel, make_voice, run, sc, settle
from test_fix_executor import FakeCtrl, _fake_windows, launcher, no_sleep, typing  # noqa: F401 - fixtures
from test_planner_retry import _backend, _ok

CLOSE, SAVE = ("close_window", {}), ("hotkey", {"keys": "ctrl+s"})


def heard(text):
    return Msg(server_content=sc(input_transcription=NS(text=text)))


# ------------------------------------------------------------------ stop

def test_stop_while_a_new_task_is_starting_stops_that_one_too(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        started, gate = [], asyncio.Event()

        async def plan(task, **kw):
            started.append(task)
            await gate.wait()
            return "done: x"
        lv.assistant.planner.run = plan
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, calls(FC("1", "do_task", {"task": "open the first report"})))
        await settle()
        await lv._handle(s, calls(FC("2", "do_task", {"task": "open the second report"})))
        await settle()  # 2 is waiting for 1 to end
        await lv._handle(s, calls(FC("3", "stop_task")))
        await asyncio.sleep(1.2)
        assert started == ["open the first report"], "the stop also covers the task that was still starting"
        by_id = {r.id: r.response["result"] for r in s.responses}
        assert by_id["3"] == "cancelling" and by_id["2"].startswith("cancelled")
        worker.cancel()
    run(go())


def test_stop_button_during_a_screen_read_sticks(tmp_path):
    async def go():
        lv, _s = make_voice(tmp_path)
        agent = lv.assistant.agent

        async def observe(**kw):
            agent.cancel.set()  # Stop pressed while the screen is being read
        agent.observe = observe
        real = core.Agent.blocked
        agent.stopped.clear()

        async def call(name, args):
            return real(agent) or agent.calls.append(name) or "typed"
        agent.call = call
        out = await lv.assistant._instant("type_here", {"text": "hello there", "said": "type hello there"})
        assert out.startswith("cancelled") and not agent.calls
    run(go())


# ------------------------------------------------------------------ voice loop

def test_a_list_the_model_never_got_is_sent_again(tmp_path):
    async def go():
        agent = SlowAgent()
        lv, s = make_voice(tmp_path, agent)
        lv.feed._last_digest, lv.feed.shown = "new list", object()  # what look_now records
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, calls(FC("a", "scroll", {"direction": "down", "said": "scroll"})))
        await settle()
        await lv._handle(s, cancel("a"))
        agent.gate.set()
        await settle(30)
        assert lv.feed.shown is None and lv.feed._last_digest == "" and lv.feed._poke.is_set()
        worker.cancel()
    run(go())


def test_clicking_the_flame_while_idle_doesnt_mute_the_next_reply(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        got = []
        lv.player.write = got.append
        lv.hush()  # nothing is playing
        await lv._handle(s, Msg(data=b"\0\0"))
        assert got, "the next reply is heard"
        lv.hush()  # mid-reply: the rest stays silent
        await lv._handle(s, Msg(data=b"\0\0"))
        assert len(got) == 1
    run(go())


def test_asking_twice_runs_twice_but_a_reissue_doesnt(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        agent = lv.assistant.agent
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        nxt = {"keys": "nexttrack", "said": "next song"}
        await lv._handle(s, heard("next song"))
        await lv._handle(s, calls(FC("1", "press_keys", nxt)))
        await settle(30)
        await lv._handle(s, Msg(server_content=sc(interrupted=True)))
        await lv._handle(s, cancel("1"))
        await lv._handle(s, heard("next song"))
        await lv._handle(s, calls(FC("2", "press_keys", nxt)))
        await settle(30)
        assert len(agent.calls) == 2, "asked twice"
        await lv._handle(s, Msg(server_content=sc(interrupted=True)))
        await lv._handle(s, cancel("2"))
        await lv._handle(s, heard("hmm"))
        await lv._handle(s, calls(FC("3", "press_keys", nxt)))
        await settle(30)
        assert len(agent.calls) == 2, "only a noise: the re-issued call must not run again"

        agent.results["click_named"] = "error: couldn't find it"
        click = {"name": "Save as", "said": "click save as"}
        await lv._handle(s, calls(FC("4", "click_on", click)))
        await settle(30)
        await lv._handle(s, cancel("4"))
        await lv._handle(s, calls(FC("5", "click_on", click)))
        await settle(30)
        assert [c[0] for c in agent.calls].count("click_named") == 2, "a failed command may be retried"
        worker.cancel()
    run(go())


def test_a_waiting_announcement_doesnt_hold_up_the_next_command(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        lv._pending_calls.add("new")  # a new command is waiting for the old task to end
        await asyncio.wait_for(lv._announce("task finished: which file?"), 0.1)
        assert not s.texts and lv._pending_updates, "kept, not lost"
        teller = asyncio.create_task(lv._tell_updates(s))
        lv._pending_calls.clear()
        await asyncio.sleep(0.3)
        assert "which file?" in s.texts[0][0] and not lv._pending_updates
        teller.cancel()
    run(go())


def test_details_sent_with_a_task_reach_that_task(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        agent = lv.assistant.agent

        async def plan(task, **kw):
            agent.take_instructions()  # like Planner.run: drops stale follow-ups when it starts
            await asyncio.sleep(0.05)
            return "done"
        lv.assistant.planner.run = plan
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, calls(FC("1", "do_task", {"task": "open the report"}),
                                  FC("2", "add_to_task", {"text": "in dark mode"})))
        await settle(30)
        assert agent.extra_instructions == ["in dark mode"]
        assert s.responses[0].response["result"] == "added to the running task"
        worker.cancel()
    run(go())


def test_a_new_request_replaces_an_open_approval(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        agent = lv.assistant.agent
        agent.asking = False

        async def call(name, args):
            agent.calls.append(name)
            if name == "hotkey":
                agent.asking = True
                while not agent.cancel.is_set():
                    await asyncio.sleep(0.01)
                agent.asking = False
                return "cancelled: x"
            return "ok"
        agent.call = call
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, heard("press control enter"))
        await lv._handle(s, calls(FC("1", "press_keys", {"keys": "ctrl+enter", "said": "press control enter"})))
        await settle()
        await lv._handle(s, Msg(server_content=sc(interrupted=True)))
        await lv._handle(s, heard("scroll down"))
        await lv._handle(s, calls(FC("2", "scroll", {"direction": "down", "said": "scroll down"})))
        await asyncio.sleep(0.1)
        assert agent.calls == ["hotkey", "scroll"], "not stuck behind the card"
        worker.cancel()
    run(go())


def test_late_transcript_never_uses_your_previous_words(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        got = []

        async def handle(name, args, reply, *, heard, recent, cancelled):
            got.append(heard)
        lv.assistant.handle = handle
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, heard("don't save it"))
        await lv._handle(s, calls(FC("1", "do_task", {"task": "a"})))
        await lv._handle(s, Msg(server_content=sc(turn_complete=True)))
        await lv._handle(s, calls(FC("2", "do_task", {"task": "save it as report"})))  # no transcript yet
        await settle()
        assert got == ["don't save it", ""]
        worker.cancel()
    run(go())


def test_media_keys_dont_wait_for_a_screen_read(tmp_path):
    async def go():
        lv, _s = make_voice(tmp_path)
        looks = []

        async def look():
            looks.append(1)
            return ""
        lv.assistant.look_after = look
        await lv.assistant._instant("media_next", {"said": "next"})
        assert not looks
        await lv.assistant._instant("scroll", {"direction": "down", "said": "scroll"})
        assert looks
    run(go())


# ------------------------------------------------------------------ whose words the rules read

def test_close_and_save_requests_get_through():
    ok = lambda recent, said, act, **kw: blocked(rule_text(recent, said, **kw), *act) is None  # noqa: E731
    assert ok("open notepad\nइसको क्लोज करो", "close this", CLOSE)
    assert ok("isko hata do", "close this", CLOSE), "words the rules don't know: the model's reading counts"
    assert ok("minimize this", "close it now", CLOSE, current=False), "the transcript is late"
    assert not ok("minimize this", "close this", CLOSE), "the user's own words beat the model's"
    assert not ok("type hi but don't save", "save it", SAVE)
    for t in ("file save nahi hui, please save kar do", "save nahi hua, dobara save karo"):
        assert blocked(t, *SAVE) is None, t
    for t in ("Notepad band nahi ho raha, close kar do", "1. Close Notepad\n2. Minimize Chrome"):
        assert blocked(t, *CLOSE) is None, t
    for t in ("save nahi karna", "save mat karo"):
        assert blocked(t, *SAVE), t
    assert blocked("isko band nahi karna", *CLOSE)


def test_closing_an_app_and_a_tab_in_one_sentence():
    notepad = ("close_window", {"title": "Notepad"})
    assert blocked("Close Notepad and open a new tab in Chrome", *notepad) is None
    assert blocked("close this tab and then close Notepad", *notepad) is None
    for t in ("close this tab", "close the youtube tab", "yeh tab band karo"):
        assert blocked(t, "close_window", {"title": "YouTube - Google Chrome"}), t


def test_failed_replay_doesnt_unlock_closing(tmp_path):
    from hallflame.agent.workflows import Step, Workflow

    async def go():
        lv, _s = make_voice(tmp_path)
        a = lv.assistant
        a.agent.results["close_window"] = "blocked: the user didn't ask to close anything"
        a.store.save(Workflow("tidy", "minimize notepad", [Step("close_window", {})]))
        seen = {}

        async def plan(task, **kw):
            seen.update(kw)
            return "done"
        a.planner.run = plan
        await a._run_workflow("tidy")
        assert blocked(seen["rules"], *CLOSE)
    run(go())


def test_routine_from_an_instant_close_replays(tmp_path):
    async def go():
        lv, _s = make_voice(tmp_path)
        a = lv.assistant
        await a._instant("close_window", {"title": "Notepad", "said": "close notepad"}, "close notepad", "close notepad")
        wf = a.recorder.last_success
        assert blocked(wf.rules, *CLOSE) is None
        assert type(wf).from_json(wf.to_json()).rules == wf.rules
    run(go())


def test_real_work_that_asks_the_user_something_is_not_chat():
    assert not is_chat_only("Open Swiggy and ask the user what to order")
    assert is_chat_only("Ask the user what they want")


def test_shells_ask_first_by_any_spoken_name():
    for n in ("Command Prompt", "Windows PowerShell", "Windows Terminal", "Git Bash", "Registry Editor", "cmd", "wt.exe"):
        assert needs_approval("open_app", {"name": n}), n
    for n in ("Notepad", "Spotify", "Paint", "WhatsApp"):
        assert needs_approval("open_app", {"name": n}) is None, n
    for k in ("win+l", "lwin+l", "start+l"):
        assert needs_approval("hotkey", {"keys": k}), k


# ------------------------------------------------------------------ agent core

def _agent():
    async def yes(_reason):
        return True
    agent = core.Agent(yes, lambda _s: None)

    async def direct(fn, *args):
        return fn(*args)
    agent._run = direct
    return agent


def _button(name, id_=1):
    return Element(id=id_, kind="ButtonControl", name=name, rect=(0, 0, 10, 10), control=None)


def test_click_on_something_that_just_appeared_reads_the_screen_again(monkeypatch):
    screens = [Snapshot("Page", [_button("Loading")], hwnd=1), Snapshot("Page", [_button("Sign in")], hwnd=1)]
    monkeypatch.setattr(core.uia, "capture", lambda *a: screens.pop(0))
    monkeypatch.setattr(core.actions, "list_windows", lambda: "")
    monkeypatch.setattr(win32, "target_window", lambda: 1)
    monkeypatch.setattr(win32, "_title", lambda h: "Page")

    async def go():
        agent = _agent()
        await agent.observe(with_screenshot=False)
        assert (await agent._resolve_named("click_named", {"name": "Sign in"}))[0] == "click"
        assert not screens, "it looked again instead of trying other windows"
    run(go())


def test_reading_isnt_reused_after_the_page_changed(monkeypatch):
    titles = ["Old page"]
    reads = []
    monkeypatch.setattr(core.uia, "capture", lambda *a: reads.append(1) or Snapshot(titles[0], [_button("x")], hwnd=1))
    monkeypatch.setattr(core.actions, "list_windows", lambda: "")
    monkeypatch.setattr(win32, "target_window", lambda: 1)
    monkeypatch.setattr(win32, "_title", lambda h: titles[0])

    async def go():
        agent = _agent()
        await agent.observe(with_screenshot=False)
        await agent.observe(with_screenshot=False)
        assert len(reads) == 1
        titles[0] = "New page"
        await agent.observe(with_screenshot=False)
        assert len(reads) == 2
    run(go())


def test_approved_shortcut_works_with_an_old_screen_reading(monkeypatch):
    monkeypatch.setattr(win32, "target_window", lambda: 222)
    monkeypatch.setattr(core, "_dispatch", lambda *a: "pressed ctrl+enter")

    async def go():
        agent = _agent()
        agent._snapshot = Snapshot("Notepad", [], hwnd=111)
        assert await agent.call("hotkey", {"keys": "ctrl+enter"}) == "pressed ctrl+enter"
        assert agent.asking is False
    run(go())


# ------------------------------------------------------------------ planner models

def _timed(monkeypatch, plan):
    b, _ = _backend([])
    asked = []

    async def generate_content(model, contents, config):
        asked.append(model)
        delay, result = plan[model]
        await asyncio.sleep(delay)
        if isinstance(result, Exception):
            raise result
        return result
    b.client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    monkeypatch.setattr(backends, "HEDGE_AFTER", 0.05)
    return b, asked


def test_a_stuck_model_is_skipped_on_the_next_step(monkeypatch):
    b, asked = _timed(monkeypatch, {"a": (30, _ok()), "b": (0.01, _ok())})

    async def go():
        await b.next_actions([])
        await b.next_actions([])
    run(go())
    assert asked == ["a", "b", "b"]


@pytest.mark.parametrize("error", [errors.APIError(
    400, {"error": {"code": 400, "message": "bad", "status": "INVALID"}}), ConnectionError("net")])
def test_a_failing_fallback_doesnt_kill_a_slow_answer(monkeypatch, error):
    b, asked = _timed(monkeypatch, {"a": (0.15, _ok()), "b": (0, error)})
    assert run(b.next_actions([])).tool_calls[0].name == "done"
    assert asked == ["a", "b"]


# ------------------------------------------------------------------ executor

def test_reopening_a_closed_app_launches_it_again(launcher, monkeypatch):  # noqa: F811
    windows = []
    _fake_windows(monkeypatch, windows, {})
    monkeypatch.setattr(win32, "shell_open", lambda *a: launcher.append(a) or windows.append((5, "Calculator")) or 0)
    assert actions.open_app("calculator").startswith("opened")
    windows.clear()
    assert actions.open_app("calculator").startswith("opened") and len(launcher) == 2


def test_typing_into_a_hidden_field_touches_nothing(typing, monkeypatch):  # noqa: F811
    ctrl = FakeCtrl("EditControl", value="")
    ctrl.BoundingRectangle = SimpleNamespace(left=0, top=0, right=0, bottom=0)
    ctrl.HasKeyboardFocus = False
    snap = Snapshot("App", [Element(id=1, kind="EditControl", name="Search", rect=(0, 0, 9, 9), control=ctrl)], hwnd=1)
    assert actions.type_into(snap, 1, "cats").startswith("error")
    assert not typing[0], "no ctrl+a / backspace into whatever else has focus"


def test_web_app_is_recognised_as_running(monkeypatch):
    _fake_windows(monkeypatch, [(1, "YouTube Music - Google Chrome"), (2, "YouTube Music")], {1: "chrome.exe", 2: "chrome.exe"})
    assert actions.find_running("youtube music")[0] == 2


def test_alt_f4_never_reaches_the_desktop(monkeypatch):
    monkeypatch.setattr(win32, "desktop_in_front", lambda: True)
    monkeypatch.setattr(win32, "press_combo", lambda k: pytest.fail("would open the shut-down dialog"))
    assert actions.hotkey("alt+f4").startswith("error")
