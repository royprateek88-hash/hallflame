"""The mouse pointer as hallflame's shard, and problems explained out loud (nothing real is touched)."""

import asyncio
import sys
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("PySide6")

from hallflame.executor import syscursor, win32


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(sys.argv)


class FakePointer:
    def __init__(self):
        self.log = []

    def show(self, state):
        if not self.log or self.log[-1] != state:
            self.log.append(state)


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


# ---------------------------------------------------------------- when the pointer is the shard


def test_pointer_is_the_shard_only_while_hallflame_works(layer):
    layer._set_companion("working")
    layer._tick()
    assert layer.fake.log[-1] == "working"
    layer._set_companion("idle")
    assert layer.fake.log[-1] == "done"
    layer._comp_until = 0
    layer._tick()
    assert layer.fake.log[-1] is None, "then your own pointer"


def test_moving_the_mouse_gives_your_pointer_back(layer, monkeypatch):
    layer._set_companion("working")
    layer.at[0] += 3  # a nudge of the desk isn't you taking over
    layer._tick()
    assert layer.fake.log[-1] == "working"
    layer.at[0] += 40
    layer._tick()
    assert layer.fake.log[-1] is None
    assert layer._companion_visible(layer._comp_since), "the word stays: it's still working"
    monkeypatch.setattr(win32, "gliding", True)  # hallflame flies it again
    layer.at[0] += 200
    layer._tick()
    assert layer.fake.log[-1] == "working"
    monkeypatch.setattr(win32, "gliding", False)  # landed where hallflame put it
    layer.at[0] += 200
    monkeypatch.setattr(win32, "last_set", tuple(layer.at))
    layer._tick()
    assert layer.fake.log[-1] == "working"


def test_pause_and_quit_restore_the_pointer(layer):
    layer._set_companion("working")
    layer._set_companion("paused")
    assert layer.fake.log[-1] is None
    layer._set_companion("working")
    layer.restore_pointer()
    assert layer.fake.log[-1] is None
    layer._set_companion("done")
    assert layer.fake.log[-1] is None, "nothing changes it after quitting"


def test_trouble_shows_then_goes_on_working(layer):
    layer._set_companion("working")
    layer._set_companion("trouble", "Click didn't work")
    assert (layer._comp_state, layer._comp_label) == ("error", "Click didn't work")
    layer._comp_until = 0
    layer._tick()
    assert layer._comp_state == "working" and layer.fake.log[-1] == "working"
    layer._set_companion("trouble", "Click didn't work")
    layer._on_status('Clicking "Save"')  # the next try
    assert (layer._comp_state, layer._comp_label) == ("working", "Clicking")
    layer._set_companion("trouble", "Couldn't type")
    layer._set_companion("idle")
    assert layer._comp_state == "done", "it got there in the end"


# ---------------------------------------------------------------- changing Windows' pointer safely


@pytest.fixture
def windows(monkeypatch, tmp_path):
    calls = NS(set=[], restored=0, ok=True)
    monkeypatch.setattr(syscursor, "marker", lambda: tmp_path / "pointer-changed")

    def spi(*_a):
        calls.restored += 1
        return 1

    monkeypatch.setattr(syscursor, "_user32", NS(SystemParametersInfoW=spi, DestroyCursor=lambda h: 1,
                                                 SetSystemCursor=lambda h, r: calls.set.append(r) or calls.ok))
    monkeypatch.setattr(syscursor, "_make", lambda *_a: 1)
    return calls


def test_shard_replaces_the_pointer_and_leaves_a_marker_until_restored(windows):
    p = syscursor.SystemPointer(lambda s: (b"", 40, (3, 3)))
    p.show("working")
    p.show("working")
    assert windows.set == list(syscursor.ROLES) and syscursor.marker().exists()
    p.show(None)
    p.show(None)
    assert windows.restored == 1 and not syscursor.marker().exists() and p.state is None


def test_a_pointer_that_cant_be_changed_is_left_alone(windows):
    windows.ok = False
    p = syscursor.SystemPointer(lambda s: (b"", 40, (3, 3)))
    p.show("working")
    assert p.state is None and windows.restored == 1 and not syscursor.marker().exists()
    for _ in range(5):
        p.show("done")
    assert len(windows.set) == syscursor.MAX_FAILS, "not tried again and again"


