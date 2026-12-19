"""Gemini Live session: mic in, spoken replies out. PC work is handed to the Assistant / planner."""

from __future__ import annotations

import asyncio
import logging

import numpy as np
import sounddevice as sd
from google import genai
from google.genai import types

from hallflame.agent.assistant import Assistant
from hallflame.agent.tools import VOICE_TOOLS, system_prompt
from hallflame.config import Settings
from hallflame.voice.echo import EchoGuard

log = logging.getLogger(__name__)

IN_RATE, OUT_RATE, CHUNK = 16_000, 24_000, 1_600  # 100 ms mic chunks


class LiveVoice:
    def __init__(self, settings: Settings, assistant: Assistant, on_caption=lambda _t: None,
                 on_level=lambda _l: None, on_voice_state=lambda _s: None):
        self.settings = settings
        self.assistant = assistant
        self.echo = EchoGuard(settings.echo_guard, OUT_RATE)
        self.muted = False
        self._on_caption = on_caption      # text for the bar's second line
        self._on_level = on_level          # mic loudness 0..1 (animates the flame)
        self._on_voice_state = on_voice_state  # "listening" | "speaking"
        self._voice_state = ""
        self._caption = ""
        self._heard = ""
        self._text_queue: asyncio.Queue[str] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None

    def send_text(self, text: str) -> None:
        """Thread-safe: queue a typed command (text fallback)."""
        if self._loop:
            self._loop.call_soon_threadsafe(self._text_queue.put_nowait, text)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        # Live sessions are only served on v1alpha for this key; v1beta/v1 return HTTP 404.
        client = genai.Client(api_key=self.settings.api_key, http_options={"api_version": "v1alpha"})
        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=system_prompt(self.settings.talk),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            tools=VOICE_TOOLS,
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.settings.voice))),
        )
        async with client.aio.live.connect(model=self.settings.live_model, config=config) as session:
            log.info("Live session open (voice %s / %s, planner %s, echo guard %s)", self.settings.live_model,
                     self.settings.voice, self.assistant.planner.backend.name,
                     "on" if self.echo.enabled else "off")
            await asyncio.gather(self._mic(session), self._typed(session), self._receive(session))

    async def _mic(self, session) -> None:
        q: asyncio.Queue[bytes] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def cb(indata, _frames, _time, _status):
            if self.muted:
                self._on_level(0.0)
                return
            chunk = self.echo.filter(bytes(indata))
            samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
            self._on_level(float(np.sqrt(np.mean(samples * samples))) / 6000.0 if samples.size else 0.0)
            self._set_voice_state("speaking" if self.echo.speaking else "listening")
            loop.call_soon_threadsafe(q.put_nowait, chunk)

        with sd.RawInputStream(samplerate=IN_RATE, channels=1, dtype="int16", blocksize=CHUNK, callback=cb):
            while True:
                data = await q.get()
                await session.send_realtime_input(
                    audio=types.Blob(data=data, mime_type=f"audio/pcm;rate={IN_RATE}"))

    async def _typed(self, session) -> None:
        while True:
            text = await self._text_queue.get()
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)

    async def _receive(self, session) -> None:
        with sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16") as speaker:
            while True:
                async for msg in session.receive():
                    if msg.data:
                        samples = np.frombuffer(msg.data, dtype=np.int16)
                        self.echo.on_playback(len(samples))
                        speaker.write(samples)
                    sc = msg.server_content
                    if sc and sc.interrupted:
                        speaker.abort(); speaker.start()  # drop queued audio
                        self.echo.on_interrupted()
                    if sc and sc.input_transcription and sc.input_transcription.text:
                        self._heard += sc.input_transcription.text
                        self._on_caption(f'You: "{self._heard.strip()}"')
                    if sc and sc.output_transcription and sc.output_transcription.text:
                        self._heard = ""
                        self._caption += sc.output_transcription.text
                        self._on_caption(f"hallflame: {self._caption.strip()}")
                    if sc and sc.turn_complete:
                        self._caption = ""
                        self._heard = ""
                    if msg.tool_call:
                        for fc in msg.tool_call.function_calls:
                            await self.assistant.handle(fc.name, dict(fc.args or {}), self._replier(session, fc))

    def _set_voice_state(self, state: str) -> None:
        if state != self._voice_state:
            self._voice_state = state
            self._on_voice_state(state)

    @staticmethod
    def _replier(session, fc):
        async def reply(result: str) -> None:
            await session.send_tool_response(function_responses=[
                types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result})])
        return reply
