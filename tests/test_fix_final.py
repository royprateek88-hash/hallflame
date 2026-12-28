"""Bugs found by the independent check of the review fixes. Fakes only: no real windows, no network."""

import asyncio
import threading

import pytest
from google.genai import errors

from hallflame.agent import core, planner, workflows
from hallflame.agent.assistant import is_chat_only, rule_text
from hallflame.executor import actions, startapps, win32
from hallflame.perception.uia import Snapshot
from hallflame.safety.intent import blocked

from test_fix_a import FC, NS, FakeAgent, Msg, SlowAgent, calls, cancel, make_voice, run, sc, settle
from test_fix_executor import _fake_windows
from test_fix_review import _agent, _button, _timed, heard
from test_planner_retry import _ok

INTERRUPTED = Msg(server_content=sc(interrupted=True))
TURN_DONE = Msg(server_content=sc(turn_complete=True))
MIN = {"action": "minimize", "said": "minimize this"}
SAVE, CLOSE = ("hotkey", {"keys": "ctrl+s"}), ("close_window", {})


# ------------------------------------------------------------------ voice: once means once, twice means twice

def voice(tmp_path, scenario, agent=None):
    async def go():
        agent_ = agent or FakeAgent()
        lv, s = make_voice(tmp_path, agent_)
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await scenario(lv, s, agent_)
        worker.cancel()
    run(go())


def test_reissued_call_with_a_late_transcript_runs_once(tmp_path):
    async def scenario(lv, s, agent):
        await lv._handle(s, calls(FC("1", "window_state", MIN)))
        await settle(30)
        await lv._handle(s, heard("minimize this"))  # the words of call 1, arriving after it
        await lv._handle(s, cancel("1"))
        await lv._handle(s, calls(FC("2", "window_state", MIN)))
        await settle(30)
        assert len(agent.calls) == 1
    voice(tmp_path, scenario)


def test_trailing_please_is_not_a_second_request(tmp_path):
    async def scenario(lv, s, agent):
        await lv._handle(s, heard("minimize this"))
        await lv._handle(s, calls(FC("1", "window_state", MIN)))
        await settle(30)
        await lv._handle(s, INTERRUPTED)
        await lv._handle(s, cancel("1"))
        await lv._handle(s, heard("please"))
        await lv._handle(s, calls(FC("2", "window_state", {**MIN, "said": "minimize this please"})))
        await settle(30)
        assert len(agent.calls) == 1
    voice(tmp_path, scenario)


def test_call_reissued_again_and_again_runs_once(tmp_path):
    async def scenario(lv, s, agent):  # seen live: minimize, cancel, minimize, cancel, minimize in 0.5 s
        await lv._handle(s, heard("minimize this"))
        for i in "123":
            await lv._handle(s, calls(FC(i, "window_state", MIN)))
            await asyncio.sleep(0.4)
            for _ in range(100):  # (a busy PC needs longer)
                if not lv._pending_calls:
                    break
                await asyncio.sleep(0.05)
            await lv._handle(s, INTERRUPTED)
            await lv._handle(s, cancel(i))
        assert len(agent.calls) == 1
    voice(tmp_path, scenario)


def test_real_repeat_whose_words_come_late_runs_again(tmp_path):
    async def scenario(lv, s, agent):
        nxt = {"keys": "right", "said": "next"}
        await lv._handle(s, heard("next"))
        await lv._handle(s, calls(FC("1", "press_keys", nxt)))
        await settle(30)
        await lv._handle(s, INTERRUPTED)
        await lv._handle(s, cancel("1"))
        await lv._handle(s, calls(FC("2", "press_keys", nxt)))
        await settle()
        await lv._handle(s, heard("next"))
        await asyncio.sleep(0.2)
        assert len(agent.calls) == 2
    voice(tmp_path, scenario)


def test_answer_that_crossed_a_cancel_resends_the_screen_list(tmp_path):
    from hallflame.voice.live import SCREEN_LIST

    async def scenario(lv, s, agent):
        for id_, result, resend in (("1", "scrolled\n\n" + SCREEN_LIST + ":\n[7] Reply", True), ("2", "volume 40%", False)):
            agent.results["scroll"] = result
            await lv._handle(s, calls(FC(id_, "scroll", {"direction": id_, "said": "scroll"})))
            await settle(30)
            lv.feed.shown = object()
            await lv._handle(s, cancel(id_))
            assert (lv.feed.shown is None) == resend
    voice(tmp_path, scenario)


