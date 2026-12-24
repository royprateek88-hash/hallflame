"""Real Windows desktop tests on a throwaway form. Run: uv run pytest -m desktop"""

import time

import pytest

pytestmark = pytest.mark.desktop

TRICKY = "Hello {world} (a+b)^2 = 50% ~ ok! \"quotes\" नमस्ते"


def _snap():
    from hallflame.perception import uia

    return uia.capture()


def _find(snap, kind, name):
    return next(e for e in snap.elements.values() if e.kind == kind and e.name == name)


def test_perception_reads_form(form, com):
    snap = _snap()
    assert snap.window_title == form.title
    names = {(e.kind, e.name) for e in snap.elements.values()}
    assert ("EditControl", "Name") in names
    assert ("ButtonControl", "Save") in names
    assert "Keyboard focus:" in snap.to_text()


def test_type_into_exact_text_and_verify(form, com):
    from hallflame.executor import actions

    snap = _snap()
    name = _find(snap, "EditControl", "Name")
    assert "verified" in actions.type_into(snap, name.id, TRICKY)
    assert "verified" in actions.type_into(snap, name.id, "Replaced ✓")  # clears first
    assert form.close()["name"] == "Replaced ✓"


def test_type_text_refuses_without_text_field(form, com):
    from hallflame.executor import actions

    snap = _snap()
    save = _find(snap, "ButtonControl", "Save")
    save.control.SetFocus()
    time.sleep(0.2)
    out = actions.type_text("oops")
    assert out.startswith("error: nothing typeable is focused"), out
    assert form.close()["name"] == ""


def test_scroll_reports_position_and_end(form, com):
    from hallflame.executor import actions

    snap = _snap()
    lst = next(e for e in snap.elements.values() if e.kind == "ListItemControl")
    out = actions.scroll(snap, "down", 3, element_id=lst.id)
    assert out.startswith("scrolled down"), out
    out = actions.scroll(snap, "down", 10, element_id=lst.id)
    out = actions.scroll(snap, "down", 2, element_id=lst.id)
    assert out.startswith("no movement: already at the bottom"), out
    out = actions.scroll(snap, "up", 2, element_id=lst.id)
    assert "scrolled up" in out


def test_click_and_hotkey(form, com):
    from hallflame.executor import actions

    snap = _snap()
    assert actions.click(snap, _find(snap, "ButtonControl", "Save").id).startswith("clicked")
    name = _find(snap, "EditControl", "Name")
    actions.type_into(snap, name.id, "abc")
    assert actions.hotkey("ctrl+a") == "pressed ctrl+a"
    assert actions.type_text("xyz").startswith("typed 3")
    assert actions.hotkey("ctrl+banana").startswith("error")
    state = form.close()
    assert state["status"] == "saved" and state["name"] == "xyz"


def test_close_and_focus_window(form, com):
    from hallflame.executor import actions

    assert actions.focus_window(form.title).startswith("focused")
    assert actions.focus_window("no-such-window-xyz").startswith("error")
    assert actions.close_window(form.title) == f'closed "{form.title}"'
    form.proc.wait(10)


def test_wait_for_change_sees_user_action(form, com):
    import threading

    from hallflame.executor import actions

    snap = _snap()
    save = _find(snap, "ButtonControl", "Save")
    threading.Timer(1.0, lambda: save.control.GetInvokePattern().Invoke()).start()
    out = actions.wait_for_change(8)
    assert out.startswith("the screen changed"), out
    assert actions.wait_for_change(1.5).startswith("no change")


def test_agent_gate_and_flash(form, com):
    """Agent.call: approval prompt for risky actions + on-screen highlight before clicking."""
    import asyncio

    from hallflame.agent.core import Agent

    asked, drawn = [], []

    async def ask(reason):
        asked.append(reason)
        return False

    async def go():
        agent = Agent(ask, lambda _s: None, draw=drawn.append)
        agent.task_text = "click Save"  # the request (save is only allowed when asked for)
        await agent.observe(with_screenshot=True)
        snap = agent.last_snapshot
        save = _find(snap, "ButtonControl", "Save")
        cancel = _find(snap, "ButtonControl", "Cancel")
        out = await agent.call("click", {"element_id": save.id})
        assert out.startswith("clicked"), out
        assert drawn and drawn[0][0].kind == "ripple", "a ripple shows where hallflame clicked"
        from hallflame.safety.gate import needs_approval
        assert needs_approval("open_app", {"name": "powershell"}), "guard missing: refusing to run this test"
        r = await agent.call("open_app", {"name": "powershell"})
        assert r.startswith("denied") and asked == ["open a command shell (powershell)"]
        return cancel
    asyncio.run(go())
    assert form.close()["status"] == "saved"


def test_drawing_layer_paints_on_screen(form, com):
    """The guide-mode overlay really draws (checks screen pixels for hallflame orange)."""
    import ctypes
    import sys

    from PIL import ImageGrab
    from PySide6.QtWidgets import QApplication

    from hallflame.overlay.drawings import DrawLayer
    from hallflame.overlay.shapes import Shape

    app = QApplication.instance() or QApplication(sys.argv)
    snap = _snap()
    save = _find(snap, "ButtonControl", "Save")
    left, top, right, bottom = save.rect
    layer = DrawLayer()
    layer.show()
    app.processEvents()
    ctypes.windll.user32.SetWindowDisplayAffinity(int(layer.winId()), 0)  # normally hidden from captures
    layer.shapes_changed.emit([Shape("box", left, top, right - left, bottom - top, "Click Save")])
    for _ in range(10):
        app.processEvents()
        time.sleep(0.05)
    img = ImageGrab.grab(bbox=(left - 12, top - 12, right + 12, bottom + 12), all_screens=True).convert("RGB")
    orange = sum(1 for px in img.getdata() if px[0] > 220 and 90 < px[1] < 160 and px[2] < 80)
    layer.shapes_changed.emit([])
    app.processEvents()
    layer.close()
    assert orange > 30, f"expected an orange highlight around Save, found {orange} orange pixels"
