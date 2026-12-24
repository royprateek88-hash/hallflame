"""Overlay / companion / takeover state fixes (offscreen Qt; never touches real windows or the real mouse)."""

import asyncio
import sys
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(sys.argv)


def _overlay():
    from hallflame.overlay.window import Overlay

    calls = {"text": [], "mute": []}
    o = Overlay(on_text=calls["text"].append, on_stop=lambda: None, on_mute=calls["mute"].append)
    return o, calls


def _pump(app, seconds=0.0):
    end = time.monotonic() + seconds
    app.processEvents()
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
    app.processEvents()


# ---------------------------------------------------------------- mute hotkey


def test_mute_hotkey_from_hook_thread_stays_in_sync(app):
    o, calls = _overlay()
    for expected in (True, False, True):
        t = threading.Thread(target=o.mic_toggle_requested.emit)  # like pynput's hook thread
        t.start()
        t.join()
        _pump(app)
        assert o.mic.isChecked() is expected
        assert calls["mute"][-1] is expected
        assert o.presence.muted is expected
        assert o.orb.state == ("muted" if expected else "listening")
    assert calls["mute"] == [True, False, True], "each press flips the mic exactly once"


# ---------------------------------------------------------------- approval


def test_approval_card_dismissed_when_cancelled(app):
    o, _ = _overlay()
    o.state_changed.emit("working")
    o.approval_requested.emit('click "Send"')
    assert not o.allow.isHidden() and o.orb.state == "approval"
    o.approval_cancelled.emit()
    assert o.allow.isHidden() and o.deny.isHidden() and not o._approval
    assert o.orb.state == "working"
    o.status_changed.emit("Stopped")
    assert o.text.full_text() == "Stopped", "notices aren't swallowed by a stale approval"
    o.approval_cancelled.emit()  # harmless when nothing is open
    assert o.text.full_text() == "Stopped"


def test_approval_card_dismissed_when_task_ends(app):
    o, _ = _overlay()
    o.state_changed.emit("working")
    o.approval_requested.emit("close window")
    o.state_changed.emit("idle")
    assert o.allow.isHidden() and not o._approval and o.orb.state == "done"


def test_race_approval_returns_on_cancel_without_an_answer():
    from hallflame.__main__ import race_approval

    async def scenario():
        loop = asyncio.get_running_loop()
        cancel = threading.Event()
        fut = loop.create_future()
        loop.call_later(0.15, cancel.set)  # e.g. a voice "stop": nothing resolves the future
        started = time.monotonic()
        answer = await race_approval(fut, cancel.is_set, poll=0.02)
        took = time.monotonic() - started
        assert answer is None and took < 1.0 and not fut.cancelled()
        fut2 = loop.create_future()
        loop.call_later(0.05, fut2.set_result, True)  # the user clicked Allow
        assert await race_approval(fut2, lambda: False, poll=0.02) is True

    asyncio.run(scenario())


# ---------------------------------------------------------------- typed command box


def test_empty_typed_box_closes_when_pill_loses_focus(app, monkeypatch):
    from PySide6.QtCore import QEvent

    o, _ = _overlay()
    compact = o.width()
    o._toggle_input()
    assert not o.input.isHidden() and o.width() > compact
    monkeypatch.setattr(o, "isActiveWindow", lambda: False)
    o.changeEvent(QEvent(QEvent.ActivationChange))
    _pump(app, 0.3)
    assert o.input.isHidden()
    o._layout_controls()
    _pump(app, 0.3)
    assert o.width() == compact


def test_half_typed_command_survives_focus_loss(app, monkeypatch):
    from PySide6.QtCore import QEvent

    o, _ = _overlay()
    o._toggle_input()
    o.input.setText("open notepad")
    monkeypatch.setattr(o, "isActiveWindow", lambda: False)
    o.changeEvent(QEvent(QEvent.ActivationChange))
    _pump(app, 0.05)
    assert not o.input.isHidden()


# ---------------------------------------------------------------- status notices


def test_target_names_dont_trigger_notices_or_errors(app):
    o, _ = _overlay()
    for progress in ('Clicking "No thanks"', "Opening Casino Royale", 'Clicking "Failed downloads"',
                     "Switching to Error log - Notepad"):
        o.status_changed.emit(progress)
        assert o.text.isHidden(), progress
        assert o._ack is None, progress
    o.status_changed.emit("Couldn't finish")
    assert not o.text.isHidden() and o._ack[0] == "error"