def test_words_typed_while_it_talks_reach_the_task(tmp_path):
    async def scenario(lv, s, agent):
        got = []

        async def plan(task, **kw):
            got.append(kw.get("heard"))
            return "done: x"
        lv.assistant.planner.run = plan
        typed = asyncio.create_task(lv._typed(s))
        await lv._handle(s, Msg(data=b"\0\0"))  # hallflame is talking
        lv._text_queue.put_nowait("write (a+b)^2, don't save it")
        await settle()
        await lv._handle(s, INTERRUPTED)
        await lv._handle(s, TURN_DONE)
        await lv._handle(s, calls(FC("1", "do_task", {"task": "write (H+b)^2"})))
        await settle(30)
        assert got == ["write (a+b)^2, don't save it"]
        await lv._handle(s, TURN_DONE)
        assert not lv._has_words, "but only for that one turn"
        typed.cancel()
    voice(tmp_path, scenario)


def test_replaced_task_isnt_reported_as_cancelled_after_the_new_one(tmp_path):
    async def scenario(lv, s, agent):
        lv._cancelled.add("a")
        await lv._replier(s, FC("a", "do_task", {"task": "open report A"}))("cancelled: replaced by a new request")
        assert not lv._pending_updates and not s.texts
        lv._cancelled.add("b")
        await lv._replier(s, FC("b", "do_task", {"task": "open report B"}))("failed: no such file")
        assert "do_task 'open report B' finished: failed" in s.texts[-1][0]
    voice(tmp_path, scenario)


def test_command_queued_when_the_connection_rotates_is_reported(tmp_path):
    async def go():
        agent = SlowAgent()
        lv, s = make_voice(tmp_path, agent)

        async def forever(*_a):
            await asyncio.Event().wait()
        lv._send_mic = lv._typed = lv.feed.run = forever

        async def receive():
            yield calls(FC("1", "open_app", {"name": "notepad"}), FC("2", "window_state", dict(MIN)))
            await settle()
            yield Msg(go_away=NS(time_left="10s"))
        s.receive = receive
        with pytest.raises(ConnectionResetError):
            await lv._run_session(s)
        told = [t for _at, t in lv._pending_updates]
        assert len(told) == 1 and "window_state" in told[0] and "NOT done" in told[0]
        agent.gate.set()
        await settle(30)
        assert [c[0] for c in agent.calls] == ["open_app"]
    run(go())


# ------------------------------------------------------------------ agent core

def _desk(monkeypatch, front, titles, capture=None):
    """A fake desktop: front[0] is the window in front."""
    monkeypatch.setattr(win32, "target_window", lambda: front[0])
    monkeypatch.setattr(win32, "_title", lambda h: titles[h])
    monkeypatch.setattr(core.actions, "list_windows", lambda: "")
    if capture:
        monkeypatch.setattr(core.uia, "capture", capture)
    done = []
    monkeypatch.setattr(core, "_dispatch", lambda name, args, *a: done.append(name) or f"ok {name}")
    return done


def test_held_action_isnt_done_in_the_window_the_user_switched_to(monkeypatch):
    front = [1]
    done = _desk(monkeypatch, front, {1: "Notepad", 2: "WhatsApp"}, lambda *a: Snapshot("Notepad", [], hwnd=1))

    async def go():
        agent = _agent()
        await agent.observe(with_screenshot=False)
        agent.user_paused()
        front[0] = 2
        agent.paused.clear()
        assert (await agent.call("type_text", {"text": "hi"})).startswith("error: the user switched")
        assert done == []
        assert (await agent.call("hotkey", {"keys": "win+d"})).startswith("ok"), "not aimed at a window"
        front[0] = 1
        await agent.observe(with_screenshot=False, step=2)
        assert (await agent.call("type_text", {"text": "hi"})).startswith("ok")
    run(go())


def test_stop_during_the_screen_read_of_a_click_sticks(monkeypatch):
    agent = _agent()

    def capture(*_a):
        agent.cancel.set()
        return Snapshot("Page", [_button("Sign in")], hwnd=1)
    done = _desk(monkeypatch, [1], {1: "Page"}, capture)
    assert run(agent.call("click_named", {"name": "Sign in"})).startswith("cancelled") and done == []


