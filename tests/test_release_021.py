"""Bugs found by the review before v0.2.1 (nothing real is touched)."""

import asyncio
import sys
import time
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("PySide6")

from hallflame.agent import core
from hallflame.agent.backends import ToolCall, Turn
from hallflame.agent.planner import Planner
from hallflame.executor import syscursor, win32
from hallflame.perception import private


# ---------------------------------------------------------------- the pointer


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(sys.argv)


class FakePointer:
    def __init__(self):
        self.log, self.works = [], True

    def show(self, state):
        if state is None and not self.works:
            return False
        if not self.log or self.log[-1] != state:
            self.log.append(state)
        return True


@pytest.fixture
def layer(app, monkeypatch):
    from hallflame.overlay.drawings import DrawLayer

    fake = FakePointer()
    lay = DrawLayer(fake)
    lay.at, lay.fake = [500, 400], fake
    monkeypatch.setattr(win32, "gliding", False)
    monkeypatch.setattr(win32, "last_set", None)
    monkeypatch.setattr(lay, "_pointer", lambda: tuple(lay.at))
    yield lay
    lay._timer.stop()
    lay.hide()


def test_shard_returns_with_the_next_keyboard_action_after_a_nudge(layer):
    layer._set_companion("working")
    layer.at[0] += 12  # not enough to pause the task
    layer._tick()
    assert layer.fake.log[-1] is None
    layer._on_status("Pressing ctrl+t")
    assert layer.fake.log[-1] == "working"


def test_done_leaves_a_pointer_you_took_alone(layer):
    layer._set_companion("working")
    layer.at[0] += 200
    layer._tick()
    layer._set_companion("trouble", "Couldn't type")
    layer._set_companion("done")
    assert layer._comp_state == "done" and layer.fake.log[-1] is None
    layer._set_companion("working")  # something new starts
    assert layer.fake.log[-1] == "working"


def test_own_pointer_is_tried_again_until_windows_takes_it(layer):
    layer._set_companion("working")
    layer.fake.works = False
    layer._set_companion("off")
    assert not layer.isVisible() and layer._timer.isActive() and layer.fake.log[-1] == "working"
    layer._tick()
    assert layer._timer.isActive()
    layer.fake.works = True
    layer._tick()
    assert layer.fake.log[-1] is None and not layer._timer.isActive()


@pytest.fixture
def windows(monkeypatch, tmp_path):
    calls = NS(restored=0, ok=True, restores=True)
    monkeypatch.setattr(syscursor, "marker", lambda: tmp_path / "pointer-changed")

    def spi(*_a):
        calls.restored += 1
        return calls.restores

    monkeypatch.setattr(syscursor, "_user32", NS(SystemParametersInfoW=spi, DestroyCursor=lambda h: 1,
                                                 SetSystemCursor=lambda h, r: calls.ok))
    monkeypatch.setattr(syscursor, "_make", lambda *_a: 1)
    return calls


def test_a_failed_restore_is_remembered(windows):
    p = syscursor.SystemPointer(lambda s: (b"", 40, (3, 3)))
    assert p.show("working") is True
    windows.restores = False
    assert p.show(None) is False and p.state == "working"
    windows.ok = False
    assert p.show("done") is False, "neither changed nor put back"
    windows.restores = True
    assert p.show(None) is True and not syscursor.marker().exists()


def test_a_second_hallflame_leaves_a_working_ones_pointer_alone(windows):
    p = syscursor.SystemPointer(lambda s: (b"", 40, (3, 3)))
    p.show("working")  # (this process owns the shard, and it's alive)
    assert syscursor.restore(only_if_left=True) is False and windows.restored == 0
    pid, started = syscursor.marker().read_text().split()[:2]
    syscursor.marker().write_text(f"{pid} {int(started) - 5}\n")  # that id belongs to another process now
    assert syscursor.restore(only_if_left=True) is True


# ---------------------------------------------------------------- explained out loud


class Session:
    def __init__(self):
        self.sent, self.texts = [], []

    async def send_tool_response(self, function_responses):
        self.sent += function_responses

    async def send_client_content(self, turns, turn_complete):
        self.texts.append(turns.parts[0].text)


@pytest.fixture
def voice(monkeypatch):
    from hallflame.voice import live

    monkeypatch.setattr(live, "EXPLAIN_AFTER", 0.05)
    flag = lambda: NS(on=False, is_set=lambda: False)  # noqa: E731
    agent = NS(task_running=True, cancel=flag(), stopped=flag())
    lv = live.LiveVoice(NS(echo_guard=True, screen_feed=True, talk="silent"), NS(agent=agent, active=0, busy=True))
    lv._session = Session()
    lv.call = NS(id="t1", name="do_task", args={"task": "send hi to A, B and C"})
    lv._long = (lv._session, lv.call)
    return lv


def test_every_approval_is_asked_for_out_loud(voice):
    async def go():
        for i in range(6):  # the same words each time, more often than remarks are allowed
            if i == 0:
                voice.explain("Click didn't work", "covered")  # about to be said: the question goes first
            voice.ask_for_ok('click "Send"')
            await asyncio.sleep(0.5)
            voice.recovered()
    asyncio.run(go())
    said = [r.response["update"] for r in voice._session.sent]
    assert len(said) == 6 and all('click "Send"' in s for s in said)


