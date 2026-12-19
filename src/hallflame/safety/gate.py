"""Decide which actions need the user's approval before running."""

from __future__ import annotations

import re

# Words on a target element that mean the click is consequential.
RISKY_CLICK = re.compile(
    r"\b(send|post|delete|remove|erase|format|uninstall|buy|purchase|pay|checkout|"
    r"place order|submit|publish|transfer|empty recycle bin)\b",
    re.IGNORECASE,
)
RISKY_HOTKEYS = {"shift+delete", "ctrl+enter", "alt+s"}


def needs_approval(tool: str, args: dict, target_name: str = "", target_kind: str = "") -> str | None:
    """Return a human-readable reason if approval is required, else None."""
    if tool == "click" and RISKY_CLICK.search(target_name):
        return f'click "{target_name}"'
    if tool == "type_text" and "password" in target_name.lower():
        return "type into a password field"
    if tool == "hotkey" and args.get("keys", "").lower().replace(" ", "") in RISKY_HOTKEYS:
        return f"press {args['keys']}"
    return None
