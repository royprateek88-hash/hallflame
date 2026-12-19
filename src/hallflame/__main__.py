"""Entry point: Qt overlay on the main thread, Gemini Live + agent on an asyncio thread."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading

from hallflame.config import Settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    settings = Settings.load()

    from PySide6.QtWidgets import QApplication

    from hallflame.agent.core import Agent
    from hallflame.overlay.window import Overlay
    from hallflame.safety.takeover import TakeoverWatcher
    from hallflame.voice.live import LiveVoice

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
    agent = Agent(ask_approval, status, speed=settings.speed)
    voice = LiveVoice(settings, agent, on_caption=lambda t: status(f'"{t[-80:]}"'))

    def pause(why: str) -> None:
        if not agent.paused.is_set():
            agent.paused.set()
            status(f"Paused — {why}")

    def resume() -> None:
        agent.paused.clear()
        status("Listening…")

    def stop() -> None:
        agent.stopped.set()
        decide(False)
        app.quit()

    def set_muted(m: bool) -> None:
        voice.muted = m

    overlay = Overlay(on_text=voice.send_text, on_stop=stop, on_resume=resume, on_mute=set_muted)
    overlay.set_decision_handler(decide)
    overlay.show()

    watcher = TakeoverWatcher(on_pause=pause, on_stop=lambda: overlay.status_changed.emit("Stopping") or app.quit())
    watcher.agent_acting = agent.acting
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