def test_approval_after_a_reconnect_is_asked_as_a_message_unless_answered(voice):
    async def go():
        old, voice._session = voice._session, Session()
        voice.ask_for_ok('click "Send"')
        await asyncio.sleep(0.5)
        assert not old.sent and not voice._session.sent and 'click "Send"' in voice._session.texts[0]
        voice._session = None  # between two connections: it waits...
        voice.ask_for_ok('click "Post"')
        await asyncio.sleep(0.5)
        assert len(voice._pending_updates) == 1
        voice.recovered()  # ...and is dropped once you've clicked
        assert not voice._pending_updates
    asyncio.run(go())


def test_nothing_is_explained_after_stop(voice):
    async def go():
        voice.explain("Click didn't work", "gone")
        voice.assistant.agent.cancel.is_set = lambda: True
        await asyncio.sleep(0.15)
    asyncio.run(go())
    assert not voice._session.sent


# ---------------------------------------------------------------- "nothing changed" only when it's true


def _plan(batches, screens):
    troubles, texts = [], []

    class Agent:
        mode, task_running, steps = "do", False, []
        status = lambda *_a: None  # noqa: E731
        blocked = clear_drawings = lambda *_a: None  # noqa: E731
        take_instructions = lambda *_a: []  # noqa: E731
        on_trouble = lambda _s, label, why: troubles.append(label)  # noqa: E731

        async def observe(self, **_k):
            return core.Observation(screens.pop(0), None)

        async def call(self, name, args):
            return "clicked"

    class Backend:
        name = "fake"

        async def next_actions(self, history):
            texts.append(history[-1].text)
            calls = batches.pop(0) if batches else [("done", {"summary": "x"})]
            return Turn(role="model", tool_calls=[ToolCall("1", n, a) for n, a in calls])

    asyncio.run(Planner(Agent(), Backend())._run("t"))
    return troubles, texts


PLUS = ("click", {"element_id": 4})


def test_three_clicks_in_one_go_that_worked_are_no_problem():
    troubles, texts = _plan([[PLUS, PLUS, PLUS]], ["qty 1", "qty 4"])
    assert not troubles and "WARNING" not in texts[-1]


def test_three_steps_without_any_change_are():
    troubles, texts = _plan([[PLUS], [PLUS], [PLUS]], ["same"] * 4)
    assert troubles == ["Not working"] and "WARNING" in texts[-1]
    troubles, texts = _plan([[PLUS], [PLUS], [PLUS]], ["same"] * 3 + ["now it moved"])
    assert not troubles and "WARNING" not in texts[-1]


def test_no_change_is_seen_although_only_some_steps_have_a_picture():
    bare = f"same\n{core.NO_PICTURE} — ask for one)"
    troubles, texts = _plan([[PLUS]] * 3, [bare, bare, "same", bare])
    assert troubles == ["Not working"] and "WARNING" in texts[-1]


def test_waiting_three_times_isnt_a_failure():
    wait = ("wait", {"seconds": 5})
    troubles, texts = _plan([[wait], [wait], [wait]], ["loading"] * 4)
    assert not troubles and "WARNING" in texts[-1], "the planner still learns that it doesn't help"


# ---------------------------------------------------------------- private apps and passwords


def _agent(monkeypatch, asked=None, answer=False):
    async def ask(reason):
        asked.append(reason)
        return answer

    agent = core.Agent(ask, lambda _s: None)
    agent.task_text = "type hunter2"
    ran = []
    monkeypatch.setattr(core, "_dispatch", lambda name, args, *_a: ran.append(name) or f"{name} ok")
    monkeypatch.setattr(core, "_init_com", lambda: None)
    return agent, ran


@pytest.mark.parametrize("name,args", [("click_named", {"name": "Copy"}), ("type_named", {"field": "x", "text": "y"}),
                                       ("hotkey", {"keys": "ctrl+a"}), ("type_text", {"text": "y"})])
def test_private_app_in_front_is_never_acted_in_nor_another_window_instead(monkeypatch, name, args):
    agent, ran = _agent(monkeypatch, [])
    monkeypatch.setattr(private, "is_private", lambda _h: True)

    async def never(*_a):
        raise AssertionError("looked for it elsewhere")

    monkeypatch.setattr(agent, "_resolve_named", never)
    assert asyncio.run(agent.call(name, args)) == private.REFUSED and not ran


@pytest.mark.parametrize("keys", ["alt+f4", "Alt + Tab", "win+d", "ctrl+t", "Ctrl+Shift+Tab", "playpause"])
def test_keys_that_only_switch_or_close_windows_still_work_there(keys):
    assert not core._acts_in_app("hotkey", {"keys": keys}) and core._acts_in_app("hotkey", {"keys": "ctrl+v"})


def test_typing_into_a_focused_password_box_asks_first(monkeypatch):
    asked = []
    agent, ran = _agent(monkeypatch, asked)
    monkeypatch.setattr(private, "is_private", lambda _h: False)
    monkeypatch.setattr(core, "_is_password", lambda control: True)
    out = asyncio.run(agent.call("type_text", {"text": "hunter2"}))
    assert asked == ["type into a password field"] and out.startswith("denied") and not ran


