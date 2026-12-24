"""Decide which actions need the user's approval before running."""

from __future__ import annotations

import re

from hallflame.safety.intent import norm_keys

# Words on a target element that mean the click is consequential.
RISKY_CLICK = re.compile(
    r"\b(send|post|delete|remove|erase|format|uninstall|buy|purchase|pay|checkout|"
    r"place order|submit|publish|transfer|empty recycle bin)\b",
    re.IGNORECASE,
)
RISKY_HOTKEYS = {norm_keys(k): why for k, why in (("shift+delete", None), ("ctrl+enter", None), ("alt+s", None),
                                                   ("win+l", "lock the PC"))}
# Opening a command shell, or typing into one, can run arbitrary commands.
# (Spoken names count too: "Windows PowerShell", "Git Bash", "Registry Editor", "Developer Command Prompt".)
SHELLS = re.compile(r"\b(cmd|(command|anaconda|developer|native tools)\b.*\bprompt|power\s?shell|pwsh|wt|"
                    r"python|py|bash|wsl|ubuntu|debian|kali|regedit|registry editor|(windows\s?)?terminal)\b",
                    re.IGNORECASE)
SHELL_TITLES = re.compile(r"(command prompt|powershell|terminal|cmd\.exe|python|bash|wsl)", re.IGNORECASE)
# Direct system tools that end or interrupt the user's session (by tool name or by an action argument).
DISRUPTIVE = re.compile(r"(^|[\W_])(lock|shut_?down|power_?off|restart|reboot|sleep|hibernate|sign_?out|"
                        r"log_?off|log_?out|empty_?recycle(_?bin)?)($|[\W_])", re.IGNORECASE)
_FLAGS = ("approval", "needs_approval", "disruptive", "risky", "confirm")


def _system_reason(tool: str, args: dict) -> str | None:
    try:
        from hallflame.executor import system
    except ImportError:
        return None
    spec = system.BY_NAME.get(tool)
    if spec is None:
        return None
    if tool in getattr(system, "RISKY", ()):
        why = spec["description"].split(" (")[0].rstrip(".")
        return why[:1].lower() + why[1:]  # "lock the PC", "put the PC to sleep"
    flag = next((spec[k] for k in _FLAGS if spec.get(k)), None)
    if callable(flag):  # a per-call check, e.g. lambda args: "lock the PC" if args["action"] == "lock" else None
        flag = flag(args)
    if flag:
        return flag if isinstance(flag, str) else tool.replace("_", " ")
    for text in (tool, *[str(args[k]) for k in ("action", "mode", "command", "op") if args.get(k)]):
        if (m := DISRUPTIVE.search(text)):
            return f"{tool.replace('_', ' ')} ({m.group(2).replace('_', ' ')})"
    return None


def needs_approval(tool: str, args: dict, target_name: str = "", window_title: str = "") -> str | None:
    """Return a human-readable reason if approval is required, else None."""
    if tool in ("click", "click_at") and RISKY_CLICK.search(target_name):
        return f'click "{target_name}"'
    if tool in ("type_text", "type_into") and "password" in target_name.lower():
        return "type into a password field"
    if tool == "hotkey" and (keys := norm_keys(args.get("keys", ""))) in RISKY_HOTKEYS:
        return RISKY_HOTKEYS[keys] or f"press {args['keys']}"
    if tool == "open_app" and SHELLS.search(str(args.get("name", ""))):
        return f"open a command shell ({args['name']})"
    if tool in ("type_text", "type_into") and SHELL_TITLES.search(window_title or ""):
        return f'type a command into "{window_title[:40]}"'
    return _system_reason(tool, args)
