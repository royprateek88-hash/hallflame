"""Entry point: Qt overlay on the main thread, Gemini Live + agent on an asyncio thread."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import threading

from hallflame import logsafe
from hallflame.config import Settings


def _setup_logging() -> None:
    from logging.handlers import RotatingFileHandler

    from hallflame.config import app_dir

    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # the windowed .exe has no console
        handlers.append(logging.StreamHandler())
    log_dir = app_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        cleaned = logsafe.clean_old(log_dir)
    except OSError:
        cleaned = False
    handlers.append(RotatingFileHandler(log_dir / "hallflame.log", maxBytes=2_000_000, backupCount=3,
                                        encoding="utf-8"))
    for h in handlers:
        h.setFormatter(logsafe.SafeFormatter("%(asctime)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=handlers)
    if not cleaned:
        logging.warning("older logs are in use and still hold what was said; cleaned at the next start")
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


class PrivateList:
    """The apps hallflame never looks at, as the pill's menu edits them (saved in .env)."""

    def __init__(self, changed):
        self._changed = changed

    def names(self) -> tuple[str, ...]:
        from hallflame.perception import private

        return private.apps()

    def front(self) -> tuple[str, str] | None:
        from hallflame.executor import win32
        from hallflame.perception import private

        return private.entry_for(win32.target_window())

    def toggle(self, name: str) -> None:
        from hallflame.config import save_user_setting
        from hallflame.perception import private

        names = [n for n in private.apps() if n.lower() != name.lower()]
        if len(names) == len(private.apps()):
            names.append(name)
        private.set_apps(names)
        self._changed()
        save_user_setting("HALLFLAME_PRIVATE_APPS", ", ".join(private.apps()))


