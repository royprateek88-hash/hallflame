"""The log files say what kind of action ran and how it ended, never what was said, typed or on the screen."""

import io
import logging

import pytest

from hallflame import logsafe
from hallflame.agent import core
from test_memory import assistant, call, desk  # noqa: F401 - desk is a fixture


@pytest.fixture
def log(monkeypatch):
    monkeypatch.delenv("HALLFLAME_LOG_DETAILS", raising=False)
    logsafe._hidden.clear()
    out, root = io.StringIO(), logging.getLogger("hallflame")
    h = logging.StreamHandler(out)
    h.setFormatter(logsafe.SafeFormatter("%(name)s: %(message)s"))
    root.addHandler(h)
    old, root.level = root.level, logging.DEBUG
    root.setLevel(logging.DEBUG)
    yield out
    root.removeHandler(h)
    root.setLevel(old)
    logsafe._hidden.clear()


def test_what_arguments_show():
    line = logsafe.args({"text": "hunter2", "said": "type hunter2", "url": "https://x.y/z", "name": "Bank", "direction": "down",
                         "keys": "ctrl+s", "pages": 2, "action": "a whole sentence here"})
    assert line == ("{text=<7 chars>, said=<12 chars>, url=<13 chars>, name=<4 chars>, direction=down, keys=ctrl+s, "
                    "pages=2, action=<21 chars>}")
    assert logsafe.args({"keys": "h"}) == "{keys=<1 chars>}", "a password can be spelled out key by key"
    assert logsafe.args({"keys": "enter"}) == "{keys=enter}"
    assert logsafe.result("error: 'Salary' isn't there") == "error <27 chars>" and logsafe.result("typed x").startswith("ok")


@pytest.mark.parametrize("password", [True, False])
def test_a_whole_task_leaves_no_words_in_the_log(tmp_path, desk, log, password):  # noqa: F811
    desk.password = password
    a = assistant(tmp_path, ("type_text", {"text": "hunter2"}), ("open_app", {"name": "Salaries"}),
                  ("done", {"summary": "typed hunter2 into Salaries"}))
    call(a, "do_task", heard="put hunter2 in Salaries", task="put hunter2 in Salaries")
    call(a, "type_here", heard="type hunter2", text="hunter2", said="type hunter2")
    call(a, "remember", text="Asha is my manager", kind="fact")
    text = log.getvalue()
    assert "type_text" in text and "task result: done" in text, "still useful"
    assert not any(w in text for w in ("hunter2", "Salaries", "Asha"))


def test_exceptions_keep_the_traceback_but_not_the_message(log, monkeypatch):
    words = " ".join(["secret", "plan"])  # (a traceback quotes source lines: keep the words out of them)

    def boom():
        raise ValueError(words)

    logger = logging.getLogger("hallflame.x")
    try:
        try:
            boom()
        except ValueError as exc:
            raise RuntimeError(words) from exc
    except RuntimeError:
        logger.exception("tool failed")
    assert "secret plan" not in log.getvalue() and "in boom" in log.getvalue() and "ValueError" in log.getvalue()
    monkeypatch.setenv("HALLFLAME_LOG_DETAILS", "on")
    logsafe.hide("hunter2")
    logger.warning("detail: %s", {"text": "hunter2"})
    assert "hunter2" not in log.getvalue(), "a known password is masked even with details on"


def test_voice_calls_and_windows_are_not_logged_in_words():
    """Every log line that could carry words goes through logsafe."""
    import re
    from pathlib import Path

    src = Path(core.__file__).parents[1]
    bad = []
    for path in src.rglob("*.py"):
        code = path.read_text(encoding="utf-8")
        for m in re.finditer(r"\blog(?:ging)?\.(?:debug|info|warning|error|exception)\((?:[^()]|\([^()]*\))*\)", code):
            if re.search(r", (args|result|task|text|report|title|what|heard|snap\.window_title)\b(?![\w(])", m.group(0)):
                bad.append((path.name, m.group(0)[:100]))
    assert not bad


def test_old_logs_are_cleaned_once(tmp_path):
    old = tmp_path / "hallflame.log"
    old.write_text("2026-12-28 15:44:36,271 hallflame.agent.core: type_text {'text': 'hunter2\nsecond line'} -> ok\n",
                   encoding="utf-8")
    logsafe.clean_old(tmp_path)
    text = old.read_text(encoding="utf-8")
    assert "hunter2" not in text and "second line" not in text and text.startswith("2026-12-28 15:44:36,271 hallflame.agent.core")
    old.write_text("new\n", encoding="utf-8")
    logsafe.clean_old(tmp_path)
    assert old.read_text(encoding="utf-8") == "new\n"


@pytest.mark.parametrize("instant", [True, False])
def test_a_typed_password_never_becomes_a_routine(tmp_path, desk, instant):  # noqa: F811
    desk.password = True
    a = assistant(tmp_path, ("type_text", {"text": "hunter2"}), ("done", {"summary": "ok"}))
    if instant:
        call(a, "type_here", heard="type hunter2", text="hunter2", said="type hunter2")
    else:
        call(a, "do_task", task="sign in")
    assert call(a, "save_workflow", name="login").startswith("not saved")
    assert not list(tmp_path.rglob("*login*"))
    desk.password = False
    call(a, "type_here", heard="type hello", text="hello", said="type hello")
    assert call(a, "save_workflow", name="greet").startswith("saved")