def test_click_waits_for_a_reading_newer_than_the_request(monkeypatch):
    async def go():
        agent = _agent()
        slow = asyncio.Event()
        reads = [Snapshot("Page", [_button("Loading")], hwnd=1), Snapshot("Page", [_button("Sign in")], hwnd=1)]

        async def run_(fn, *args):
            if fn.__name__ == "work" and len(reads) == 2:
                await slow.wait()  # the screen feed's reading, which began before the button appeared
            return fn(*args)
        agent._run = run_
        _desk(monkeypatch, [1], {1: "Page"}, lambda *a: reads.pop(0))
        monkeypatch.setattr(win32, "list_windows", lambda: pytest.fail("looked in other windows"))
        feed = asyncio.create_task(agent.observe(with_screenshot=False))
        await settle()
        click = asyncio.create_task(agent._resolve_named("click_named", {"name": "Sign in"}))
        await settle()
        slow.set()
        assert (await click)[0] == "click"
        await feed
    run(go())


def test_click_doesnt_trust_the_reading_of_the_window_just_left(monkeypatch):
    front = [1]
    snaps = {1: Snapshot("A", [_button("Settings", 5)], hwnd=1), 2: Snapshot("B", [_button("Settings", 9)], hwnd=2)}
    _desk(monkeypatch, front, {1: "A", 2: "B"}, lambda *a: snaps[front[0]])

    async def go():
        agent = _agent()
        await agent.observe(with_screenshot=False)
        front[0] = 2
        assert (await agent._resolve_named("click_named", {"name": "Settings"}))[1]["element_id"] == 9
    run(go())


def test_typing_approval_is_about_the_window_the_keys_go_to(monkeypatch):
    front, asked = [1], []
    done = _desk(monkeypatch, front, {1: "WhatsApp", 2: "Command Prompt"}, lambda *a: Snapshot("WhatsApp", [], hwnd=1))

    async def go():
        agent = _agent()

        async def ask(reason):
            asked.append(reason)
            return False
        agent._ask = ask
        await agent.observe(with_screenshot=False)
        front[0] = 2
        assert (await agent.call("type_text", {"text": "dir"})).startswith("denied") and "Command Prompt" in asked[0]
        assert done == []
    run(go())


def test_a_refused_save_ends_the_batch():
    assert planner._failed("blocked: the user didn't ask to save")


# ------------------------------------------------------------------ backends, routines

def test_slow_model_is_still_asked_when_the_others_are_out_of_quota(monkeypatch):
    b, asked = _timed(monkeypatch, {"a": (0.12, _ok()), "b": (0.01, _ok())})

    async def go():
        await b.next_actions([])  # b wins: a is slow
        quota = errors.APIError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}})
        real = b.client.aio.models.generate_content

        async def out_of_quota(model, **kw):
            if model == "b":
                asked.append(model)
                raise quota
            return await real(model, **kw)
        b.client.aio.models.generate_content = out_of_quota
        assert (await b.next_actions([])).tool_calls
    run(go())
    assert asked[2] == "b" and asked[-1] == "a", "the slow one last, but not never"


def test_save_that_after_a_slow_app_start_saves_it(tmp_path):
    async def go():
        agent = FakeAgent(results={"open_app": "warning: launched Spotify, but no window has appeared yet"})
        lv, _s = make_voice(tmp_path, agent)
        said = []

        async def reply(text):
            said.append(text)
        await lv.assistant.handle("open_app", {"name": "spotify", "said": "open spotify"}, reply)
        assert lv.assistant.recorder.last_success.steps[0].tool == "open_app"
    run(go())


def test_replay_waits_for_a_cold_app_before_a_shortcut(monkeypatch):
    looks, focused = [None, None, (7, "Spotify")], []
    monkeypatch.setattr(actions, "find_running", lambda n: looks.pop(0))
    monkeypatch.setattr(win32, "focus", lambda h: focused.append(h) or True)
    done = _desk(monkeypatch, [1], {1: "Old"})
    monkeypatch.setattr(core, "_dispatch", lambda name, args, *a: done.append((name, list(focused)))
                        or ("warning: launched Spotify" if name == "open_app" else "ok"))
    wf = workflows.Workflow(name="music", task="open spotify and press space", steps=[
        workflows.Step("open_app", {"name": "spotify"}, None), workflows.Step("hotkey", {"keys": "space"}, None)])
    ok, _report = run(workflows.replay(_agent(), wf, settle=0))
    assert ok and done == [("open_app", []), ("hotkey", [7])]


