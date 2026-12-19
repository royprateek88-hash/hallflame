"""Entry point: Qt overlay on the main thread, Gemini Live + agent on an asyncio thread."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading

from hallflame.config import Settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    for noisy in ("httpx", "google_genai", "google_genai.models", "comtypes"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = Settings.load()

    from PySide6.QtWidgets import QApplication

    from hallflame.agent.assistant import Assistant
    from hallflame.agent.backends import make_backend
    from hallflame.agent.core import Agent
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Recorder, Store
    from hallflame.overlay.drawings import DrawLayer
    from hallflame.overlay.window import Overlay
    from hallflame.perception.screen import make_dpi_aware
    from hallflame.safety.takeover import TakeoverWatcher
    from hallflame.voice.live import LiveVoice

    make_dpi_aware()
    app = QApplication(sys.argv)
    loop = asyncio.new_event_loop()
    pending: dict[str, asyncio.Future] = {}

    async def ask_approval(reason: str) -> bool:
        fut = loop.create_future()
        pending["approval"] = fut
        overlay.approval_requested.emit(reason)
        return await fut

    def decide(ok: bool) -> None:
        fut = pending.pop("approval", None)
        if fut and not fut.done():
            loop.call_soon_threadsafe(fut.set_result, ok)

    status = lambda text: overlay.status_changed.emit(text)  # noqa: E731
    drawings = DrawLayer()
    from hallflame.executor import win32

    win32.on_cursor_move = lambda x, y: drawings.cursor_moved.emit(float(x), float(y))

    def on_agent_state(s: str) -> None:
        overlay.state_changed.emit(s)
        drawings.glow_changed.emit(s == "working")  # edge glow while hallflame is in control

    agent = Agent(ask_approval, status, speed=settings.speed, draw=drawings.shapes_changed.emit,
                  on_state=on_agent_state,
                  on_steps=lambda steps: overlay.steps_changed.emit(steps))
    planner = Planner(agent, make_backend(settings))
    planner.recorder = Recorder(agent)
    assistant = Assistant(agent, planner, Store(settings.workflows_dir))
    voice = LiveVoice(
        settings, assistant,
        on_caption=lambda t: overlay.caption_changed.emit(t),
        on_level=lambda lvl: overlay.level_changed.emit(min(1.0, lvl)),
        # the flame shows "working" while a task runs; otherwise listening / speaking
        on_voice_state=lambda s: None if agent.task_running else overlay.state_changed.emit(s),
        on_status=lambda t: overlay.status_changed.emit(t))

    def takeover(why: str) -> None:
        if agent.task_running and not agent.cancel.is_set():
            agent.cancel.set()
            decide(False)
            status(f"Stopped — {why}. Your turn.")

    def resume() -> None:
        agent.paused.clear()
        status("Listening…")

    def stop() -> None:
        agent.stopped.set()
        decide(False)
        app.quit()

    def set_muted(m: bool) -> None:
        voice.muted = m

    def stop_task() -> None:
        agent.cancel.set()
        decide(False)
        status("Stopped")

    overlay = Overlay(on_text=voice.send_text, on_stop=stop_task, on_mute=set_muted, on_quit=stop,
                      on_hush=voice.hush)
    overlay.set_decision_handler(decide)
    overlay.show()

    watcher = TakeoverWatcher(on_takeover=takeover, is_task_running=lambda: agent.task_running,
                              is_agent_busy=agent.agent_busy,
                              on_esc=lambda: voice.player.playing and voice.hush())
    watcher.start()

    def run_loop() -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(voice.run())
        except Exception as exc:
            logging.exception("voice session ended")
            status(f"Error: {exc}")

    threading.Thread(target=run_loop, daemon=True, name="live").start()
    code = app.exec()
    watcher.stop()
    sys.exit(code)


if __name__ == "__main__":
    main()
