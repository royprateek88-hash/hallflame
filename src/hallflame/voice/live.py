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
    def __init__(self, settings: Settings, assistant: Assistant, on_caption=lambda _t: None):
        self.settings = settings
        self.assistant = assistant
        self.echo = EchoGuard(settings.echo_guard, OUT_RATE)
        self.muted = False
        self._on_caption = on_caption
        self._caption = ""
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
            if not self.muted:
                loop.call_soon_threadsafe(q.put_nowait, self.echo.filter(bytes(indata)))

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
                    if sc and sc.output_transcription and sc.output_transcription.text:
                        self._caption += sc.output_transcription.text
                        self._on_caption(self._caption.strip())
                    if sc and sc.turn_complete:
                        self._caption = ""
                    if msg.tool_call:
                        for fc in msg.tool_call.function_calls:
                            await self.assistant.handle(fc.name, dict(fc.args or {}), self._replier(session, fc))

    @staticmethod
    def _replier(session, fc):
        async def reply(result: str) -> None:
            await session.send_tool_response(function_responses=[
                types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result})])
        return reply
