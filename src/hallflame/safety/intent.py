"""Hard rules from what the user actually asked for — enforced in code, not left to the model.

- Saving (Ctrl+S, a "Save" / "Save as" button) is allowed only if the request mentions saving,
  and never if it says "don't save" / "without saving".
- Closing a window (close_window, Alt+F4, Ctrl+W) is allowed only if the request mentions closing,
  quitting or exiting — "minimize" never closes anything.
"""

from __future__ import annotations

import re

NO_SAVE = re.compile(r"\b(don'?t|do not|dont|without|no need to|never|not)\s+(be\s+)?sav(e|ing)\b", re.I)
WANTS_SAVE = re.compile(r"\bsav(e|ing)\b", re.I)
WANTS_CLOSE = re.compile(r"\b(close|closing|quit|exit|kill|shut)\b", re.I)
NO_CLOSE = re.compile(r"\b(don'?t|do not|dont|without|never|not)\s+(clos(e|ing)|quit|exit)\b", re.I)

SAVE_KEYS = {"ctrl+s", "ctrl+shift+s", "f12"}
CLOSE_KEYS = {"alt+f4", "ctrl+w", "ctrl+f4", "ctrl+shift+w"}
SAVE_TARGET = re.compile(r"^\s*save(\s+as|\s+all)?\b", re.I)  # "Save", "Save as" — but not "Don't save"


def _keys(args: dict) -> str:
    return str(args.get("keys", "")).lower().replace(" ", "")


def blocked(task: str, tool: str, args: dict, target_name: str = "") -> str | None:
    """Return why this action isn't allowed for this request, or None."""
    is_save = ((tool == "hotkey" and _keys(args) in SAVE_KEYS)
               or (tool in ("click", "click_at") and bool(SAVE_TARGET.match(target_name or ""))))
    if is_save:
        if NO_SAVE.search(task):
            return "blocked: the user said NOT to save. Don't save; if a save dialog is open, choose \"Don't save\"."
        if not WANTS_SAVE.search(task):
            return ("blocked: the user didn't ask to save, so don't save anything. "
                    "Leave the text unsaved and finish the task.")
    is_close = tool == "close_window" or (tool == "hotkey" and _keys(args) in CLOSE_KEYS)
    if is_close and (NO_CLOSE.search(task) or not WANTS_CLOSE.search(task)):
        return ("blocked: the user didn't ask to close anything. To minimize use window_state('minimize'); "
                "otherwise leave the window open.")
    return None
