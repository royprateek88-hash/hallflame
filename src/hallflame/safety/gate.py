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
# Opening a command shell, or typing into one, can run arbitrary commands.
SHELLS = re.compile(r"^(cmd|cmd\.exe|powershell|powershell\.exe|pwsh|wt|wt\.exe|python|py|bash|wsl|"
                    r"regedit|terminal|windowsterminal)$", re.IGNORECASE)
SHELL_TITLES = re.compile(r"(command prompt|powershell|terminal|cmd\.exe|python|bash|wsl)", re.IGNORECASE)


def needs_approval(tool: str, args: dict, target_name: str = "", window_title: str = "") -> str | None:
    """Return a human-readable reason if approval is required, else None."""
    if tool in ("click", "click_at") and RISKY_CLICK.search(target_name):
        return f'click "{target_name}"'
    if tool in ("type_text", "type_into") and "password" in target_name.lower():
        return "type into a password field"
    if tool == "hotkey" and args.get("keys", "").lower().replace(" ", "") in RISKY_HOTKEYS:
        return f"press {args['keys']}"
    if tool == "open_app" and SHELLS.match(str(args.get("name", "")).strip()):
        return f"open a command shell ({args['name']})"
    if tool in ("type_text", "type_into") and SHELL_TITLES.search(window_title or ""):
        return f'type a command into "{window_title[:40]}"'
    return None
