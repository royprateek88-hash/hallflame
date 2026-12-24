"""The floating flame: compact, no commentary, text only when needed (rendered offscreen, never shown)."""

import sys

import pytest

pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(sys.argv)


def _overlay():
    from hallflame.overlay.window import Overlay

    calls = {"text": [], "stop": 0, "mute": [], "hush": 0}
    o = Overlay(on_text=calls["text"].append,
                on_stop=lambda: calls.__setitem__("stop", calls["stop"] + 1),
                on_mute=calls["mute"].append,
                on_hush=lambda: calls.__setitem__("hush", calls["hush"] + 1))
    return o, calls


def test_compact_when_idle_and_no_commentary(app):
    from hallflame.overlay.presence import WORD_REST

    o, _ = _overlay()
    assert o.word.text() == "Listening"
    o.presence._since -= WORD_REST + 1  # past the initial "Listening" greeting: folds away
    o._show_state()
    idle_width = o.width()
    assert o.word.isHidden() and idle_width < 90, f"resting bar should be flame + bars, got {idle_width}px"
    o.status_changed.emit('Clicking "Save"')       # routine progress: not shown
    o.caption_changed.emit('You: "open notepad"')  # captions: not shown
    o.steps_changed.emit(["Opened Notepad"])       # steps: not shown
    assert o.text.isHidden() and o.width() == idle_width
    o.status_changed.emit("Error: couldn't find the Save button")  # problems: shown
    assert not o.text.isHidden()


def test_stop_button_only_while_working(app):
    o, calls = _overlay()
    assert o.stop.isHidden()
    o.state_changed.emit("working")
    assert not o.stop.isHidden() and o.orb.state == "working"
    o.stop.click()
    assert calls["stop"] == 1
    o.state_changed.emit("idle")
    assert o.stop.isHidden()


def test_controls_appear_on_hover(app):
    o, _ = _overlay()
    assert o.kbd.isHidden() and o.mic.isHidden()
    o.enterEvent(None)
    assert not o.kbd.isHidden() and not o.mic.isHidden()


def test_approval_flow(app):
    o, _ = _overlay()
    decisions = []
    o.set_decision_handler(decisions.append)
    o.approval_requested.emit('click "Send"')
    assert not o.allow.isHidden() and o.orb.state == "approval"
    assert o.text.full_text() == 'Allow: click "Send"?'
    o.allow.click()
    assert decisions == [True] and o.allow.isHidden() and o.text.isHidden()


def test_typed_command(app):
    o, calls = _overlay()
    o._toggle_input()
    o.input.setText("open chrome as Work")
    o.input.returnPressed.emit()
    assert calls["text"] == ["open chrome as Work"] and o.input.isHidden()


def test_mute_stays_visible_when_muted(app):
    o, calls = _overlay()
    o.mic.click()
    assert calls["mute"] == [True] and not o.mic.isHidden(), "you can always see that the mic is off"
    o.mic.click()
    assert calls["mute"] == [True, False]


def test_change_key_menu_and_rejected_key_signal(app):
    from hallflame.overlay.window import Overlay

    asked = []
    o = Overlay(on_text=print, on_stop=print, on_mute=print, on_change_key=asked.append)
    o.change_key_requested.emit(True)
    assert asked == [True]


def test_bad_key_detection():
    from hallflame.voice.live import is_bad_key

    assert is_bad_key(Exception("1007 None. API key not valid. Please pass a valid API key."))
    assert not is_bad_key(Exception("1008 policy violation"))
