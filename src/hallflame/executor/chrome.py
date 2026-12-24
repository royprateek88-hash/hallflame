"""Chrome profiles: read them from Local State and launch Chrome directly into one."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

USER_DATA = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
CANDIDATES = [
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
]


def chrome_exe() -> Path | None:
    return next((p for p in CANDIDATES if p.exists()), None)


def profiles(user_data: Path = USER_DATA) -> list[dict]:
    """[{dir, name, email}] from Chrome's Local State."""
    try:
        state = json.loads((user_data / "Local State").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cache = state.get("profile", {}).get("info_cache", {})
    return [{"dir": d, "name": info.get("name", d), "email": info.get("user_name", "")}
            for d, info in cache.items()]


def last_used(user_data: Path = USER_DATA) -> str:
    """The profile Chrome opens by itself: Local State profile.last_used, else "Default"."""
    try:
        state = json.loads((user_data / "Local State").read_text(encoding="utf-8"))
        return state.get("profile", {}).get("last_used") or "Default"
    except (OSError, ValueError, AttributeError):
        return "Default"


def match_profile(query: str, available: list[dict]) -> dict | None:
    q = query.lower().strip()
    for key in ("name", "email", "dir"):
        for p in available:
            if p[key] and p[key].lower() == q:
                return p
    for p in available:
        if q and (q in p["name"].lower() or q in p["email"].lower()):
            return p
    return None


def open_profile(query: str, url: str = "", user_data: Path | None = None) -> str:
    """Open Chrome in a profile; an empty `query` means the last used one."""
    exe = chrome_exe()
    if exe is None:
        return "error: Chrome is not installed in the usual locations"
    user_data = user_data or USER_DATA
    available = profiles(user_data)
    if not query.strip():
        d = last_used(user_data)
        p = next((x for x in available if x["dir"] == d), {"dir": d, "name": d, "email": ""})
    else:
        p = match_profile(query, available)
    if p is None:
        names = ", ".join(f'"{x["name"]}"' for x in available) or "none found"
        return f"error: no Chrome profile matches '{query}'. Profiles: {names}"
    args = [str(exe), f"--profile-directory={p['dir']}"] + ([url] if url else [])
    subprocess.Popen(args)
    return f'opened Chrome as "{p["name"]}"' + (f" at {url}" if url else "")


def describe_profiles() -> str:
    available = profiles()
    if not available:
        return "no Chrome profiles found"
    return "\n".join(f'- "{p["name"]}"' + (f' ({p["email"]})' if p["email"] else "") for p in available)
