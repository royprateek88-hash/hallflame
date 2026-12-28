import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"

# Test output includes non-English text (e.g. Hindi); don't crash on a cp1252 console.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def pytest_configure(config):
    # Unit tests must never put anything on the real screen; only the desktop tests need it.
    if "not desktop" in (config.option.markexpr or ""):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestForm:
    """A throwaway WinForms window (never the user's apps)."""

    def __init__(self, tmp_path: Path):
        self.title = f"hallflame-test-{uuid.uuid4().hex[:6]}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.out = tmp_path / "form_state.json"
        self.proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(FIXTURES / "test_form.ps1"), "-Out", str(self.out), "-Title", self.title],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        from hallflame.executor import win32

        for _ in range(60):
            found = win32.find_window(self.title)
            if found:
                self.hwnd = found[0]
                break
            time.sleep(0.25)
        else:
            self.proc.kill()
            raise RuntimeError("test form did not appear")
        win32.focus(self.hwnd)
        time.sleep(0.3)

    def close(self) -> dict:
        from hallflame.executor import win32

        if self.proc.poll() is None:
            win32.close(self.hwnd)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.out.exists():
            return json.loads(self.out.read_text(encoding="utf-8-sig"))
        return {}


@pytest.fixture
def form(tmp_path):
    if sys.platform != "win32":
        pytest.skip("Windows only")
    f = TestForm(tmp_path)
    yield f
    f.close()


@pytest.fixture
def com():
    import uiautomation as auto

    from hallflame.perception.screen import make_dpi_aware

    make_dpi_aware()
    with auto.UIAutomationInitializerInThread():
        yield


@pytest.fixture(autouse=True)
def _no_real_focus(request, monkeypatch):
    """Unit tests don't ask Windows what the user is typing into right now."""
    if request.node.get_closest_marker("desktop") is None:
        from hallflame.agent import core

        monkeypatch.setattr(core, "_is_password", lambda _control: False)
