"""Debug the Skydive-style path on the throwaway test form: Gemini Live + screen feed + instant commands.

    uv run python scripts/try_direct.py "Type hello in the Name box, then click Save."
"""

import asyncio
import logging
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


async def main(request: str) -> None:
    from google import genai
    from google.genai import types

    from conftest import TestForm
    from hallflame.agent.assistant import Assistant
    from hallflame.agent.backends import make_backend
    from hallflame.agent.core import Agent
    from hallflame.agent.planner import Planner
    from hallflame.agent.tools import system_prompt
    from hallflame.agent.workflows import Store
    from hallflame.config import Settings
    from hallflame.voice.live import voice_tools
    from hallflame.voice.screenfeed import ScreenFeed

    settings = Settings.load()

    async def approve(_r):
        return True

    agent = Agent(approve, lambda s: None)
    assistant = Assistant(agent, Planner(agent, make_backend(settings)), Store(Path(tempfile.mkdtemp())))
    form = TestForm(Path(tempfile.mkdtemp()))
    cover = None
    t_start = time.perf_counter()

    def stamp(msg):
        print(f"{time.perf_counter() - t_start:6.2f}s  {msg}", flush=True)

    client = genai.Client(api_key=settings.api_key, http_options={"api_version": "v1alpha"})
    cfg = types.LiveConnectConfig(response_modalities=["AUDIO"], system_instruction=system_prompt("silent"),
                                  tools=voice_tools(True), output_audio_transcription=types.AudioTranscriptionConfig())
    try:
        async with client.aio.live.connect(model=settings.live_model, config=cfg) as session:
            feed = ScreenFeed(agent)
            assistant.on_action = feed.poke
            assistant.shown = lambda: feed.shown
            feeder = asyncio.create_task(feed.run(session))
            await asyncio.sleep(2.5)
            cover = None
            if "--behind" in sys.argv:  # cover the form with a 2nd throwaway form (never the user's windows)
                cover = TestForm(Path(tempfile.mkdtemp()))
                await asyncio.sleep(1.5)
            stamp(f"asking: {request}")
            t0 = time.perf_counter()
            assistant.user_words = request
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=request)]), turn_complete=True)
            idle_turns = 0
            async def pump():
                nonlocal idle_turns
                async for msg in session.receive():
                    if msg.tool_call:
                        idle_turns = 0
                        for fc in msg.tool_call.function_calls:
                            from hallflame.executor import win32 as _w
                            stamp(f"tool {fc.name} {dict(fc.args or {})}  [front: {_w._title(_w.user32.GetForegroundWindow())}]")

                            async def reply(r, fc=fc):
                                stamp(f"  -> {r[:110]}")
                                await session.send_tool_response(function_responses=[
                                    types.FunctionResponse(id=fc.id, name=fc.name, response={"result": r})])
                            await assistant.handle(fc.name, dict(fc.args or {}), reply)
                    sc = msg.server_content
                    if sc and sc.output_transcription and sc.output_transcription.text:
                        stamp(f"said: {sc.output_transcription.text}")
                    if sc and sc.turn_complete:
                        stamp("turn complete")
                        idle_turns += 1
            try:
                await asyncio.wait_for(pump(), timeout=45)
            except asyncio.TimeoutError:
                stamp("stopped listening (45s)")
            feeder.cancel()
            stamp(f"elapsed since request: {time.perf_counter() - t0:.1f}s")
    finally:
        if "--behind" in sys.argv and cover is not None:
            print("COVER FORM STATE:", cover.close(), "| cover title:", cover.title, "| target title:", form.title)
        print("FORM STATE:", form.close())


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    import uiautomation as auto

    from hallflame.perception.screen import make_dpi_aware

    make_dpi_aware()
    with auto.UIAutomationInitializerInThread():
        args = [a for a in sys.argv[1:] if not a.startswith('--')]
        asyncio.run(main(args[0] if args else 'Type "hello world" in the Name box, then click Save.'))