def main() -> None:
    _setup_logging()
    from PySide6.QtWidgets import QApplication

    from hallflame.config import MissingKey, memory_dir, reminders_file, save_user_setting, skills_dir, soul_file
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

    from hallflame.perception import private

    private.set_apps(settings.private_apps)  # before anything reads the screen

    from hallflame.agent.assistant import Assistant
    from hallflame.agent.backends import make_backend
    from hallflame.agent.core import Agent
    from hallflame.agent.planner import Planner
    from hallflame.agent.memory import Memory
    from hallflame.agent.skills import SkillStore
    from hallflame.agent import research
    from hallflame.agent.reminders import Reminders, Scheduler
    from hallflame.overlay.card import Cards
    from hallflame.overlay.memory import MemoryWindow
    from hallflame.agent.soul import ensure_file
    from hallflame.agent.workflows import Recorder, Store
    from hallflame.overlay.drawings import DrawLayer, system_pointer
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
        if (old := pending.get("approval")) is not None and not old.done():
            old.set_result(False)  # its card is replaced by this one: nobody can answer it any more
        pending["approval"] = fut
        awaiting_user.set()
        overlay.approval_requested.emit(reason)
        if agent.task_running:
            voice.ask_for_ok(reason)
        drawings.companion_changed.emit("approval", "")  # amber shard
        answer = None
        try:
            answer = await race_approval(fut, lambda: agent.cancel.is_set() or agent.stopped.is_set())
            return bool(answer)
        finally:
            awaiting_user.clear()
            voice.recovered()  # answered: no need to ask out loud any more
            if pending.get("approval") is fut:
                pending.pop("approval")
            overlay.approval_cancelled.emit()  # no-op if the click already closed it
            if answer is None:
                drawings.companion_changed.emit("idle", "")  # no amber "Your OK?" left behind

    def decide(ok: bool) -> None:
        fut = pending.pop("approval", None)
        if fut and not fut.done():
            goes_on = ok or agent.task_running and not agent.cancel.is_set()  # (a denied step doesn't end a task)
            drawings.companion_changed.emit("working" if goes_on else "idle", "")
            loop.call_soon_threadsafe(fut.set_result, ok)

    from hallflame.executor import syscursor

    syscursor.restore(only_if_left=True)  # a crash that also took the guard down left the shard on
    if settings.shard_cursor:
        syscursor.start_guard()
    drawings = DrawLayer(system_pointer() if settings.shard_cursor else None)
    acting = threading.Event()  # an instant command is running
    app.aboutToQuit.connect(drawings.restore_pointer)

    def status(text: str) -> None:
        overlay.status_changed.emit(text)
        drawings.status_changed.emit(text)  # the action's word on the chip; errors and stops colour it

    from hallflame.executor import startapps, win32

    win32.on_cursor_move = lambda x, y: drawings.cursor_moved.emit(float(x), float(y))

    def on_agent_state(s: str) -> None:
        on_task_state(s, agent, watcher)
        if s == "idle" and agent.cancel.is_set():
            s = "stopped"  # by you or by a newer request: never a green "Done"
        overlay.state_changed.emit(s)
        drawings.glow_changed.emit(s == "working")  # edge glow while hallflame is in control
        # your pointer as the shard: Working while driving, Done when the task lands (unless an instant command
        # just replaced that task: then it goes on)
        drawings.companion_changed.emit("working" if acting.is_set() else s, "")

    agent = Agent(ask_approval, status, speed=settings.speed, draw=drawings.shapes_changed.emit,
                  on_state=on_agent_state,
                  on_steps=lambda steps: overlay.steps_changed.emit(steps))
    planner = Planner(agent, make_backend(settings))
    planner.recorder = Recorder(agent)
    planner.about = settings.soul.planner_text()
    memory = Memory(memory_dir())
    reminders = Reminders(reminders_file(), memory)
    reminders.nudges = settings.nudges
    researcher = research.Research(agent, make_backend(settings, research.PROMPT, research.DECLARATIONS))
    assistant = Assistant(agent, planner, Store(settings.workflows_dir), SkillStore(skills_dir()), memory, researcher,
                          reminders)

    def on_busy(on: bool, outcome: str) -> None:
        """An instant command ("open Chrome") starts or ends: show it like a task, on the pill and the pointer."""
        if on == acting.is_set():
            return
        acting.set() if on else acting.clear()
        if on:
            agent.trouble = ""
        overlay.acting_changed.emit(on, outcome)
        drawings.companion_changed.emit("working" if on else (outcome or "off"),
                                        agent.trouble if outcome == "error" else "")

    assistant.on_busy = on_busy
    voice = LiveVoice(
        settings, assistant,
        on_caption=lambda t: overlay.caption_changed.emit(t),
        on_level=lambda lvl: overlay.level_changed.emit(min(1.0, lvl)),
        on_voice_state=lambda s: overlay.state_changed.emit(s),  # listening / thinking / speaking
        on_status=lambda t: overlay.status_changed.emit(t),
        on_bad_key=lambda: overlay.change_key_requested.emit(True),
        on_ack=lambda kind: overlay.ack_changed.emit(kind),            # outline sweep: "got it"
        on_net=lambda state, detail: overlay.net_changed.emit(state, detail),  # network icon
        on_mic=lambda found: overlay.mic_found_changed.emit(found))

    def trouble(label: str, why: str) -> None:
        """A step of a task didn't work: the chip says what, the voice says why (an instant command's error goes
        straight back to the voice model, which explains it itself)."""
        if agent.task_running and not agent.cancel.is_set():  # (a stopped or replaced task has nothing to explain)
            drawings.companion_changed.emit("trouble", label)
            voice.explain(label, why)

    agent.on_trouble = trouble
    agent.on_recovered = voice.recovered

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
        agent.cancel.set()  # a long text being typed ends now, not after the app is gone
        decide(False)
        app.quit()

    def set_muted(m: bool) -> None:
        voice.muted = m  # (the screen feed pauses with it)

    def set_sharing(on: bool) -> None:
        voice.feed.enabled = on
        logging.info("screen sharing %s", "on" if on else "off")
        save_user_setting("HALLFLAME_SCREEN_FEED", "on" if on else "off")

    def private_changed() -> None:  # on the GUI thread; the readings belong to the asyncio thread
        logging.info("private apps changed (%d listed)", len(private.apps()))
        loop.call_soon_threadsafe(agent.forget_screen)
        loop.call_soon_threadsafe(voice.feed.forget)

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
        args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "hallflame"]
        subprocess.Popen(args, cwd=os.getcwd(), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        stop()

    def open_personality() -> None:
        subprocess.Popen(["notepad.exe", str(ensure_file(soul_file()))])
        overlay.notice.emit("Save the file and restart hallflame to use your changes")

    def open_skills() -> None:
        skills_dir().mkdir(parents=True, exist_ok=True)
        os.startfile(skills_dir())

    def toggle_nudges() -> None:
        reminders.nudges = not reminders.nudges
        save_user_setting("HALLFLAME_NUDGES", "on" if reminders.nudges else "off")
        overlay.notice.emit("I'll suggest things you usually do (3 a day at most)" if reminders.nudges
                            else "No more suggestions")

    memory_window = MemoryWindow(memory, reminders)
    overlay = Overlay(on_text=voice.send_text, on_stop=stop_task, on_mute=set_muted, on_quit=stop,
                      on_hush=voice.hush, on_change_key=change_key,
                      on_share=set_sharing, private=PrivateList(private_changed),
                      menu=(("Personality…", open_personality), ("Skills…", open_skills), ("Memory…", memory_window.open),
                            (lambda: "Stop suggesting things I usually do" if reminders.nudges
                             else "Suggest things I usually do", toggle_nudges)))
    cards = Cards(overlay, voice.send_text, reminders)
    researcher.on_answer = cards.answer.emit
    assistant.on_reminder_answered = cards.drop.emit
    if not settings.screen_feed:
        overlay.eye.blockSignals(True)  # (already saved: only show it)
        overlay.set_sharing(False)
        overlay.eye.blockSignals(False)
        overlay._show_eye()
    overlay.set_decision_handler(decide)
    overlay.orb.playback_level = lambda: voice.player.level  # the "Speaking" bars
    overlay.net_changed.emit(voice.health.state, voice.health.detail)
    overlay.show()
    startapps.warm()  # read the Start-menu app list now (~1 s) so the first "open Calculator" is instant
    if settings.start_muted:
        overlay.mic.setChecked(True)  # emits toggled → voice.muted = True

    def pause() -> None:  # you grabbed the mouse: hold on until you let go
        logging.info("paused: the user moved the mouse")
        agent.user_paused()
        overlay.paused_changed.emit(True)
        drawings.companion_changed.emit("paused", "")  # your own pointer back: you have the mouse
        status("Paused — you have the mouse")

    def unpause() -> None:
        agent.paused.clear()
        overlay.paused_changed.emit(False)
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
            async def say(r, note: str) -> None:
                if r.urgent or settings.talk != "silent":
                    await voice.say_reminder(f"{r.text}" + (f" ({note})" if note else ""))

            watching = loop.create_task(Scheduler(reminders, cards.reminder.emit, cards.suggestion.emit, say).run())
            try:
                loop.run_until_complete(voice.run())
            except Exception as exc:  # noqa: BLE001
                logging.exception("voice session ended")
                status(f"Error: {logsafe.error(exc)}")
            loop.run_until_complete(watching)  # no voice (a rejected key, say): reminders still come
        except Exception as exc:
            logging.exception("voice session ended")
            status(f"Error: {exc}")

    threading.Thread(target=run_loop, daemon=True, name="live").start()
    code = app.exec()
    drawings.restore_pointer()
    watcher.stop()
    sys.exit(code)


if __name__ == "__main__":
    main()
