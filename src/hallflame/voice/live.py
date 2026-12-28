"""Gemini Live session: mic in, spoken replies out. PC work is handed to the Assistant / planner.

Robustness:
- Reconnects automatically (with session resumption, so the conversation continues) when the server
  closes the connection — e.g. error 1008/1011, the ~10 min connection limit, or a `go_away` notice.
- Never answers a tool call the server cancelled (that's a protocol violation → 1008). If a task's
  result can't go back as a tool response (cancelled / reconnected meanwhile), it's told to the model
  as a short text update instead, so you still hear the outcome.
- Long tasks are NON_BLOCKING tools: the model keeps listening and talking while they run.
- Tool calls run on a per-session worker, never inside the receive loop: audio, interruptions and
  cancellations keep flowing while a command runs, and a call the server withdrew before it started
  is skipped instead of run.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque

import numpy as np
from google import genai
from google.genai import types

from hallflame.agent.assistant import Assistant
from hallflame.agent.tools import LONG_TOOLS, VOICE_DECLARATIONS, system_prompt
from hallflame import logsafe
from hallflame.config import Settings
from hallflame.voice.echo import EchoGuard, Player
from hallflame.voice.health import NetHealth
from hallflame.voice.screenfeed import ScreenFeed

log = logging.getLogger(__name__)

IN_RATE, OUT_RATE, CHUNK = 16_000, 24_000, 1_600  # 100 ms mic chunks
RECONNECT_DELAYS = (0.5, 1, 2, 5, 10)
MIC_MAX_AGE = 2.0        # s: older mic audio (queued while reconnecting) is stale — don't replay it
SCREEN_LIST = "Screen now (numbers for click_mark)"  # (screenfeed.look_now)
UPDATE_MAX_AGE = 180.0   # s: task results older than this aren't replayed after a reconnect
THINK_AFTER = 0.7        # s after your last words without an answer: the pill says "Thinking"
THINK_MAX = 10.0         # ...until this long (it was only noise, or the answer isn't coming)
EXPLAIN_AFTER = 1.5      # s a problem in a task must last before it's said out loud (most fix themselves at once)
EXPLAIN_GAP = 8.0        # s between two such sentences, at least
EXPLAIN_MAX = 4          # per task
AUDIO_LOOK = 2.0         # s between looks whether a missing microphone / speakers were plugged in
AUDIO_RETRY = 30.0       # s until a missing microphone is tried again though no new device showed up
REPEAT_WINDOW = 2.5      # s: re-issuing a call the server cancelled after it ran gets "already done"
TURN_MAX = 30.0          # s: a model turn with no end in sight stops blocking the screen feed
NOT_COMMANDS = {"learn_skill", "get_skill", "forget_skill", "remember", "recall", "forget_memory", "research",
                "set_reminder", "answer_reminder", "cancel_reminder"}
INLINE_TOOLS = {"stop_task", "add_to_task"}  # only set flags: never queue them behind a running command


def _call_key(name: str, args: dict) -> str:
    return name + repr(sorted((k, str(v)) for k, v in args.items() if k != "said"))


_WORD = re.compile(r"\w+")
NOT_RUN = ("cancelled", "stopped", "already done", "error", "denied", "blocked", "paused", "not typed")


def is_bad_key(exc: Exception) -> bool:
    """Gemini rejected the API key (Live closes with 1007 "API key not valid")."""
    text = str(exc).lower()
    return "api key not valid" in text or "api_key_invalid" in text or "permission_denied" in text and "key" in text


def voice_tools(non_blocking: bool = True) -> list[dict]:
    decls = []
    for d in VOICE_DECLARATIONS:
        d = dict(d)
        if non_blocking and d["name"] in LONG_TOOLS:
            d["behavior"] = "NON_BLOCKING"
        decls.append(d)
    return [{"function_declarations": decls}]


def _audio_devices() -> tuple[int, int]:
    """How many inputs and outputs Windows has right now (instant, unlike starting PortAudio anew)."""
    try:
        import ctypes

        winmm = ctypes.WinDLL("winmm")
        return winmm.waveInGetNumDevs(), winmm.waveOutGetNumDevs()
    except (OSError, AttributeError):
        return 0, 0


class LiveVoice:
    def __init__(self, settings: Settings, assistant: Assistant, on_caption=lambda _t: None,
                 on_level=lambda _l: None, on_voice_state=lambda _s: None, on_status=lambda _s: None,
                 on_bad_key=lambda: None, on_ack=lambda _k: None, on_net=lambda _s, _d: None,
                 on_mic=lambda _found: None):
        self.settings = settings
        self.assistant = assistant
        self.player = Player(OUT_RATE)
        self.echo = EchoGuard(settings.echo_guard, speaking=lambda: self.player.playing,
                              on_barge_in=self._barge_in)
        self.muted = False
        self.non_blocking = True
        # Skydive-style: the voice model watches the active window and can act on it directly
        self.feed = ScreenFeed(assistant.agent, settings.screen_feed)
        assistant.on_action = self.feed.poke
        assistant.look_after = self.feed.look_now  # the fresh screen goes back inside the tool response
        assistant.shown = lambda: self.feed.shown
        self.feed.busy = lambda: assistant.active > 0 or assistant.busy or bool(self._pending_calls)
        self.feed.can_talk = self._can_talk
        self.feed.muted = lambda: self.muted
        self._on_caption = on_caption          # text for the bar's second line
        self._on_level = on_level              # mic loudness 0..1 (animates the flame)
        self._on_voice_state = on_voice_state  # "listening" | "thinking" | "speaking"
        self._on_status = on_status
        self._on_bad_key = on_bad_key      # Gemini rejected the API key: ask for a new one
        self._on_ack = on_ack              # "received": hallflame got your request (the pill outline sweeps)
        self.health = NetHealth(on_net)    # network state for the pill's network icon
        self._on_mic = on_mic              # a microphone is there (True) or not
        self._mic = None                   # the open input stream
        self._asked_at: float | None = None  # when you last finished saying / typing something
        self._think_at: float | None = None  # your last words, while no answer to them has begun
        self._late_words = False    # this transcript belongs to a call that was already made
        self._voice_state = ""
        self._caption = ""
        self._heard = ""
        self._text_queue: asyncio.Queue[str] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session = None
        self._resume_handle: str | None = None
        self._cancelled: set[str] = set()
        self._pending_calls: set[str] = set()        # tool call ids not answered yet
        self._calls: asyncio.Queue | None = None     # this session's tool calls, run one by one
        self._turn_at: float | None = None           # when the model's current turn started (None = idle)
        self._ran: dict[str, tuple[str, float, tuple]] = {}    # instant call id → (key, time, _Ran)
        self._redone: dict[str, tuple[float, tuple]] = {}      # key of a call cancelled after it ran
        self._utterance = 0         # counts the things you said or typed
        self._has_words = False     # your words for the current turn have arrived (transcripts can lag)
        self._call_since_words = False
        self._unworded = False      # a call came before its words: the next transcript belongs to it
        self._typed_pending = False  # you typed while a reply was running: its end must not clear your words
        self._long: tuple | None = None         # (session, call) of the task running now, to speak during it
        self._explaining: asyncio.Task | None = None  # a sentence about a problem, about to be sent
        self._explained: list[tuple[float, str]] = []  # what was said during this task
        self._ok_text = ""          # the approval being asked for out loud
        self._running_call = ""     # id of the instant command running right now
        self._quiet_until = 0.0     # a task's answer just went out: let the model start on it before updates
        self._starting_long = False  # a do_task / run_workflow is being started right now
        self._running_utterance = 0  # the utterance the running instant command belongs to
        self._pending_updates: list[tuple[float, str]] = []    # results to tell the next session
        self._no_command: deque[str] = deque(maxlen=6)  # what was taught, remembered or looked up
        self._said: deque[tuple[float, str]] = deque(maxlen=3)  # the user's last few utterances
        self._was_task = False
        self._mic_q: asyncio.Queue[tuple[float, bytes]] | None = None

    # ------------------------------------------------------------------ controls (thread-safe)

    def send_text(self, text: str) -> None:
        """Queue a typed command (text fallback)."""
        if self._loop:
            self._loop.call_soon_threadsafe(self._text_queue.put_nowait, text)

    def hush(self) -> None:
        """Stop talking right now (Esc / click on the flame)."""
        self.player.flush()
        self.echo.barged_in = True

    def _barge_in(self) -> None:
        log.info("barge-in: you talked over hallflame")
        self.player.flush()

    # ------------------------------------------------------------------ session

    def _who_and_skills(self) -> str:
        """Read for every connection, so a skill or fact learned since is known in the next one."""
        known = (getattr(self.settings, "soul", None), getattr(self.assistant, "skills", None),
                 getattr(self.assistant, "memory", None))
        return "".join(k.voice_text() for k in known if k) + f"\nThis conversation began on {time.strftime('%A %d %B %Y, %H:%M')}.\n"

    def _config(self) -> types.LiveConnectConfig:
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=system_prompt(self.settings.talk, extra=self._who_and_skills()),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            tools=voice_tools(self.non_blocking),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.settings.voice))),
            session_resumption=types.SessionResumptionConfig(handle=self._resume_handle),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()),
        )

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._mic_q = asyncio.Queue(maxsize=50)
        # Live sessions are only served on v1alpha for this key; v1beta/v1 return HTTP 404.
        client = genai.Client(api_key=self.settings.api_key, http_options={"api_version": "v1alpha"})
        probes = asyncio.create_task(self.health.run_probes())
        audio = asyncio.create_task(self._keep_audio())  # (typing works without a microphone too)
        attempt = 0
        try:
            while True:
                planned = False
                try:
                    async with client.aio.live.connect(model=self.settings.live_model,
                                                       config=self._config()) as session:
                        self._session = session
                        self.health.session_up()
                        attempt = 0
                        log.info("Live session open (voice %s / %s, planner %s, echo guard %s, resumed %s)",
                                 self.settings.live_model, self.settings.voice,
                                 self.assistant.planner.backend.name, "on" if self.echo.enabled else "off",
                                 bool(self._resume_handle))
                        self._on_status("Ready")
                        await self._run_session(session)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - any disconnect → reconnect
                    planned = str(exc) == "go_away"
                    if self.non_blocking and "behavior" in str(exc).lower():
                        log.warning("model rejected NON_BLOCKING tools; using blocking tools")
                        self.non_blocking = False
                    code = getattr(exc, "code", None) or getattr(getattr(exc, "rcvd", None), "code", None)
                    log.warning("Live connection closed (%s): %s", code, str(exc)[:200])
                    if is_bad_key(exc):
                        self._on_status("Error: Gemini says the API key isn't valid")
                        self._on_bad_key()
                        return  # don't hammer the server with a key that will never work
                finally:
                    self._session = None
                    self.health.session_down()
                if probes.done():  # never let the probe loop die silently
                    probes = asyncio.create_task(self.health.run_probes())
                delay = RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)]
                if attempt or not planned:  # the ~10 min rotation is routine and takes a second: no notice
                    self._on_status("Reconnecting…")
                attempt += 1
                await asyncio.sleep(delay)
        finally:
            audio.cancel()
            probes.cancel()

    async def _keep_audio(self) -> None:
        """Open the microphone and the speakers; without one of them, keep looking until it's plugged in."""
        found, devices, looked, tried = None, None, 0.0, 0.0
        try:
            while True:
                now = time.monotonic()
                if found is None:
                    want = True
                elif (self._mic is not None and not self.player.silent) or self.player.playing:
                    want = False
                elif now - looked >= AUDIO_LOOK:
                    looked = now
                    # Only for a device that wasn't there before: opening everything anew interrupts a
                    # microphone that works, and what you're saying into it.
                    want = _audio_devices() != devices or self._mic is None and now - tried >= AUDIO_RETRY
                else:
                    want = False
                if want:
                    devices, tried = _audio_devices(), now
                    try:
                        self._open_audio(again=found is not None)
                    except Exception as exc:  # noqa: BLE001 - e.g. the Windows audio service isn't running
                        log.warning("no audio: %s", exc)
                        self.player.silent = True
                    if (self._mic is not None) != found:
                        found = self._mic is not None
                        self._on_mic(found)
                if self._mic is None:
                    self._tick_state()  # (normally the microphone's callback does this)
                await asyncio.sleep(0.1 if self._mic is None else 1.0)
        finally:
            self._close_audio()

    def _open_audio(self, again: bool) -> None:
        import sounddevice as sd

        if again:  # PortAudio lists the devices once: start it anew to see one that was plugged in since
            self._close_audio()
            try:
                sd._terminate()
            except Exception as exc:  # noqa: BLE001 - it wasn't running (the last start failed)
                log.debug("audio system stop: %s", exc)
            sd._initialize()
        try:
            self.player.start()
            self.player.silent = False
        except Exception as exc:  # noqa: BLE001 - PortAudioError: no output device
            if not self.player.silent:
                log.warning("no speakers: %s", exc)
            self.player.silent = True
        mic = None
        try:
            mic = sd.RawInputStream(samplerate=IN_RATE, channels=1, dtype="int16", blocksize=CHUNK,
                                    callback=self._mic_callback)
            mic.start()
            self._mic = mic
            log.info("microphone open")
        except Exception as exc:  # noqa: BLE001 - PortAudioError: no input device
            if not again:
                log.warning("no microphone: %s", exc)
            if mic is not None:
                mic.close()

    def _close_audio(self) -> None:
        mic, self._mic = self._mic, None
        for close in (mic.close if mic is not None else None, self.player.close):
            try:
                if close is not None:
                    close()
            except Exception as exc:  # noqa: BLE001 - the device is gone already
                log.debug("audio close: %s", exc)

    async def _run_session(self, session) -> None:
        # a fresh connection: nothing is pending on it, and no reply is being spoken
        self._cancelled.clear()
        self._pending_calls.clear()
        self._ran.clear()
        self._redone.clear()
        self._turn_at = self._think_at = None
        self._has_words = self._starting_long = self._unworded = self._typed_pending = False
        self.echo.new_reply()  # a hush just before the drop must not mute replies (and unguard the mic) forever
        self._calls = calls = asyncio.Queue()
        await self._flush_updates(session)
        worker = asyncio.create_task(self._dispatch(session, calls))
        tasks = [asyncio.create_task(c) for c in (self._send_mic(session), self._typed(session),
                                                  self._receive(session), self.feed.run(session),
                                                  self._tell_updates(session))]
        try:
            done, _ = await asyncio.wait(tasks + [worker], return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception():
                    raise t.exception()
        finally:
            for t in tasks:
                t.cancel()
            # Let a command that's already running finish (its result is then told to the next session as
            # text); calls still queued belong to the dead connection and are dropped.
            while not calls.empty():
                if (item := calls.get_nowait()) is None or item[0].id in self._cancelled:
                    continue
                args = {k: v for k, v in item[1].items() if k != "said"}
                log.warning("tool call %s %s dropped: the connection ended before it ran", item[0].id, item[0].name)
                self._pending_updates.append((time.monotonic(), (
                    f"(update from hallflame, not the user) {item[0].name} {args} was NOT done: the connection was "
                    "renewed before it ran. Do it now only if that was just now and the user still wants it.")))
            calls.put_nowait(None)

    async def _dispatch(self, session, calls: asyncio.Queue) -> None:
        """Run this session's tool calls one at a time, off the receive loop."""
        while (item := await calls.get()) is not None:
            fc, args, heard, recent = item[:4]
            self._running_utterance = item[4] if len(item) > 4 else self._utterance
            self._starting_long = fc.name in LONG_TOOLS
            self._running_call = "" if self._starting_long else fc.id
            try:
                await self._run_call(session, fc, args, heard, recent)
            except Exception:  # noqa: BLE001 - one bad call must not stop the worker
                log.exception("tool call %s %s failed", fc.id, fc.name)
            finally:
                self._starting_long, self._running_call = False, ""

    async def _run_call(self, session, fc, args: dict, heard: str, recent: str) -> None:
        if fc.id in self._cancelled:  # withdrawn while it waited in the queue: never run it, never answer it
            self._cancelled.discard(fc.id)
            self._pending_calls.discard(fc.id)
            log.info("tool call %s %s skipped: the server cancelled it before it ran", fc.id, fc.name)
            return
        reply = self._replier(session, fc)
        key = _call_key(fc.name, args)
        prev = self._redone.pop(key, None)
        if prev is not None and time.monotonic() - prev[0] < REPEAT_WINDOW:
            said = str(args.get("said", "") or "")
            if not await self._asked_again(prev[1], said, heard):
                # The model re-issues a call it saw cancelled, but that one had already run: running it again
                # minimized/closed the NEXT window (seen live). Say it's done instead.
                log.info("tool call %s %s not repeated: the cancelled copy already ran", fc.id, fc.name)
                self._redone[key] = (time.monotonic(), prev[1])  # this copy may be cancelled and re-issued too
                await reply(f"already done: {prev[1][0]} (it ran before that call was cancelled). Don't repeat it.")
                return
        if fc.name in LONG_TOOLS:
            self.recovered()
            self._long, self._explained = (session, fc), []
        await self.assistant.handle(fc.name, args, reply, heard=heard, recent=recent,
                                    cancelled=lambda: fc.id in self._cancelled)

    async def _asked_again(self, ran: tuple, said: str, heard: str) -> bool:
        """You really asked for the same thing twice ("next" … "next"), rather than the model re-issuing a
        call it saw cancelled. What you said SINCE decides: "please" after "minimize this" is no new request."""
        _result, utterance, first_said = ran
        if utterance == self._running_utterance:
            return False
        for _ in range(6):  # your words can arrive just after the call they caused
            if heard or self._has_words:
                break
            await asyncio.sleep(0.05)
        new = set(_WORD.findall((heard or (self._last_words() if self._has_words else "")).lower()))
        if not new:
            return False
        words, first = set(_WORD.findall(said.lower())), set(_WORD.findall(first_said.lower()))
        if first and words and not first <= words:
            return True  # other words, so another request
        return bool(words) and 2 * len(words & new) >= len(words)

    async def say_reminder(self, text: str) -> None:
        """A reminder that should be heard (urgent, or you like hallflame to talk)."""
        await self._announce(f"(update from hallflame, not the user) A reminder is due and on the screen: \"{text}\". Say it "
                             "in ONE short sentence, in the language it's written in. Don't call any tool.")

    # ------------------------------------------------------------------ problems during a task, out loud

    def explain(self, label: str, why: str) -> None:
        """A step of the running task failed. If it isn't solved in a moment, say what and why."""
        self._say_soon(label + why, EXPLAIN_AFTER, (
            f"a step didn't work: {label.lower()} ({why[:200]}). hallflame is still on the task and looking for "
            "another way. Tell the user in ONE short sentence what isn't working and why, in plain words"))

    def ask_for_ok(self, reason: str) -> None:
        """The task waits for this answer, so it's always asked, whatever was said before."""
        self.recovered()  # (a remark about an earlier problem would be wrong now)
        if self._long is not None:
            self._explaining = asyncio.create_task(self._say("", 0.4, (
                f"hallflame needs the user's OK for: {reason}. Allow and Deny are on the pill at the top of the "
                "screen. Ask them in ONE short sentence to click one; you can't answer it for them")))

    def recovered(self) -> None:
        """The next step worked (or the question was answered): nothing left to explain."""
        if self._explaining is not None:
            self._explaining.cancel()
            self._explaining = None
        if self._ok_text:  # it still waits for a quiet moment or a new connection, and was answered meanwhile
            self._pending_updates = [u for u in self._pending_updates if u[1] is not self._ok_text]
            self._ok_text = ""

    def _say_soon(self, key: str, after: float, what: str) -> None:
        now = time.monotonic()
        if (self._long is None or self._explaining is not None or len(self._explained) >= EXPLAIN_MAX
                or any(k == key for _t, k in self._explained)
                or self._explained and now - self._explained[-1][0] < EXPLAIN_GAP):
            return
        self._explaining = asyncio.create_task(self._say(key, after, what))

    async def _say(self, key: str, after: float, what: str) -> None:
        """key "" = a question that must reach the user (an approval)."""
        await asyncio.sleep(after)
        self._explaining = None  # from here it's being sent: too late to take back
        if self._long is None:
            return
        agent = self.assistant.agent
        if any(e is not None and e.is_set() for e in (getattr(agent, "cancel", None), getattr(agent, "stopped", None))):
            return  # you stopped it: "still on the task" would be wrong
        session, fc = self._long
        gone = session is not self._session or fc.id in self._cancelled  # that call can't be answered any more
        if not self.non_blocking or gone and key:
            return
        if key:
            self._explained.append((time.monotonic(), key))
        # A partial answer to the running call. A normal message would do too, but then the model never spoke
        # the task's final result (tested live).
        text = (f"(update from hallflame, not the user) {what}, in the language they've been speaking. "
                "Don't call any tool and don't say it's finished.")
        if gone:  # the connection was renewed during the task: ask as a message
            self._ok_text = text
            await self._announce(text)
            return
        try:
            await session.send_tool_response(function_responses=[types.FunctionResponse(
                id=fc.id, name=fc.name, response={"update": text}, will_continue=True,
                scheduling=types.FunctionResponseScheduling.WHEN_IDLE)])
            log.info("told the voice model: %s", logsafe.text(what))
        except Exception as exc:  # noqa: BLE001 - only a remark: the task goes on
            log.warning("couldn't explain a problem (%s)", logsafe.error(exc))

    def _last_words(self) -> str:
        return self._heard.strip() or (self._said[-1][1] if self._said else "")

    # ------------------------------------------------------------------ audio in

    def _tick_state(self) -> None:
        # The voice state comes from playback, so it ticks even while muted (the stream keeps running).
        agent = getattr(self.assistant, "agent", None)
        task = bool(getattr(agent, "task_running", False))
        if self._was_task and not task:
            self._voice_state = ""  # the pill showed the task meanwhile: show the voice state again
        self._was_task = task
        think = self._think_at  # (one read: the event loop clears it meanwhile)
        waited = time.monotonic() - think if think is not None else 0.0
        if self.player.playing and not self.echo.barged_in:
            self._set_voice_state("speaking")
        elif THINK_AFTER < waited < THINK_MAX:  # you finished, hallflame hasn't started answering
            self._set_voice_state("thinking")
        else:
            self._set_voice_state("listening")

    def _mic_callback(self, indata, _frames, _time, _status) -> None:
        self._tick_state()
        if self.muted or self._loop is None:
            self._on_level(0.0)
            return
        raw = bytes(indata)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        level = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
        chunk = self.echo.filter(raw, level)
        self._on_level(0.0 if not any(chunk[:64]) and self.echo.speaking else level / 6000.0)
        self._loop.call_soon_threadsafe(self._queue_mic, time.monotonic(), chunk)

    def _queue_mic(self, at: float, chunk: bytes) -> None:
        q = self._mic_q
        if q is None:
            return
        if q.full():  # keep the newest audio: the oldest is what goes stale during a reconnect
            q.get_nowait()
        q.put_nowait((at, chunk))

    async def _send_mic(self, session) -> None:
        while True:
            at, data = await self._mic_q.get()
            if time.monotonic() - at > MIC_MAX_AGE:
                continue  # said during an outage; replaying it now would act on old words
            await session.send_realtime_input(audio=types.Blob(data=data, mime_type=f"audio/pcm;rate={IN_RATE}"))

    async def _typed(self, session) -> None:
        while True:
            text = await self._text_queue.get()
            self._end_utterance()
            self._said.append((time.monotonic(), text))
            self._new_words()
            self._unworded, self._typed_pending = False, True
            self.assistant.user_words = text
            self._asked_at = self._think_at = time.monotonic()
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)

    # ------------------------------------------------------------------ server messages

    async def _receive(self, session) -> None:
        while True:
            async for msg in session.receive():
                await self._handle(session, msg)

    async def _handle(self, session, msg) -> None:
        if msg.session_resumption_update and msg.session_resumption_update.new_handle:
            self._resume_handle = msg.session_resumption_update.new_handle
        if msg.go_away:
            log.info("server will close the connection soon (%s); reconnecting early", msg.go_away.time_left)
            raise ConnectionResetError("go_away")
        if msg.tool_call_cancellation and msg.tool_call_cancellation.ids:
            ids = list(msg.tool_call_cancellation.ids)
            log.info("server cancelled tool calls %s", ids)
            for i in ids:
                if i in self._ran:  # it already ran and was answered: remember it, in case it's re-issued
                    key, _t, ran = self._ran.pop(i)
                    self._redone[key] = (time.monotonic(), ran)
                    if SCREEN_LIST in ran[0]:  # that answer, with its new numbers, never reached the model
                        self.feed.forget()
                elif i in self._pending_calls:
                    self._cancelled.add(i)  # queued or running: skip it / don't answer it
                    agent = self.assistant.agent
                    if (i == self._running_call and not self.assistant.busy
                            and not getattr(agent, "asking", False) and not agent.acting.is_set()):
                        agent.cancel.set()  # still reading the screen: don't act on a withdrawn request
        if self._asked_at is not None and (msg.data or msg.tool_call or (
                msg.server_content and msg.server_content.output_transcription)):
            # first sign of an answer: acknowledge, and note how long it took (network health)
            self.health.reply(time.monotonic() - self._asked_at)
            self._asked_at = None
            self._on_ack("received")
        sc = msg.server_content
        if msg.data or msg.tool_call or (sc and sc.output_transcription):
            self._think_at = None
            if self._turn_at is None:  # a new turn: an earlier hush (or a click while idle) doesn't mute it
                self._turn_at = time.monotonic()
                self._typed_pending = False  # this is the turn that answers it
                self.echo.new_reply()
        if msg.data and not self.echo.barged_in:
            # After a barge-in or Esc the rest of that reply keeps streaming in: it stays dropped until the
            # turn ends (re-arming as soon as playback went quiet let the cut-off reply resume).
            self.player.write(msg.data)
        if sc and sc.interrupted:
            self.player.flush()
            self._turn_at = None
            self.echo.new_reply()
            if self._call_since_words:  # those words were acted on; yours for the new turn are still to come
                self._end_utterance()
            if not self._typed_pending:
                self._has_words = bool(self._heard.strip())
        if sc and sc.input_transcription and sc.input_transcription.text:
            if not self._heard.strip():
                self._late_words = self._unworded
                if not self._unworded:  # (else these are the words of the call that came before them)
                    self._utterance += 1
                self._unworded = False
            self._new_words(count=False)
            self._heard += sc.input_transcription.text
            if self._turn_at is None and not self._late_words:
                self._think_at = time.monotonic()
            self._asked_at = time.monotonic()  # (the last words of a request arrive right as you finish)
            self.assistant.user_words = self._heard.strip()
            self._on_caption(f'You: "{self._heard.strip()}"')
        if sc and sc.output_transcription and sc.output_transcription.text:
            self._end_utterance()
            self._caption += sc.output_transcription.text
            self._on_caption(f"hallflame: {self._caption.strip()}")
        if sc and sc.turn_complete:
            self._caption = ""
            self._end_utterance()
            self._turn_at = None
            self._unworded = False
            self._think_at = None
            if not self._typed_pending:
                self._has_words = False
            self.echo.new_reply()
        if msg.tool_call:
            for fc in msg.tool_call.function_calls:
                args = dict(fc.args or {})
                log.info("tool call %s: %s %s", fc.id, fc.name, logsafe.args(args))
                # Without a transcript for this turn yet, user_words are your PREVIOUS words: don't use them.
                heard = self.assistant.user_words if self._has_words else ""
                # Something to keep may build on what was said before it ("...and my brother's is 6 June").
                recent = self._recent_words(everything=fc.name in NOT_COMMANDS)
                self._call_since_words = True
                if fc.name in NOT_COMMANDS and (words := self._last_words()):
                    self._no_command.append(words)
                if not self._has_words and not self._unworded:
                    self._utterance += 1  # something you said caused this; its transcript is still to come
                    self._unworded = True
                if fc.name in INLINE_TOOLS and not (fc.name == "add_to_task" and self._long_waiting()):
                    if fc.name == "stop_task":
                        await self._drop_queued(session, "cancelled: the user said stop")
                    await self.assistant.handle(fc.name, args, self._replier(session, fc),
                                                heard=heard, recent=recent)
                else:
                    if (getattr(self.assistant.agent, "asking", False) and not self.assistant.busy
                            and self._running_utterance != self._utterance):
                        # You asked for something else instead of answering Allow/Deny: drop that question,
                        # or the new request would wait behind the card.
                        log.info("a new request replaces the open approval")
                        self.assistant.agent.cancel.set()
                    self._pending_calls.add(fc.id)
                    self._calls.put_nowait((fc, args, heard, recent, self._utterance))

    async def _drop_queued(self, session, result: str) -> None:
        """'Stop' also means: don't run the commands still waiting in line."""
        while self._calls is not None and not self._calls.empty():
            item = self._calls.get_nowait()
            if item is None:
                continue
            fc = item[0]
            if fc.id in self._cancelled:
                self._cancelled.discard(fc.id)
                self._pending_calls.discard(fc.id)
            else:
                await self._replier(session, fc)(result)

    def _long_waiting(self) -> bool:
        """A do_task is queued or starting: an add_to_task right behind it belongs to that one."""
        queued = list(self._calls._queue) if self._calls is not None else []
        return self._starting_long or any(i is not None and i[0].name in LONG_TOOLS for i in queued)

    def _new_words(self, count: bool = True) -> None:
        self._utterance += count
        self._has_words, self._call_since_words = True, False

    def _can_talk(self) -> bool:
        """Is it safe to send the model a text message? Client content interrupts the model's turn, and the
        server then cancels its pending tool calls (which the model re-issues: duplicate actions)."""
        turn = self._turn_at is not None and time.monotonic() - self._turn_at < TURN_MAX
        pending = self._pending_calls
        if self._long is not None and self._long[1].id in self._cancelled:
            pending = pending - {self._long[1].id}  # withdrawn by the server; its task still runs
        return not pending and not turn and time.monotonic() >= self._quiet_until

    def _end_utterance(self) -> None:
        if self._heard.strip():
            self._said.append((time.monotonic(), self._heard.strip()))
        self._heard = ""

    def _recent_words(self, max_age: float = 90.0, everything: bool = False) -> str:
        """The user's last few utterances (a request can span turns), one per line, oldest first."""
        now = time.monotonic()
        # "when I say invoice, save it and close Excel" was teaching: it allows nothing in the commands after it
        taught = () if everything else getattr(self, "_no_command", ())
        parts = [t for at, t in self._said if now - at < max_age
                 and not any(t.startswith(x) or x.startswith(t) for x in taught)]
        if self._heard.strip():
            parts.append(self._heard.strip())
        return "\n".join(parts)

    def _replier(self, session, fc):
        long_running = self.non_blocking and fc.name in LONG_TOOLS
        args = dict(getattr(fc, "args", None) or {})
        key, said, utterance = _call_key(fc.name, args), str(args.get("said", "") or ""), getattr(self, "_running_utterance", 0)

        async def tell(result: str) -> None:
            """The answer can't go back as a tool response: tell it as text."""
            if fc.name in LONG_TOOLS and result.startswith("cancelled"):
                return  # you replaced or stopped it: "do_task was cancelled" after the new task's success confused
            about = str(args.get("task") or args.get("name") or args.get("question") or "")[:80] if fc.name in LONG_TOOLS else ""
            what = f"{fc.name} '{about}'" if about else fc.name
            await self._announce(f"(update from hallflame, not the user) {what} finished: {result}")

        async def reply(result: str) -> None:
            current = self._session
            self._pending_calls.discard(fc.id)
            if self._long is not None and self._long[1] is fc:  # the outcome says it all from here
                self.recovered()
                self._long = None
            ran = not long_running and not result.startswith(NOT_RUN)
            if fc.id in self._cancelled:
                self._cancelled.discard(fc.id)
                if not long_running:
                    # An instant command the server withdrew while it ran. Never answer it (protocol
                    # violation), and don't announce it either: a "finished" turn makes the model act again.
                    if ran:
                        self._redone[key] = (time.monotonic(), (result, utterance, said))
                    # the model never got the new element list inside that result: send it separately
                    self.feed.forget()
                    log.info("tool call %s %s was cancelled while running (%s); not answered", fc.id, fc.name,
                             logsafe.result(result))
                    return
                await tell(result)
                return
            if current is not session:  # we reconnected meanwhile → tell the model as text
                await tell(result)
                return
            if ran:
                now = time.monotonic()
                self._ran = {i: v for i, v in self._ran.items() if now - v[1] < 10}
                self._ran[fc.id] = (key, now, (result, utterance, said))
            response = types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result})
            if long_running:
                # success → SILENT (no "done!" chatter); failures, questions and an answer you asked for → speak
                # when idle
                done = result.startswith("done")
                asked = args.get("answer") is True or fc.name == "research"
                if done and asked:
                    response.response["next"] = "The user asked for this: tell them the answer in one short sentence" + (
                        ", with the source's name and how current it is." if fc.name == "research" else ".")
                quiet = self.settings.talk == "silent" and done and not asked
                response.scheduling = (types.FunctionResponseScheduling.SILENT if quiet
                                       else types.FunctionResponseScheduling.WHEN_IDLE)
            try:
                await session.send_tool_response(function_responses=[response])
                if long_running:
                    self._quiet_until = time.monotonic() + 1.5
            except Exception as exc:  # noqa: BLE001
                log.warning("couldn't send tool response (%s); announcing instead", exc)
                await tell(result)
        return reply

    async def _announce(self, text: str) -> None:
        """Tell the model something as a text message. If that would cut into its turn (and its calls), or
        we're reconnecting, it waits in _pending_updates; never here, because callers must not block: a new
        request waits for the old task to end, and that task used to wait right here for the new request."""
        self._pending_updates.append((time.monotonic(), text))
        if self._session is not None and self._can_talk():
            await self._flush_updates(self._session)
        else:
            log.info("update queued: %s", logsafe.text(text))

    async def _tell_updates(self, session) -> None:
        while True:
            await asyncio.sleep(0.2)
            if self._pending_updates and self._can_talk():
                await self._flush_updates(session)

    async def _flush_updates(self, session) -> None:
        """Send the waiting updates as one message (not a burst of replies)."""
        now = time.monotonic()
        batch, self._pending_updates = self._pending_updates, []
        fresh = [(at, t) for at, t in batch if now - at < UPDATE_MAX_AGE]
        if not fresh:
            return
        text = "\n".join(t if now - at < 10 else f"{t} ({int(now - at)} s ago)" for at, t in fresh)
        try:
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("couldn't send %d update(s) (%s); kept for the next session", len(fresh), exc)
            self._pending_updates = fresh + self._pending_updates

    def _set_voice_state(self, state: str) -> None:
        if state != self._voice_state:
            self._voice_state = state
            self._on_voice_state(state)