def test_ready_clears_reconnecting_notice(app):
    o, _ = _overlay()
    o.status_changed.emit("Reconnecting…")
    assert not o.text.isHidden()
    o.status_changed.emit("Ready")
    assert o.text.isHidden()


# ---------------------------------------------------------------- repaint rate


def test_idle_pill_repaints_at_30_fps_not_60(app):
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QGuiApplication

    from hallflame.overlay import window

    class Counter(QObject):
        def __init__(self):
            super().__init__()
            self.n = 0

        def eventFilter(self, _obj, e):  # noqa: N802
            if e.type() == QEvent.Paint:
                self.n += 1
            return False

    o, _ = _overlay()
    assert not o.orb.findChildren(type(o._anim)), "the flame has no timer of its own"
    o._animate()
    assert o._anim.interval() == window.FRAME_REST_MS, "slow breathing only"
    o.level_changed.emit(0.5)
    o.level_changed.emit(0.5)  # HEAR_CHUNKS = 2
    o._animate()
    assert o._anim.interval() == window.FRAME_IDLE_MS, "someone is talking"
    o.presence._heard_until = 0.0
    o._start_ack("received")
    o._animate()
    assert o._anim.interval() == window.FRAME_FAST_MS, "60 fps only while the sweep runs"
    o._ack = (o._ack[0], time.monotonic() - 5)
    o._animate()
    assert o._anim.interval() == window.FRAME_REST_MS
    if QGuiApplication.platformName() != "offscreen":
        return  # measuring paints needs a shown window: only offscreen, never on the real desktop
    counter = Counter()
    o.orb.installEventFilter(counter)
    o.show()
    try:
        _pump(app, 0.4)
        counter.n = 0
        _pump(app, 1.0)
        idle = counter.n
        assert o._anim.interval() >= 30
        assert 5 <= idle <= 40, f"idle flame repainted {idle} times a second"
        o.state_changed.emit("working")
        _pump(app, 0.2)
        counter.n = 0
        _pump(app, 1.0)
        assert counter.n <= 40, f"working pill repainted {counter.n} times a second"
    finally:
        o.hide()
    assert not o._anim.isActive(), "no animation while hidden"


# ---------------------------------------------------------------- pause / takeover


def test_pause_cleared_when_task_ends():
    from hallflame.__main__ import on_task_state
    from hallflame.safety.takeover import TakeoverWatcher

    agent = SimpleNamespace(paused=threading.Event())
    events = []
    w = TakeoverWatcher(events.append, lambda: True, lambda: False, on_pause=lambda: agent.paused.set())
    w.handle_move(0, 0, False, now=10.0)
    w.handle_move(80, 0, False, now=10.1)
    assert agent.paused.is_set() and w._paused
    on_task_state("idle", agent, w)
    assert not agent.paused.is_set() and not w._paused


def test_takeover_ignores_slow_drift_and_resting_hand():
    from hallflame.safety.takeover import TakeoverWatcher

    events = []
    w = TakeoverWatcher(events.append, lambda: True, lambda: False,
                        on_pause=lambda: events.append("pause"), on_resume=lambda: events.append("resume"))
    for i in range(40):  # 1 px every 0.1 s: 40 px over 4 s is drift, not a grab
        w.handle_move(i, 0, False, now=i * 0.1)
    assert events == []
    w.handle_move(100, 0, False, now=5.0)
    w.handle_move(140, 0, False, now=5.1)
    assert events == ["pause"]
    for i in range(20):  # the hand rests on the mouse: 1 px of noise keeps arriving
        w.handle_move(140 + i % 2, 0, False, now=5.2 + i * 0.1)
    w.check_resume(now=6.7)
    assert events == ["pause", "resume"], "sensor noise doesn't hold the task paused"


def test_mouse_hook_only_installed_after_start():
    from hallflame.safety.takeover import TakeoverWatcher

    w = TakeoverWatcher(print, lambda: True, lambda: False)
    w.set_mouse_hook(True)  # not started: never hooks the real mouse
    assert w._mouse is None


# ---------------------------------------------------------------- companion


