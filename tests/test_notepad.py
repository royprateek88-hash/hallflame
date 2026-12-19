"""Windows 11 Notepad — the app where typing failed for the user. Opens Notepad on a temp file of
its own and only ever types into that tab. Run: uv run pytest -m desktop -k notepad"""

import subprocess
import time

import pytest

pytestmark = pytest.mark.desktop

CASES = [
    "Hello {world} (a+b)^2 = 50% ~ ok!",
    "नमस्ते दुनिया — मेरा नाम प्रतीक है।",
    "Line one\nLine two 🔥",
    "tabs\tand \"quotes\" 'single' `back` <angle> [square] | pipe \\ slash",
]


@pytest.fixture
def notepad(tmp_path, com):
    from hallflame.executor import win32

    path = tmp_path / f"hallflame-notepad-{int(time.time())}.txt"
    path.write_text("", encoding="utf-8")
    subprocess.Popen(["notepad.exe", str(path)])
    hwnd = None
    for _ in range(40):
        time.sleep(0.25)
        found = win32.find_window(path.name)
        if found:
            hwnd = found[0]
            break
    if hwnd is None:
        pytest.skip("Notepad didn't open")
    import uiautomation as auto

    saved_clipboard = win32.get_clipboard_text() if win32.clipboard_has_only_text() else None
    win32.focus(hwnd)
    time.sleep(0.4)
    yield hwnd, path
    if saved_clipboard is not None:
        win32.set_clipboard_text(saved_clipboard)
    # close only our tab: it was saved, so ctrl+w closes it without a prompt
    if path.name in win32._title(hwnd):
        win32.focus(hwnd)
        win32.press_combo("ctrl+s")
        time.sleep(0.4)
        win32.press_combo("ctrl+w")
        time.sleep(0.5)


def _doc(hwnd):
    import uiautomation as auto

    return auto.ControlFromHandle(hwnd).DocumentControl(searchDepth=15).GetTextPattern().DocumentRange


@pytest.mark.parametrize("text", CASES)
def test_notepad_types_exactly(notepad, text):
    from hallflame.executor import actions, win32

    hwnd, path = notepad
    assert path.name in win32._title(hwnd), "must only type into our own tab"
    out = actions.type_text(text)
    assert "verified" in out, out
    # ground truth: save our file and read it from disk (Notepad's accessibility API under-counts emoji)
    assert path.name in win32._title(hwnd)
    win32.press_combo("ctrl+s")
    time.sleep(0.8)
    got = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    assert got == text


def test_notepad_type_into_document_does_not_wipe(notepad):
    from hallflame.executor import actions, win32
    from hallflame.perception import uia

    hwnd, path = notepad
    assert path.name in win32._title(hwnd)
    actions.type_text("keep me. ")
    snap = uia.capture()
    doc = next(e for e in snap.elements.values() if e.kind == "DocumentControl")
    out = actions.type_into(snap, doc.id, "added")
    assert "verified" in out, out
    assert _doc(hwnd).GetText(-1) == "keep me. added"


def test_clipboard_text_is_restored(notepad):
    import uiautomation as auto

    from hallflame.executor import actions

    from hallflame.executor import win32

    win32.set_clipboard_text("user's clipboard 🔥")
    actions.type_text("something else")
    assert win32.get_clipboard_text() == "user's clipboard 🔥"
