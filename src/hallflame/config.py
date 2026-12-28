"""Settings loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from hallflame.agent import soul as souls
from hallflame.perception import private


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    v = os.getenv(name, default).strip().lower()
    return v if v in allowed else default


def _flag(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


def _names(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """A comma-separated list; set but empty means none."""
    v = os.getenv(name)
    return default if v is None else tuple(x.strip() for x in v.split(",") if x.strip())


def _default_workflows() -> Path:
    return Path.home() / ".hallflame" / "workflows"


def app_dir() -> Path:
    """Per-user folder for settings and logs: %APPDATA%\\hallflame."""
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "hallflame"


def user_env_file() -> Path:
    return app_dir() / ".env"


def soul_file() -> Path:
    return app_dir() / "soul.md"


def skills_dir() -> Path:
    return app_dir() / "skills"


def memory_dir() -> Path:
    return app_dir() / "memory"


def reminders_file() -> Path:
    return app_dir() / "reminders.json"


def load_env_files() -> None:
    """Settings come from (first wins): real environment variables, a .env in the current folder
    (development), a .env next to hallflame.exe, then %APPDATA%\\hallflame\\.env (written on first run)."""
    for path in env_candidates():
        if path.is_file():
            load_dotenv(path, override=False)
    fix_ssl_env()


def fix_ssl_env() -> list[str]:
    """Drop SSL certificate variables that point at files/folders that don't exist. Other software (old
    Python/Anaconda/Postgres installs, corporate tools) sometimes leaves SSL_CERT_FILE set to a deleted path,
    which makes the Gemini client crash at start; without them it uses the bundled certifi certificates."""
    import logging

    dropped = []
    for name, ok in (("SSL_CERT_FILE", os.path.isfile), ("SSL_CERT_DIR", os.path.isdir),
                     ("REQUESTS_CA_BUNDLE", os.path.isfile), ("CURL_CA_BUNDLE", os.path.isfile)):
        value = os.environ.get(name)
        if value is not None and not (value.strip() and ok(value.strip())):
            os.environ.pop(name)
            dropped.append(name)
            logging.getLogger(__name__).warning("ignoring %s: %r doesn't exist", name, value)
    return dropped


def env_candidates() -> list[Path]:
    import sys

    candidates = [Path.cwd() / ".env"]
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / ".env")
    candidates.append(user_env_file())
    return candidates


def setting_file(name: str) -> Path:
    """The .env file that currently provides `name` (so a change lands where it's actually read)."""
    import re

    for path in env_candidates():
        try:
            if path.is_file() and re.search(rf"^{re.escape(name)}=", path.read_text(encoding="utf-8"), re.M):
                return path
        except OSError:
            continue
    return user_env_file()


def save_user_setting(name: str, value: str) -> Path:
    """Write NAME=value into the .env that provides it (default %APPDATA%\\hallflame\\.env), and apply it
    to this process."""
    import re

    path = setting_file(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f"{name}={value}"
    if re.search(rf"^{re.escape(name)}=", text, re.M):
        text = re.sub(rf"^{re.escape(name)}=.*$", lambda _m: line, text, flags=re.M)
    else:
        text = (text.rstrip("\n") + "\n" if text else "") + line + "\n"
    path.write_text(text, encoding="utf-8")
    os.environ[name] = value
    return path


class MissingKey(SystemExit):
    """No Gemini API key configured (the app shows a first-run setup window instead of exiting)."""


@dataclass(frozen=True)
class Settings:
    api_key: str
    live_model: str = "gemini-3.1-flash-live-preview"
    voice: str = "Puck"  # Gemini Live default; others: Aoede, Kore, Charon, Fenrir…
    speed: str = "fast"   # "fast" | "careful"
    talk: str = "silent"  # "silent" (default: only questions + failures) | "brief" | "chatty"
    echo_guard: bool = True  # mute the mic while hallflame is speaking
    screen_feed: bool = True  # stream the active window to the voice model (Skydive-style)
    shard_cursor: bool = True  # the mouse pointer becomes hallflame's shard while it drives
    private_apps: tuple[str, ...] = private.DEFAULT  # apps hallflame never looks at
    nudges: bool = False  # suggest things you usually do around now (right-click menu)
    start_muted: bool = False  # start with the microphone off (Ctrl+Alt+Space / the mic button turns it on)

    # Task brain
    planner_provider: str = "auto"  # auto (Gemini, Groq as backup) | groq | gemini | claude | openai | ollama
    groq_api_key: str = ""
    groq_model: str = "qwen/qwen3.8-27b"  # vision + tool calls on Groq's free tier
    nvidia_api_key: str = ""
    nvidia_model: str = "nvidia/nemotron-3-ultra-550b-a55b"  # text-only; 2/3 in bench (lightning: 1/3)
    nvidia_vision: bool = False  # True for nvidia/nemotron-3.5-super-vl-120b-a12b (screenshots)
    openrouter_api_key: str = ""
    openrouter_model: str = "google/gemma-4-31b-it:free"  # free; images + tools (often busy)
    planner_model: str = "gemini-3.5-flash-lite"  # fastest accurate model in benchmarks (scripts/bench_planner.py)
    planner_fallbacks: tuple[str, ...] = ("gemini-3.1-flash-lite", "gemini-3.5-flash")
    planner_thinking: str = "low"  # Gemini thinking level: minimal | low | medium | high ("" = model default)
    claude_model: str = "claude-opus-5-5"
    anthropic_api_key: str = ""
    openai_model: str = "gpt-5.5"
    openai_api_key: str = ""
    openai_base_url: str = ""

    soul: souls.Soul = field(default_factory=souls.Soul)  # who hallflame is (soul.md)
    workflows_dir: Path = field(default_factory=_default_workflows)

    @classmethod
    def load(cls) -> "Settings":
        load_env_files()
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise MissingKey("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
        fallbacks = os.getenv("HALLFLAME_PLANNER_FALLBACKS", ",".join(cls.planner_fallbacks))
        soul = souls.load(soul_file())
        return cls(
            api_key=key,
            soul=soul,
            live_model=os.getenv("HALLFLAME_LIVE_MODEL", cls.live_model),
            voice=os.getenv("HALLFLAME_VOICE", cls.voice),
            speed=_choice("HALLFLAME_SPEED", "fast", ("fast", "careful")),
            talk=soul.talk or _choice("HALLFLAME_TALK", "silent", ("silent", "brief", "chatty")),
            echo_guard=_flag("HALLFLAME_ECHO_GUARD", True),
            nudges=_flag("HALLFLAME_NUDGES", False),
            screen_feed=_flag("HALLFLAME_SCREEN_FEED", True),
            shard_cursor=_flag("HALLFLAME_SHARD_CURSOR", True),
            private_apps=_names("HALLFLAME_PRIVATE_APPS", private.DEFAULT),
            start_muted=_flag("HALLFLAME_START_MUTED", False),
            planner_provider=_choice("HALLFLAME_PLANNER", "auto",
                                     ("auto", "groq", "nvidia", "openrouter", "gemini", "claude", "openai",
                                      "ollama")),
            nvidia_api_key=os.getenv("NVIDIA_API_KEY", "").strip(),
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_model=os.getenv("HALLFLAME_OPENROUTER_MODEL", cls.openrouter_model),
            nvidia_model=os.getenv("HALLFLAME_NVIDIA_MODEL", cls.nvidia_model),
            nvidia_vision=_flag("HALLFLAME_NVIDIA_VISION", "-vl-" in os.getenv("HALLFLAME_NVIDIA_MODEL", "")),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("HALLFLAME_GROQ_MODEL", cls.groq_model),
            planner_model=os.getenv("HALLFLAME_PLANNER_MODEL", cls.planner_model),
            planner_fallbacks=tuple(m.strip() for m in fallbacks.split(",") if m.strip()),
            planner_thinking=os.getenv("HALLFLAME_PLANNER_THINKING", cls.planner_thinking).strip().lower(),
            claude_model=os.getenv("HALLFLAME_CLAUDE_MODEL", cls.claude_model),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
            openai_model=os.getenv("HALLFLAME_OPENAI_MODEL", cls.openai_model),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_base_url=os.getenv("HALLFLAME_OPENAI_BASE_URL", ""),
            workflows_dir=Path(os.getenv("HALLFLAME_WORKFLOWS_DIR", str(_default_workflows()))),
        )
