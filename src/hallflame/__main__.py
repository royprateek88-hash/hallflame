"""Entry point: Qt overlay on the main thread, Gemini Live + agent on an asyncio thread."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading

from hallflame.config import Settings


def _setup_logging() -> None:
    from logging.handlers import RotatingFileHandler

    from hallflame.config import app_dir

    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # the windowed .exe has no console
        handlers.append(logging.StreamHandler())
    log_dir = app_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers.append(RotatingFileHandler(log_dir / "hallflame.log", maxBytes=2_000_000, backupCount=3,
                                        encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", handlers=handlers)
    for noisy in ("httpx", "google_genai", "google_genai.models", "comtypes", "websockets"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _capture_crashes(log_dir)


_crash_file = None  # kept open for faulthandler


def _capture_crashes(log_dir) -> None:
    """Make every way hallflame can die leave a trace in the logs folder: native crashes (faulthandler writes
    the Python stack of every thread to crash.log), uncaught exceptions on any thread, and Qt fatal messages."""
    import faulthandler
    import threading

    global _crash_file
    try:
        _crash_file = open(log_dir / "crash.log", "a", encoding="utf-8")  # noqa: SIM115
        faulthandler.enable(file=_crash_file, all_threads=True)
    except OSError:
        pass
    log = logging.getLogger("hallflame.crash")
    sys.excepthook = lambda t, v, tb: log.critical("uncaught exception", exc_info=(t, v, tb))
    threading.excepthook = lambda a: log.critical("uncaught exception in thread %s", a.thread and a.thread.name,
                                                  exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler

        qt_log = logging.getLogger("hallflame.qt")

        def qt_message(mode, _context, message) -> None:
            if "SetProcessDpiAwarenessContext" in message:
                return  # expected: hallflame sets DPI awareness itself before Qt starts
            if mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                qt_log.critical("%s", message)
            elif mode == QtMsgType.QtWarningMsg:
                qt_log.warning("%s", message)

        qInstallMessageHandler(qt_message)
    except Exception:  # noqa: BLE001 - logging must never stop the app starting
        pass


async def race_approval(fut: asyncio.Future, cancelled, poll: float = 0.1) -> bool | None:
    """The user's Allow/Deny answer, or None as soon as cancelled() turns true (voice "stop", a new request,
    Esc, quitting). Polls rather than awaiting fut alone: only some of those paths ever resolve fut."""
    while not cancelled():
        await asyncio.wait({fut}, timeout=poll)  # never cancels fut: decide() may still resolve it
        if fut.done():
            return fut.result()
    return None


def on_task_state(state: str, agent, watcher) -> None:
    """A pause never outlives its task (the next one would start out waiting), and the mouse hook only
    runs while a task does."""
    if state != "working":
        agent.paused.clear()
        watcher.reset()
    watcher.set_mouse_hook(state == "working")


def main() -> None:
    _setup_logging()
    from PySide6.QtWidgets import QApplication

    from hallflame.config import MissingKey, save_user_setting
    from hallflame.overlay.setup import app_icon, ask_for_keys
    from hallflame.perception.screen import make_dpi_aware

    make_dpi_aware()
    app = QApplication(sys.argv)
    app.setApplicationName("hallflame")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    try:
        settings = Settings.load()
    except MissingKey:
        values = ask_for_keys(first_run=True)  # first run: ask once, remember in %APPDATA%\hallflame\.env
        if not values:
            sys.exit(0)
        for name, value in values.items():
            save_user_setting(name, value)
        logging.info("saved settings: %s", ", ".join(values))
        settings = Settings.load()

    from hallflame.agent.assistant import Assistant
    from hallflame.agent.backends import make_backend
    from hallflame.agent.core import Agent
    from hallflame.agent.planner import Planner
    from hallflame.agent.workflows import Recorder, Store
    from hallflame.overlay.drawings import DrawLayer
    from hallflame.overlay.window import Overlay
    from hallflame.safety.takeover import TakeoverWatcher
    from hallflame.voice.live import LiveVoice

    loop = asyncio.new_event_loop()
    pending: dict[str, asyncio.Future] = {}
    awaiting_user = threading.Event()  # an approval is open: moving to Allow/Deny isn't a takeover

    async def ask_approval(reason: str) -> bool:
        """Allow/Deny on the pill. Settles as False the moment the task is cancelled or hallflame stops,
        however that happened (voice "stop", a new request, Esc, Stop), and always clears the card + shard."""
        fut = loop.create_future()
        pending["approval"] = fut
        awaiting_user.set()
        overlay.approval_requested.emit(reason)
        drawings.companion_changed.emit("approval", "")  # amber shard, paused at the target
        answer = None
        try:
            answer = await race_approval(fut, lambda: agent.cancel.is_set() or agent.stopped.is_set())
            return bool(answer)
        finally:
            awaiting_user.clear()
            if pending.get("approval") is fut:
                pending.pop("approval")
            overlay.approval_cancelled.emit()  # no-op if the click already closed it
            if answer is None:
                drawings.companion_changed.emit("idle", "")  # no amber "Waiting for you" left behind

    def decide(ok: bool) -> None:
        fut = pending.pop("approval", None)
        if fut and not fut.done():
            drawings.companion_changed.emit("working" if ok else "idle", "")
            loop.call_soon_threadsafe(fut.set_result, ok)

    drawings = DrawLayer()

    def status(text: str) -> None:
        overlay.status_changed.emit(text)
        drawings.status_changed.emit(text)  # errors/stops turn the companion pink

    from hallflame.executor import startapps, win32

    win32.on_cursor_move = lambda x, y: drawings.cursor_moved.emit(float(x), float(y))

    def on_agent_state(s: str) -> None:
        on_task_state(s, agent, watcher)
        overlay.state_changed.emit(s)
        drawings.glow_changed.emit(s == "working")  # edge glow while hallflame is in control
        # shard companion: Working while driving, Done check when the task lands
        drawings.companion_changed.emit("working" if s == "working" else "idle", "")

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
        on_status=lambda t: overlay.status_changed.emit(t),
        on_bad_key=lambda: overlay.change_key_requested.emit(True),
        on_ack=lambda kind: overlay.ack_changed.emit(kind),            # outline sweep: "got it"
        on_net=lambda state, detail: overlay.net_changed.emit(state, detail))  # network icon

    def takeover(why: str) -> None:
        agent.paused.clear()
        # (instant commands too: a long text being typed, or an Allow/Deny card)
        if (agent.task_running or agent.asking or agent.acting.is_set()) and not agent.cancel.is_set():
            agent.user_stop()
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
        agent.user_stop()
        agent.paused.clear()
        decide(False)
        status("Stopped")

    def change_key(rejected: bool) -> None:
        """Right-click → API keys… (or Gemini rejected the key): ask, save, restart."""
        values = ask_for_keys("That Gemini API key didn't work" if rejected else "")
        if not values:
            return
        for name, value in values.items():
            save_user_setting(name, value)
        logging.info("saved settings: %s", ", ".join(values))  # names only, never the keys
        restart()

    def restart() -> None:
        import subprocess

        args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "hallflame"]
        subprocess.Popen(args, cwd=os.getcwd(), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        stop()

    overlay = Overlay(on_text=voice.send_text, on_stop=stop_task, on_mute=set_muted, on_quit=stop,
                      on_hush=voice.hush, on_change_key=change_key)
    overlay.set_decision_handler(decide)
    overlay.orb.playback_level = lambda: voice.player.level  # the "hallflame is speaking" wave
    overlay.net_changed.emit(voice.health.state, voice.health.detail)
    overlay.show()
    startapps.warm()  # read the Start-menu app list now (~1 s) so the first "open Calculator" is instant
    if settings.start_muted:
        overlay.mic.setChecked(True)  # emits toggled → voice.muted = True

    def pause() -> None:  # you grabbed the mouse: hold on until you let go
        logging.info("paused: the user moved the mouse")
        agent.user_paused()
        drawings.companion_changed.emit("paused", "")  # hides the shard: you have the mouse
        status("Paused — you have the mouse")

    def unpause() -> None:
        agent.paused.clear()
        if agent.task_running and not awaiting_user.is_set():
            logging.info("resumed: the mouse is still")
            drawings.companion_changed.emit("working", "")

    def toggle_mic() -> None:  # Ctrl+Alt+Space, on the keyboard-hook thread: never touch widgets here
        overlay.mic_toggle_requested.emit()

    def watch_mouse() -> bool:
        # guide mode and approvals WANT your mouse (follow the highlight, click Allow): that's no takeover
        return agent.task_running and agent.mode != "guide" and not awaiting_user.is_set()

    watcher = TakeoverWatcher(on_takeover=takeover, is_task_running=watch_mouse,
                              is_agent_busy=agent.agent_busy,
                              on_esc=lambda: voice.player.playing and voice.hush(),
                              on_pause=pause, on_resume=unpause, on_hotkey=toggle_mic)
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