def test_a_list_read_before_the_app_became_private_is_not_sent(monkeypatch):
    from hallflame.voice.screenfeed import ScreenFeed

    feed, s = ScreenFeed(NS()), Session()
    snap = NS(hwnd=7, window_title="WhatsApp", elements={1: "chat"})
    feed._unsent = (snap, "Window: WhatsApp")
    feed.forget()
    assert feed._unsent is None
    monkeypatch.setattr(private, "is_private", lambda h: h == 7)
    asyncio.run(feed._send_digest(s, snap, "Window: WhatsApp"))
    assert not s.texts


# ---------------------------------------------------------------- no microphone, no speakers


def test_without_audio_devices_it_runs_and_finds_them_later(voice, monkeypatch):
    from hallflame.voice import live

    class Stream:
        def __init__(self, **k):
            if not dev.there:
                raise OSError("no device")

        start = stop = close = lambda self: None  # noqa: E731

    dev = NS(there=False)
    monkeypatch.setitem(sys.modules, "sounddevice", NS(
        RawInputStream=Stream, RawOutputStream=Stream, _terminate=lambda: None, _initialize=lambda: None))
    monkeypatch.setattr(live, "AUDIO_LOOK", 0.15)
    monkeypatch.setattr(live, "_audio_devices", lambda: (dev.there, dev.there))
    found, states = [], []
    voice._on_mic, voice._on_voice_state = found.append, states.append

    async def go():
        task = asyncio.create_task(voice._keep_audio())
        await asyncio.sleep(0.25)
        assert found == [False] and states == ["listening"]
        voice.player.write(b"\0\0" * 1000)
        assert not voice.player.playing, "sound nobody can hear must not count as speaking"
        dev.there = True
        await asyncio.sleep(0.4)
        assert found == [False, True] and not voice.player.silent
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert voice._mic is None

    asyncio.run(go())


def test_a_working_mic_is_left_alone_while_there_are_no_speakers(voice, monkeypatch):
    from hallflame.voice import live

    opened = []

    class Mic:
        def __init__(self, **k):
            opened.append(1)

        start = stop = close = lambda self: None  # noqa: E731

    def no_speakers(**_k):
        raise OSError("no output")

    monkeypatch.setitem(sys.modules, "sounddevice", NS(
        RawInputStream=Mic, RawOutputStream=no_speakers, _terminate=lambda: None, _initialize=lambda: None))
    monkeypatch.setattr(live, "AUDIO_LOOK", 0.0)
    monkeypatch.setattr(live, "AUDIO_RETRY", 0.0)
    devices = [1, 0]
    monkeypatch.setattr(live, "_audio_devices", lambda: tuple(devices))

    async def go():
        task = asyncio.create_task(voice._keep_audio())
        await asyncio.sleep(1.2)
        assert len(opened) == 1 and voice.player.silent
        devices[1] = 1  # something was plugged in
        await asyncio.sleep(1.1)
        assert len(opened) == 2
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())


def test_a_broken_audio_system_is_said_and_tried_again(voice, monkeypatch):
    from hallflame.voice import live

    monkeypatch.setitem(sys.modules, "sounddevice", None)  # importing it fails
    found = []
    voice._on_mic = found.append

    async def go():
        task = asyncio.create_task(voice._keep_audio())
        await asyncio.sleep(0.2)
        assert found == [False] and voice.player.silent and not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    monkeypatch.setattr(live, "AUDIO_LOOK", 0.05)
    asyncio.run(go())


def test_approval_is_asked_though_the_server_withdrew_the_call(voice):
    voice._pending_calls.add("t1")
    voice._cancelled.add("t1")
    voice._quiet_until = 0.0

    async def go():
        voice.ask_for_ok('click "Send"')
        await asyncio.sleep(0.5)
    asyncio.run(go())
    assert not voice._session.sent and 'click "Send"' in voice._session.texts[0]


def test_late_stopped_leaves_your_pointer_alone(layer):
    layer._set_companion("working")
    layer._set_companion("stopped")
    layer._comp_until = 0
    layer._tick()
    layer._set_companion("stopped")  # the model call returned at last
    assert layer.fake.log[-1] is None and layer._comp_state == "idle"


def test_own_pointer_is_tried_again_while_the_glow_shows(layer):
    layer._set_glow(True)
    layer._set_companion("working")
    layer.fake.works = False
    layer._set_companion("paused")
    layer.fake.works = True
    layer._tick()
    assert layer.fake.log[-1] is None


def test_pill_says_no_mic(app):
    from hallflame.overlay.presence import TIPS, WORDS, Presence
    from hallflame.overlay.window import STATE_COLORS

    p = Presence()
    p.no_mic = True
    assert p.state(time.monotonic()) == "nomic" and WORDS["nomic"] == "No mic"
    assert set(WORDS) == set(TIPS) == set(STATE_COLORS)
    p.task = True
    assert p.state(time.monotonic()) == "working"
