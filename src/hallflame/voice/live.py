"""Gemini Live session: mic in, spoken replies out. PC work is handed to the Assistant / planner.

Robustness:
- Reconnects automatically (with session resumption, so the conversation continues) when the server
  closes the connection — e.g. error 1008/1011, the ~10 min connection limit, or a `go_away` notice.
- Never answers a tool call the server cancelled (that's a protocol violation → 1008). If a task's
  result can't go back as a tool response (cancelled / reconnected meanwhile), it's told to the model
  as a short text update instead, so you still hear the outcome.
- Long tasks are NON_BLOCKING tools: the model keeps listening and talking while they run.
"""

from __future__ import annotations

import asyncio
import logging
import time

import numpy as np
from google import genai
from google.genai import types

from hallflame.agent.assistant import Assistant
from hallflame.agent.tools import LONG_TOOLS, VOICE_DECLARATIONS, system_prompt
from hallflame.config import Settings
from hallflame.voice.echo import EchoGuard, Player
from hallflame.voice.health import NetHealth
from hallflame.voice.screenfeed import ScreenFeed

log = logging.getLogger(__name__)

IN_RATE, OUT_RATE, CHUNK = 16_000, 24_000, 1_600  # 100 ms mic chunks
RECONNECT_DELAYS = (0.5, 1, 2, 5, 10)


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


class LiveVoice:
    def __init__(self, settings: Settings, assistant: Assistant, on_caption=lambda _t: None,
                 on_level=lambda _l: None, on_voice_state=lambda _s: None, on_status=lambda _s: None,
                 on_bad_key=lambda: None, on_ack=lambda _k: None, on_net=lambda _s, _d: None):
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
        assistant.shown = lambda: self.feed.shown
        self._on_caption = on_caption          # text for the bar's second line
        self._on_level = on_level              # mic loudness 0..1 (animates the flame)
        self._on_voice_state = on_voice_state  # "listening" | "speaking"
        self._on_status = on_status
        self._on_bad_key = on_bad_key      # Gemini rejected the API key: ask for a new one
        self._on_ack = on_ack              # "received": hallflame got your request (the pill outline sweeps)
        self.health = NetHealth(on_net)    # network state for the pill's network icon
        self._asked_at: float | None = None  # when you last finished saying / typing something
        self._voice_state = ""
        self._caption = ""
        self._heard = ""
        self._text_queue: asyncio.Queue[str] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session = None
        self._resume_handle: str | None = None
        self._cancelled: set[str] = set()
        self._mic_q: asyncio.Queue[bytes] | None = None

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

    def _config(self) -> types.LiveConnectConfig:
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=system_prompt(self.settings.talk),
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
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        self._mic_q = asyncio.Queue(maxsize=50)
        # Live sessions are only served on v1alpha for this key; v1beta/v1 return HTTP 404.
        client = genai.Client(api_key=self.settings.api_key, http_options={"api_version": "v1alpha"})
        self.player.start()
        probes = asyncio.create_task(self.health.run_probes())
        attempt = 0
        with sd.RawInputStream(samplerate=IN_RATE, channels=1, dtype="int16", blocksize=CHUNK,
                               callback=self._mic_callback):
            while True:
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
                attempt += 1
                self._on_status("Reconnecting…")
                await asyncio.sleep(delay)

    async def _run_session(self, session) -> None:
        tasks = [asyncio.create_task(c) for c in (self._send_mic(session), self._typed(session),
                                                  self._receive(session), self.feed.run(session))]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception():
                    raise t.exception()
        finally:
            for t in tasks:
                t.cancel()

    # ------------------------------------------------------------------ audio in

    def _mic_callback(self, indata, _frames, _time, _status) -> None:
        if self.muted or self._loop is None:
            self._on_level(0.0)
            return
        raw = bytes(indata)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        level = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
        chunk = self.echo.filter(raw, level)
        self._on_level(0.0 if not any(chunk[:64]) and self.echo.speaking else level / 6000.0)
        self._set_voice_state("speaking" if self.echo.speaking and not self.echo.barged_in else "listening")

        def put():
            if self._mic_q is not None and not self._mic_q.full():
                self._mic_q.put_nowait(chunk)
        self._loop.call_soon_threadsafe(put)

    async def _send_mic(self, session) -> None:
        while True:
            data = await self._mic_q.get()
            await session.send_realtime_input(audio=types.Blob(data=data, mime_type=f"audio/pcm;rate={IN_RATE}"))

    async def _typed(self, session) -> None:
        while True:
            text = await self._text_queue.get()
            self.assistant.user_words = text
            self._asked_at = time.monotonic()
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
            self._cancelled.update(msg.tool_call_cancellation.ids)
            log.info("server cancelled tool calls %s", msg.tool_call_cancellation.ids)
        if self._asked_at is not None and (msg.data or msg.tool_call or (
                msg.server_content and msg.server_content.output_transcription)):
            # first sign of an answer: acknowledge, and note how long it took (network health)
            self.health.reply(time.monotonic() - self._asked_at)
            self._asked_at = None
            self._on_ack("received")
        if msg.data:
            if not self.player.playing:
                self.echo.new_reply()
            if not self.echo.barged_in:
                self.player.write(msg.data)
        sc = msg.server_content
        if sc and sc.interrupted:
            self.player.flush()
        if sc and sc.input_transcription and sc.input_transcription.text:
            self._heard += sc.input_transcription.text
            self._asked_at = time.monotonic()  # (the last words of a request arrive right as you finish)
            self.assistant.user_words = self._heard.strip()
            self._on_caption(f'You: "{self._heard.strip()}"')
        if sc and sc.output_transcription and sc.output_transcription.text:
            self._heard = ""
            self._caption += sc.output_transcription.text
            self._on_caption(f"hallflame: {self._caption.strip()}")
        if sc and sc.turn_complete:
            self._caption = ""
            self._heard = ""
            self.echo.new_reply()
        if msg.tool_call:
            for fc in msg.tool_call.function_calls:
                await self.assistant.handle(fc.name, dict(fc.args or {}), self._replier(session, fc))

    def _replier(self, session, fc):
        long_running = self.non_blocking and fc.name in LONG_TOOLS

        async def reply(result: str) -> None:
            current = self._session
            if fc.id in self._cancelled or current is not session:
                # can't answer that call any more (cancelled, or we reconnected) → tell the model as text
                self._cancelled.discard(fc.id)
                await self._announce(f"(update from hallflame, not the user) {fc.name} finished: {result}")
                return
            response = types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result})
            if long_running:
                # success → SILENT (no "done!" chatter); failures and questions → speak when idle
                quiet = self.settings.talk == "silent" and result.startswith("done")
                response.scheduling = (types.FunctionResponseScheduling.SILENT if quiet
                                       else types.FunctionResponseScheduling.WHEN_IDLE)
            try:
                await session.send_tool_response(function_responses=[response])
            except Exception as exc:  # noqa: BLE001
                log.warning("couldn't send tool response (%s); announcing instead", exc)
                await self._announce(f"(update from hallflame, not the user) {fc.name} finished: {result}")
        return reply

    async def _announce(self, text: str) -> None:
        if self._session is None:
            return
        try:
            await self._session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("couldn't announce update: %s", exc)

    def _set_voice_state(self, state: str) -> None:
        if state != self._voice_state:
            self._voice_state = state
            self._on_voice_state(state)
