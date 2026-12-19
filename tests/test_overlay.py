"""The floating bar: states, steps, approval, typed commands (rendered offscreen, never shown)."""

import sys

import pytest

pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(sys.argv)


def _overlay(**kw):
    from hallflame.overlay.window import Overlay

    calls = {"text": [], "stop": 0, "mute": []}
    o = Overlay(on_text=calls["text"].append,
                on_stop=lambda: calls.__setitem__("stop", calls["stop"] + 1),
                on_mute=calls["mute"].append, **kw)
    return o, calls


def test_states_and_stop_button(app):
    o, calls = _overlay()
    assert o.stop.isHidden(), "no stop button while idle"
    o.state_changed.emit("working")
    assert not o.stop.isHidden() and o.orb.state == "working"
    o.stop.click()
    assert calls["stop"] == 1
    o.state_changed.emit("listening")
    assert o.stop.isHidden() and o.orb.state == "listening"


def test_steps_show_progress_and_failures(app):
    o, _ = _overlay()
    o.state_changed.emit("working")
    o.steps_changed.emit(["Opening Notepad", 'Clicking "Save" — no element [9]', "Typing"])
    html = o.steps_box.text()
    assert "Opening Notepad" in html and "✕" in html and "•" in html
    assert not o.steps_box.isHidden()


def test_approval_flow(app):
    o, _ = _overlay()
    decisions = []
    o.set_decision_handler(decisions.append)
    o.approval_requested.emit('click "Send"')
    assert not o.allow.isHidden() and o.orb.state == "approval"
    assert o.title.full_text() == 'Allow: click "Send"?'
    o.allow.click()
    assert decisions == [True] and o.allow.isHidden()


def test_typed_command_and_long_text(app):
    o, calls = _overlay()
    o._toggle_input()
    o.input.setText("open chrome as Work")
    o.input.returnPressed.emit()
    assert calls["text"] == ["open chrome as Work"]
    assert o.input.isHidden()
    long = "x" * 500
    o.status_changed.emit(long)
    assert o.title.full_text() == long and len(o.title.text()) < 500, "long text is shortened with …"


def test_mute_button(app):
    o, calls = _overlay()
    o.mic.click()
    o.mic.click()
    assert calls["mute"] == [True, False]