def _layer(monkeypatch, pos=(500.0, 400.0)):
    from hallflame.overlay.drawings import DrawLayer

    layer = DrawLayer()
    monkeypatch.setattr(layer, "_pointer", lambda: pos)
    return layer


def test_halo_tracks_pointer_and_keeps_flight_trail(app, monkeypatch):
    pos = {"p": (500.0, 400.0)}
    from hallflame.overlay.drawings import DrawLayer

    layer = DrawLayer()
    monkeypatch.setattr(layer, "_pointer", lambda: pos["p"])
    layer._set_companion("working")
    layer._move_companion(600, 380)
    assert layer._companion_visible(time.monotonic())
    assert len(layer._comp_history) == 1
    pos["p"] = (650.0, 370.0)
    layer._track(time.monotonic())
    assert layer._comp_pos == (650.0, 370.0)


def test_stop_shows_neutral_stopped_and_lingers(app, monkeypatch):
    layer = _layer(monkeypatch)
    layer._set_companion("working")
    layer._on_status("Stopped — you pressed Esc twice. Your turn.")
    assert layer._comp_state == "stopped" and layer._comp_label == ""
    layer._set_companion("idle")  # the task ends right after
    assert layer._comp_state == "stopped", "the stop lingers instead of vanishing"
    layer._on_status('Clicking "Failed downloads"')
    assert layer._comp_state == "stopped"
    layer._comp_until = time.monotonic() - 1
    layer._tick()
    assert layer._comp_state == "idle"


def test_physical_to_layer_mapping_uses_monitor_origin(app, monkeypatch):
    layer = _layer(monkeypatch)
    layer._origin, layer._dpr = (1920.0, 6.0), 1.0  # a second monitor right of a 1920 px wide one
    pt = layer._pt(2020, 106)
    assert (pt.x(), pt.y()) == (100, 100)
    layer._origin, layer._dpr = (0.0, 0.0), 1.25
    pt = layer._pt(1250, 125)
    assert (pt.x(), pt.y()) == (1000, 100)


def test_a_hidden_approval_card_is_answered_no(app):
    """The task ended while Allow/Deny was open: the question must not stay open behind the hidden card."""
    from hallflame.overlay.window import Overlay

    ov, answers = Overlay(on_text=lambda t: None, on_stop=lambda: None, on_mute=lambda m: None, on_quit=lambda: None), []
    ov.set_decision_handler(answers.append)
    ov._set_state("working")
    ov._show_approval("send the mail")
    ov._set_state("idle")
    assert answers == [False] and not ov._approval
    ov.close()


def test_a_pause_dropped_by_an_approval_is_released():
    from hallflame.safety.takeover import TakeoverWatcher

    watching, log = [True], []
    w = TakeoverWatcher(lambda why: None, lambda: watching[0], lambda: False,
                        on_pause=lambda: log.append("pause"), on_resume=lambda: log.append("resume"))
    w.handle_move(0, 0, False, now=10.0)
    w.handle_move(40, 0, False, now=10.1)
    watching[0] = False  # the approval card opened: mouse moves aren't watched now
    w.check_resume(now=10.2)
    assert log == ["pause", "resume"]


def test_network_icon_only_animates_while_connecting():
    from hallflame.overlay import window

    _overlay()  # makes the QApplication
    icon = window.NetIcon()
    icon.set_state("connecting", "")
    assert icon._timer.isActive()
    for state in ("offline", "slow", "good"):
        icon.set_state(state, "")
        assert not icon._timer.isActive(), state


def test_menu_makes_the_pill_active_only_while_it_is_open(monkeypatch):
    o, _ = _overlay()
    log = []
    monkeypatch.setattr(o, "_set_activatable", lambda on: log.append(on))
    monkeypatch.setattr(o, "activateWindow", lambda: log.append("active"))
    monkeypatch.setattr(o, "_show_menu", lambda *_a: log.append("menu"))
    event = type("E", (), {"globalPos": lambda self: o.pos()})()
    o.contextMenuEvent(event)
    assert log == [True, "active", "menu", False]
    log.clear()
    monkeypatch.setattr(o, "_show_menu", lambda *_a: o.input.setVisible(True) or log.append("menu") or object())
    o.contextMenuEvent(event)  # "Type a command": the box needs the focus, so it stays
    assert log == [True, "active", "menu"]