# ------------------------------------------------------------------ apps

def test_app_list_still_loading_is_not_called_missing(monkeypatch):
    _fake_windows(monkeypatch, [], {})
    monkeypatch.setattr(startapps, "all_apps", lambda timeout=5.0: {})
    monkeypatch.setattr(startapps, "refresh", lambda *a: False)
    monkeypatch.setattr(startapps, "_loading", threading.Event())
    assert "still reading" in actions.open_app("zorbit player")
    monkeypatch.setattr(startapps, "_loading", None)
    assert "no app called" in actions.open_app("zorbit player")


def test_short_name_that_is_really_a_shell_launches_nothing(monkeypatch):
    _fake_windows(monkeypatch, [], {})
    monkeypatch.setattr(win32, "shell_open", lambda *a: pytest.fail("launched"))
    monkeypatch.setattr(startapps, "all_apps", lambda timeout=5.0: {
        "registry editor": ("Registry Editor", "x\\regedit.exe"), "zapper": ("Zapper", "x\\cmd.exe")})
    assert "'Registry Editor'" in actions.open_app("registry")
    assert "command shell" in actions.open_app("zapper")


@pytest.mark.parametrize("title, found", [
    ("YouTube Music - Home", True), ("Despacito - YouTube Music", True), ("YouTube Music - Google Chrome", False),
    ("YouTube Music - Google Chrome (Incognito)", False), ("YouTube Music \u2014 Mozilla Firefox Private Browsing", False)])
def test_open_web_app_is_found_by_any_page_title(monkeypatch, title, found):
    _fake_windows(monkeypatch, [(1, title)], {1: "chrome.exe"})
    assert bool(actions.find_running("youtube music")) == found


# ------------------------------------------------------------------ what counts as asking

@pytest.mark.parametrize("line", [
    "save मत करना", "save na karna", "सेव न करना", "save karna mat", "bina save kiye", "बिना सेव किए", "सेव नहीं कीजिए",
    "Write my savings plan", "turn on battery saver", "open my saved passwords", "don't press ctrl s",
    "press_keys {'keys': 'ctrl+s'}", "don\u2019t save it"])
def test_not_a_request_to_save(line):
    assert blocked(line, *SAVE)


@pytest.mark.parametrize("line", [
    "save karo na", "सेव कर दो ना", "फाइल सेव नहीं किया, सेव कर दो", "save nahi huyi, save karo", "make sure it's saved",
    "press ctrl s", "control S dabao", "don't save\nok now save it"])
def test_a_request_to_save(line):
    assert blocked(line, *SAVE) is None


@pytest.mark.parametrize("line", ["Chrome minimize करो, close मत करना", "क्लोज़ मत करो", "band na karna", "shut up",
                                  "यह टैब बंद करो", "ये tab बंद कर दो", "yeh tab band karo"])
def test_not_a_request_to_close_the_window(line):
    assert blocked(line, *CLOSE)


@pytest.mark.parametrize("line", ["shut Notepad", "बंद नहीं कर पा रहा, तुम बंद कर दो", "क्लोज़ कर दो",
                                  "close karo nahi to hang ho jayega", "टैब नहीं, पूरी विंडो बंद करो"])
def test_a_request_to_close_the_window(line):
    assert blocked(line, *CLOSE) is None


def test_naming_the_shortcut_is_asking_for_it():
    assert blocked("press alt F4", "hotkey", {"keys": "alt+f4"}) is None
    assert blocked("press control W", "hotkey", {"keys": "ctrl+w"}) is None
    assert blocked("press ctrl s", "hotkey", {"keys": "ctrl+w"})


def test_describing_the_minimized_window_keeps_the_close_request():
    assert blocked(rule_text("close Notepad\nthe minimized one", "close the minimized Notepad"), *CLOSE) is None
    assert blocked(rule_text("close this\nminimize this", "close this"), *CLOSE)


def test_work_that_ends_in_a_question_is_still_work():
    assert not is_chat_only("Launch Spotify and ask the user what to listen to")
    assert not is_chat_only("Draft an email to Rahul and ask the user what to say")
    assert is_chat_only("Ask the user what they want")
