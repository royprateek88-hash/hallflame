"""Voice loop and tool dispatch (group A fixes): fakes only, no desktop, no network."""

import asyncio
import io
import time

import numpy as np
import pytest

from hallflame.perception.uia import Element, Snapshot
from test_brain import FakeAgent, ScriptedBackend


def run(coro):
    return asyncio.run(coro)


class Msg:
    def __init__(self, **kw):
        for k in ("session_resumption_update", "go_away", "tool_call_cancellation", "data", "tool_call",
                  "server_content"):
            setattr(self, k, kw.get(k))


class NS:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def sc(**kw):
    base = dict(interrupted=None, input_transcription=None, output_transcription=None, turn_complete=None)
    base.update(kw)
    return NS(**base)


class FC:
    def __init__(self, id_, name, args=None):
        self.id, self.name, self.args = id_, name, dict(args or {})


def calls(*fcs):
    return Msg(tool_call=NS(function_calls=list(fcs)))


def cancel(*ids):
    return Msg(tool_call_cancellation=NS(ids=list(ids)))


class Session:
    def __init__(self):
        self.responses, self.texts, self.video = [], [], 0

    async def send_tool_response(self, function_responses):
        self.responses += function_responses

    async def send_client_content(self, turns, turn_complete):
        self.texts.append((turns.parts[0].text, turn_complete))

    async def send_realtime_input(self, video=None, audio=None):
        self.video += 1