def test_leftover_shard_is_restored_only_if_hallflame_left_it(windows):
    assert not syscursor.restore(only_if_left=True) and windows.restored == 0
    syscursor.marker().write_text("x")
    assert syscursor.restore(only_if_left=True) and windows.restored == 1


# ---------------------------------------------------------------- what went wrong, in words


def test_failed_actions_get_a_label_and_internal_ones_dont():
    from hallflame.agent.core import _trouble

    assert _trouble("click", {}, "error: [3] Button is gone from the screen") == "Click didn't work"
    assert _trouble("type_text", {}, "error: nothing typeable is focused") == "Couldn't type"
    assert _trouble("click", {}, 'clicked Button "Save"') == ""
    assert _trouble("click", {}, "error: no element [9] on screen now") == ""
    assert _trouble("click", {}, "error: guide mode — don't act yourself.") == ""
    assert _trouble("hotkey", {}, "denied: the user did not approve") == ""


class Session:
    def __init__(self):
        self.sent = []

    async def send_tool_response(self, function_responses):
        self.sent += function_responses


@pytest.fixture
def voice(monkeypatch):
    from hallflame.voice import live

    monkeypatch.setattr(live, "EXPLAIN_AFTER", 0.05)
    agent = NS(task_running=True)
    lv = live.LiveVoice(NS(echo_guard=True, screen_feed=True, talk="silent"), NS(agent=agent, active=0, busy=True))
    lv._session = Session()
    lv.call = NS(id="t1", name="do_task", args={"task": "fill the form"})
    lv._long = (lv._session, lv.call)
    return lv


def test_a_lasting_problem_is_explained_once_without_ending_the_task(voice):
    async def go():
        voice.explain("Click didn't work", "the button is greyed out")
        await asyncio.sleep(0.1)
        voice.explain("Click didn't work", "the button is greyed out")
        await asyncio.sleep(0.1)
    asyncio.run(go())
    sent = voice._session.sent
    assert len(sent) == 1 and sent[0].id == "t1" and sent[0].will_continue is True
    assert "greyed out" in sent[0].response["update"]


def test_a_problem_solved_at_once_is_not_talked_about(voice):
    async def go():
        voice.explain("Click didn't work", "covered by a popup")
        await asyncio.sleep(0.01)
        voice.recovered()
        await asyncio.sleep(0.1)
    asyncio.run(go())
    assert not voice._session.sent


def test_nothing_is_said_after_the_task_answered_or_the_connection_changed(voice):
    async def go():
        voice.explain("Click didn't work", "gone")
        await voice._replier(voice._session, voice.call)("failed: gave up")
        await asyncio.sleep(0.1)
        voice.explain("Click didn't work", "gone")
        await asyncio.sleep(0.1)
        old = voice._session
        assert [r.will_continue for r in old.sent] == [None], "only the final answer"
        voice._long, voice._session = (old, voice.call), Session()  # reconnected meanwhile
        voice.explain("Couldn't type", "no field")
        await asyncio.sleep(0.1)
        assert len(old.sent) == 1 and not voice._session.sent
    asyncio.run(go())


def test_a_needed_ok_is_asked_for_out_loud(voice):
    async def go():
        voice.ask_for_ok('click "Send"')
        await asyncio.sleep(0.5)
    asyncio.run(go())
    assert 'click "Send"' in voice._session.sent[0].response["update"]


# ---------------------------------------------------------------- answers you asked for


@pytest.mark.parametrize("args,result,spoken", [
    ({"task": "send it"}, "done: sent", False),  # you can see that it happened
    ({"task": "send it, tell me the number", "answer": True}, "done: sent, number 4471", True),
    ({"question": "usd to inr"}, "done: 93.52", True),
    ({"task": "send it"}, "failed: no such button", True)])
def test_a_finished_task_is_only_spoken_when_you_asked_for_the_answer(voice, args, result, spoken):
    from google.genai import types

    voice.call.args = args
    voice.call.name = "research" if "question" in args else "do_task"
    asyncio.run(voice._replier(voice._session, voice.call)(result))
    sent = voice._session.sent[0]
    want = types.FunctionResponseScheduling.WHEN_IDLE if spoken else types.FunctionResponseScheduling.SILENT
    assert sent.scheduling == want and sent.response["result"] == result
    assert ("next" in sent.response) == ("answer" in args or "question" in args)
