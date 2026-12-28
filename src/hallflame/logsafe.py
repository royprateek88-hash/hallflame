"""What may go into the log files: which action ran, how it ended and how long it took. Not what you said or typed,
what was on the screen, or which pages, files and windows were involved.

HALLFLAME_LOG_DETAILS=on also writes requests, names, addresses and results, to look into a problem. Text to be typed
stays out even then, and so does what you said along with it.
"""

from __future__ import annotations

import logging
import os
import re
from collections import deque
from pathlib import Path

# arguments that say how, not what
_SAFE = {"element_id", "mark", "double", "direction", "pages", "times", "seconds", "action", "mode", "answer", "kind",
         "new_window", "everything", "from_last_task", "level", "delta", "success", "depth", "x", "y"}
_SHORT = re.compile(r"[\w.%-]{1,20}")
_MODIFIER = re.compile(r"(ctrl|alt|win|shift)\+", re.IGNORECASE)
_OUTCOME = re.compile(r"(error|warning|denied|blocked|cancelled|stopped|paused|failed|done|not typed|not started|"
                      r"already done|question for the user|nothing|skipped)\b", re.IGNORECASE)
_hidden: deque[str] = deque(maxlen=200)  # exact texts that must never be written, whatever the message


def details() -> bool:
    return os.getenv("HALLFLAME_LOG_DETAILS", "").strip().lower() in ("1", "on", "true", "yes")


def hide(text: str) -> None:
    """Mask this exact text (a typed password) in everything logged from now on, tracebacks included."""
    if len(text or "") >= 3 and text not in _hidden:
        _hidden.append(text)


def text(value: object, limit: int = 160) -> str:
    """Something with your words or your screen in it: only its length."""
    return str(value)[:limit] if details() else f"<{len(str(value))} chars>"


def args(values: dict) -> str:
    if details():
        return str({k: f"<{len(str(v))} chars>" if k in ("text", "said") else v for k, v in values.items()})
    out = []
    for k, v in values.items():
        safe = (isinstance(v, (bool, int, float)) or v is None or k in _SAFE and _SHORT.fullmatch(str(v))
                or k == "keys" and (_MODIFIER.match(str(v)) or len(str(v)) > 1 and str(v).isalnum() and
                                    str(v).lower() in _NAMED_KEYS))
        out.append(f"{k}={v}" if safe else f"{k}={text(v)}")
    return "{" + ", ".join(out) + "}"


_NAMED_KEYS = {"enter", "esc", "escape", "tab", "space", "backspace", "delete", "del", "up", "down", "left", "right",
               "home", "end", "pageup", "pagedown", "insert", *(f"f{i}" for i in range(1, 13))}


def result(value: str) -> str:
    """How it ended, without the names and texts it mentions."""
    value = str(value)
    if details():
        return value
    m = _OUTCOME.match(value)
    return f"{m.group(1).lower() if m else 'ok'} <{len(value)} chars>"


def error(exc: BaseException) -> str:
    """An exception for a log line: its message can quote a request or a page."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return f"{type(exc).__name__}: {exc}" if details() else type(exc).__name__ + (f" {code}" if isinstance(code, int) else "")


class SafeFormatter(logging.Formatter):
    """The last guard, for every record: exception messages are dropped (the traceback stays), hidden texts masked."""

    def formatException(self, ei) -> str:
        full = super().formatException(ei)
        if details():
            return full
        import traceback

        parts, exc, seen = [], ei[1], set()
        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            parts.append("".join(traceback.format_tb(exc.__traceback__)) + error(exc))
            exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
        return "Traceback (most recent call last):\n" + "\ncaused by:\n".join(parts)

    def format(self, record) -> str:
        line = super().format(record)
        for secret in sorted(_hidden, key=len, reverse=True):
            for form in {secret, repr(secret)[1:-1]}:
                line = line.replace(form, "***")
        return line


_ENTRY = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} ([\w.]+): ")
_CLEANED = "private-v1"


def clean_old(log_dir: Path) -> bool:
    """Once: logs written before this existed hold what was said and typed. Keep their times, drop the contents."""
    marker = log_dir / _CLEANED
    if marker.exists() or not log_dir.is_dir():
        return True
    all_done = True
    for path in log_dir.glob("hallflame.log*"):
        try:
            _clean(path)
        except OSError:  # an older hallflame still has it open: the others are cleaned, this one at the next start
            all_done = False
    if all_done:
        marker.write_text("older log entries were cleaned of what was said and typed\n", encoding="utf-8")
    return all_done


def _clean(path: Path) -> None:
    if path.name.endswith("-tmp"):
        path.unlink()
        return
    tmp = path.with_name(path.name + "-tmp")
    try:
        with path.open(encoding="utf-8", errors="replace") as src, tmp.open("w", encoding="utf-8") as out:
            for line in src:
                if (m := _ENTRY.match(line)):  # (other lines are the rest of a multi-line text: dropped)
                    out.write(f"{m.group(0)}(older entry, contents removed)\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