class SlowAgent(FakeAgent):
    """Actions wait for `gate` so a test can act while a command is 'running'."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.gate = asyncio.Event()
        self.acting = asyncio.Event()

    async def call(self, name, args):
        self.calls.append((name, dict(args)))
        await self.gate.wait()
        return self.results.get(name, f"ok {name}")


def make_voice(tmp_path, agent=None):
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Store
    from hallflame.voice.live import LiveVoice

    agent = agent or FakeAgent()
    assistant = Assistant(agent, Planner(agent, ScriptedBackend([])), Store(tmp_path))
    settings = NS(echo_guard=True, screen_feed=True, talk="silent")
    lv = LiveVoice(settings, assistant)
    assistant.look_after = None  # no screen reading in these tests
    assistant._front = lambda: (None, "")
    s = Session()
    lv._session = s
    lv._calls = asyncio.Queue()
    return lv, s


async def settle(n=10):
    for _ in range(n):
        await asyncio.sleep(0)


# ------------------------------------------------------------------ dispatch off the receive loop

def test_tool_calls_run_off_the_receive_loop_and_cancelled_ones_never_run(tmp_path):
    async def go():
        agent = SlowAgent()
        lv, s = make_voice(tmp_path, agent)
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        a = FC("a", "window_state", {"action": "minimize", "said": "minimize this"})
        b = FC("b", "switch_to", {"title": "Excel", "said": "go to excel"})
        t0 = time.monotonic()
        await lv._handle(s, calls(a, b))
        assert time.monotonic() - t0 < 0.05, "the receive loop must not wait for the action"
        await settle()
        assert agent.calls == [("window_state", {"action": "minimize"})], "a is running"
        assert not lv._can_talk(), "a tool call is pending: no screen update may interrupt"
        await lv._handle(s, cancel("a", "b"))  # read while a still runs
        agent.gate.set()
        await settle(30)
        assert [c[0] for c in agent.calls] == ["window_state"], "b was cancelled before it started"
        assert s.responses == [] and s.texts == [], "never answer (or announce) a cancelled instant call"
        assert not lv._pending_calls and not lv._cancelled, "no ids leak"

        # the model re-issues the call it saw cancelled: it already ran, so it isn't run again
        await lv._handle(s, calls(FC("a2", "window_state", {"action": "minimize", "said": "minimize it"})))
        await settle(30)
        assert len(agent.calls) == 1
        assert s.responses[-1].id == "a2" and s.responses[-1].response["result"].startswith("already done")
        # ...but a deliberate repeat later is a new command
        lv._redone = {k: (at - 5, ran) for k, (at, ran) in lv._redone.items()}
        await lv._handle(s, calls(FC("a3", "window_state", {"action": "minimize"})))
        await settle(30)
        assert len(agent.calls) == 2 and s.responses[-1].id == "a3"
        worker.cancel()
    run(go())


def test_cancel_after_the_answer_is_remembered_for_a_reissue(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, calls(FC("x", "close_window", {"said": "close this"})))
        await settle(30)
        assert [r.id for r in s.responses] == ["x"]
        await lv._handle(s, cancel("x"))
        await lv._handle(s, calls(FC("y", "close_window", {"said": "close it"})))
        await settle(30)
        assert len(lv.assistant.agent.calls) == 1, "closing again would close the NEXT window"
        assert s.responses[-1].response["result"].startswith("already done")
        worker.cancel()
    run(go())


def test_stop_is_handled_at_once_and_drops_queued_commands(tmp_path):
    async def go():
        agent = SlowAgent()
        lv, s = make_voice(tmp_path, agent)
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, calls(FC("1", "scroll", {"direction": "down"}), FC("2", "scroll", {"direction": "up"})))
        await settle()
        await lv._handle(s, calls(FC("3", "stop_task")))
        ids = [r.id for r in s.responses]
        assert ids == ["2", "3"], "the queued call is answered 'cancelled' and stop answers at once"
        assert s.responses[0].response["result"].startswith("cancelled")
        assert agent.cancel.is_set()
        agent.gate.set()
        await settle(30)
        assert [c[1]["direction"] for c in agent.calls] == ["down"]
        worker.cancel()
    run(go())


def test_model_turn_blocks_screen_updates_until_it_ends(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        assert lv._can_talk()
        await lv._handle(s, Msg(server_content=sc(output_transcription=NS(text="Sure"))))
        assert not lv._can_talk(), "the model is mid-turn"
        await lv._handle(s, Msg(server_content=sc(turn_complete=True)))
        assert lv._can_talk()
        await lv._handle(s, Msg(data=b"\x00\x00" * 10))
        assert not lv._can_talk()
        await lv._handle(s, Msg(server_content=sc(interrupted=True)))
        assert lv._can_talk(), "an interrupted turn is over too (else the feed would stop for good)"
    run(go())


def test_session_start_resets_per_connection_state(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        lv._cancelled.add("old")
        lv._pending_calls.add("old")
        lv._turn_at = time.monotonic()
        lv.echo.barged_in = True
        lv._pending_updates.append((time.monotonic() - 1000, "ancient result"))
        lv._pending_updates.append((time.monotonic(), "do_task finished: done: saved"))

        new = Session()

        async def stop_soon():
            await asyncio.sleep(0.05)
            raise ConnectionResetError("test over")
        lv._send_mic = lv._typed = lv._receive = lambda _s: stop_soon()
        lv.feed.run = lambda _s: asyncio.sleep(10)
        with pytest.raises(ConnectionResetError):
            await lv._run_session(new)
        assert not lv._cancelled and not lv._pending_calls and lv._turn_at is None
        assert lv.echo.barged_in is False, "a hush before a drop must not mute the next session"
        assert new.texts == [("do_task finished: done: saved", True)], "fresh results replayed, stale dropped"
    run(go())


# ------------------------------------------------------------------ results while reconnecting

def test_results_finishing_during_a_reconnect_are_told_later(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        lv._session = None
        await lv._replier(s, FC("t", "do_task"))("done: opened Spotify")
        assert lv._pending_updates and "opened Spotify" in lv._pending_updates[0][1]
        new = Session()
        await lv._flush_updates(new)
        assert len(new.texts) == 1 and "opened Spotify" in new.texts[0][0] and new.texts[0][1] is True
        assert not lv._pending_updates
    run(go())


# ------------------------------------------------------------------ barge-in / hush

def test_hush_sticks_until_the_turn_ends(tmp_path):
    async def go():
        lv, s = make_voice(tmp_path)
        chunk = b"\x10\x00" * 2400
        await lv._handle(s, Msg(data=chunk))
        assert lv.player.pending_seconds > 0
        lv.hush()
        lv.player.last_audio = time.monotonic() - 5  # long after playback went quiet
        await lv._handle(s, Msg(data=chunk))
        assert lv.player.pending_seconds == 0, "the rest of the cut-off reply must not resume"
        assert lv.echo.barged_in
        await lv._handle(s, Msg(server_content=sc(turn_complete=True)))
        await lv._handle(s, Msg(data=chunk))
        assert lv.player.pending_seconds > 0, "the next reply plays"
    run(go())


# ------------------------------------------------------------------ mic

def test_stale_mic_audio_is_not_replayed_after_a_reconnect(tmp_path):
    async def go():
        from hallflame.voice import live

        lv, s = make_voice(tmp_path)
        lv._mic_q = asyncio.Queue(maxsize=3)
        now = time.monotonic()
        for i in range(4):
            lv._queue_mic(now - 10 + i, bytes([i]))
        assert [lv._mic_q._queue[i][1] for i in range(3)] == [b"\x01", b"\x02", b"\x03"], "oldest dropped"
        lv._mic_q = asyncio.Queue(maxsize=5)
        lv._queue_mic(now - live.MIC_MAX_AGE - 1, b"old")
        lv._queue_mic(time.monotonic(), b"new")
        sent = []

        class Mic:
            async def send_realtime_input(self, audio):
                sent.append(audio.data)
        task = asyncio.create_task(lv._send_mic(Mic()))
        await settle()
        task.cancel()
        assert sent == [b"new"]
    run(go())


def test_voice_state_updates_while_muted_and_after_a_task(tmp_path):
    states = []
    lv, _s = make_voice(tmp_path)
    lv._on_voice_state = states.append
    lv._loop = None
    indata = np.zeros(1600, dtype=np.int16).tobytes()
    lv.player.write(b"\x10\x00" * 24000)
    lv.muted = True
    lv._mic_callback(indata, 1600, None, None)
    lv.player.flush()
    lv.player.last_audio = 0.0
    lv._mic_callback(indata, 1600, None, None)
    assert states == ["speaking", "listening"], "muting must not freeze the orb on 'speaking'"
    lv.assistant.agent.task_running = True
    lv._mic_callback(indata, 1600, None, None)
    lv.assistant.agent.task_running = False
    lv._mic_callback(indata, 1600, None, None)
    assert states[-1] == "listening" and len(states) == 3, "re-sent once the task's own state is gone"


# ------------------------------------------------------------------ screen feed

def _jpeg(color):
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(b, "JPEG")
    return b.getvalue()


class FeedAgent:
    task_running = False

    def __init__(self, snaps):
        self.snaps = list(snaps)
        self.observed = 0
        self.last_snapshot = None

    async def observe(self, with_screenshot=True):
        from hallflame.agent.core import Observation

        self.observed += 1
        self.last_snapshot = self.snaps.pop(0) if len(self.snaps) > 1 else self.snaps[0]
        return Observation("x", _jpeg((255, 255, 255)))


def test_screen_feed_waits_for_a_quiet_moment_and_skips_unchanged_screens(monkeypatch):
    from hallflame.voice import screenfeed
    from hallflame.voice.screenfeed import ScreenFeed

    monkeypatch.setattr(screenfeed, "INTERVAL", 0.01)
    monkeypatch.setattr(screenfeed, "REREAD", 60)
    snap = Snapshot("Notepad", [Element(1, "ButtonControl", "Save", (0, 0, 1, 1), None)], hwnd=1)
    agent = FeedAgent([snap])
    peeks = []

    async def peek():
        peeks.append(1)
        return _jpeg((255, 255, 255))

    async def go():
        feed, s = ScreenFeed(agent, peek=peek), Session()
        talk = {"ok": False}
        feed.can_talk = lambda: talk["ok"]
        task = asyncio.create_task(feed.run(s))
        await asyncio.sleep(0.15)
        assert agent.observed == 1, "unchanged picture: the element tree isn't read again"
        assert peeks, "the cheap picture check ran instead"
        assert s.texts == [] and feed._unsent is not None, "held while the model is mid-turn"
        talk["ok"] = True
        await asyncio.sleep(0.05)
        assert len(s.texts) == 1 and s.texts[0][1] is False and feed.shown is snap
        busy = {"on": True}
        feed.busy = lambda: busy["on"]
        feed.poke()
        await asyncio.sleep(0.05)
        assert agent.observed == 1, "a command is running: stay off the UIA worker"
        task.cancel()
    run(go())


def test_change_key_ignores_values_and_states():
    from hallflame.voice.screenfeed import change_key, element_digest

    a = Snapshot("Player", [Element(1, "SliderControl", "Seek", (0, 0, 1, 1), None, value="0:01")])
    b = Snapshot("Player", [Element(1, "SliderControl", "Seek", (0, 0, 1, 1), None, value="0:02")])
    assert element_digest(a) != element_digest(b) and change_key(element_digest(a)) == change_key(element_digest(b))
    c = Snapshot("Player", [Element(1, "ButtonControl", "Play (Space)", (0, 0, 1, 1), None)])
    assert "Play (Space)" in change_key(element_digest(c)), "names in brackets are kept"


def test_look_now_returns_the_new_list_for_the_tool_response(monkeypatch):
    from hallflame.voice import screenfeed
    from hallflame.voice.screenfeed import ScreenFeed

    monkeypatch.setattr(screenfeed, "SETTLE", 0)
    before = Snapshot("Form", [Element(1, "ButtonControl", "Next", (0, 0, 1, 1), None)], hwnd=1)
    after = Snapshot("Form", [Element(1, "ButtonControl", "Finish", (0, 0, 1, 1), None)], hwnd=1)
    agent = FeedAgent([after])

    async def peek():
        return _jpeg((0, 0, 0))
    feed = ScreenFeed(agent, peek=peek)
    feed._last_digest, feed.shown = screenfeed.element_digest(before), before
    s = Session()
    feed._session = s
    text = run(feed.look_now())
    assert "Screen now" in text and '"Finish"' in text and feed.shown is after
    assert s.texts == [] and s.video == 1, "no separate client message: it rides in the tool response"
    assert run(feed.look_now()) == "", "nothing new → nothing added"


# ------------------------------------------------------------------ assistant

def test_new_request_cancels_a_stuck_task_outright(tmp_path, monkeypatch):
    from hallflame.agent import assistant as assistant_mod
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Store

    monkeypatch.setattr(assistant_mod, "SOFT_STOP", 0.05)

    async def go():
        agent = FakeAgent()
        never = asyncio.Event()

        class Stuck(ScriptedBackend):
            async def next_actions(self, history):
                if not self.seen:
                    self.seen.append(history)
                    await never.wait()  # a slow model call that ignores the cancel flag
                return await super().next_actions(history)

        backend = Stuck([("done", {"summary": "second", "success": True})])
        assistant = Assistant(agent, Planner(agent, backend), Store(tmp_path))
        replies = {}

        def rep(k):
            async def r(t):
                replies.setdefault(k, []).append(t)
            return r

        await assistant.handle("do_task", {"task": "first"}, rep("first"))
        await settle()
        old = assistant._task
        await assistant.handle("press_keys", {"keys": "space"}, rep("keys"))
        assert old.done(), "the old task is gone before the new command clears the cancel flag"
        assert replies["first"] == ["cancelled: replaced by a new request"]
        assert replies["keys"] == ["ok hotkey"]
        assert agent.task_running is False
    run(go())


def test_instant_keys_and_typing_skip_the_full_screen_read(tmp_path):
    async def go():
        lv, _s = make_voice(tmp_path)
        a, agent = lv.assistant, lv.assistant.agent
        out = []

        async def rep(t):
            out.append(t)
        await a.handle("press_keys", {"keys": "enter"}, rep)
        assert agent.observe_hints == [], "hotkey needs no snapshot"
        agent._snapshot = Snapshot("Notepad", [], hwnd=7)
        a._front = lambda: (7, "Notepad")
        await a.handle("type_here", {"text": "hi there friend", "said": "type hi there friend"}, rep,
                       heard="type hi there friend")
        assert agent.observe_hints == [], "the snapshot already is the front window"
        a._front = lambda: (7, "Windows PowerShell")
        await a.handle("type_here", {"text": "dir", "said": "type dir"}, rep, heard="type dir")
        assert len(agent.observe_hints) == 1, "title changed (shell check needs it): read again"
    run(go())


def test_open_url_passes_a_url(tmp_path):
    lv, _s = make_voice(tmp_path)
    out = []

    async def rep(t):
        out.append(t)
    run(lv.assistant.handle("open_url", {"url": "mail.google.com", "said": "open gmail"}, rep))
    assert lv.assistant.agent.calls[-1][1] == {"url": "https://mail.google.com"}


def test_greetings_are_not_typed(tmp_path):
    from hallflame.agent.assistant import is_chatter_typing

    assert is_chatter_typing("hey", "hey")
    assert is_chatter_typing("Thank you so much!", "thank you so much")
    assert not is_chatter_typing("hey", "type hey")
    assert not is_chatter_typing("hello there", "hello there", "type something for me / hello there"), \
        "dictation across turns still works"
    assert not is_chatter_typing("hey", ""), "no transcript: can't tell, don't refuse"
    assert not is_chatter_typing("dear team, the report is attached", "dear team, the report is attached")

    lv, _s = make_voice(tmp_path)
    out = []

    async def rep(t):
        out.append(t)
    run(lv.assistant.handle("type_here", {"text": "hey", "said": "hey"}, rep, heard="hey", recent="hey"))
    assert out[0].startswith("not typed") and lv.assistant.agent.calls == []


def test_chat_only_tasks_are_caught():
    from hallflame.agent.assistant import is_chat_only

    for t in ("greet the user", "respond to the user's greeting", "reply to greeting", "hi",
              "answer the user's question", "chat with user",
              'user said "kya bhai", possibly needing assistance. Wait for further clarification/instruction.',
              "The user said something unclear. Ask user to clarify"):
        assert is_chat_only(t), t
    for t in ("reply to the latest WhatsApp message", "answer the email from John", "open notepad",
              "fix the unclear sentence in my doc"):
        assert not is_chat_only(t), t


def test_hard_rules_use_the_users_own_words(tmp_path):
    from hallflame.agent.assistant import rule_text

    assert rule_text("minimize this", "close this window") == "minimize this", "no paraphrasing past it"
    assert rule_text("", "close this window") == "close this window", "no transcript: fall back to said"
    assert "close" in rule_text("इसको हटा दो", "close this window"), "unreadable transcript: said counts too"

    async def go():
        lv, s = make_voice(tmp_path)
        worker = asyncio.create_task(lv._dispatch(s, lv._calls))
        await lv._handle(s, Msg(server_content=sc(input_transcription=NS(text="minimize this"))))
        await lv._handle(s, calls(FC("c", "close_window", {"said": "close this window"})))
        await settle(30)
        assert lv.assistant.agent.task_text == "minimize this"
        worker.cancel()
    run(go())
