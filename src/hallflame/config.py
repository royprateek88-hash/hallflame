"""Settings loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    v = os.getenv(name, default).strip().lower()
    return v if v in allowed else default


def _flag(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


def _default_workflows() -> Path:
    return Path.home() / ".hallflame" / "workflows"


@dataclass(frozen=True)
class Settings:
    api_key: str
    live_model: str = "gemini-3.1-flash-live-preview"
    voice: str = "Puck"  # Gemini Live default; others: Aoede, Kore, Charon, Fenrir…
    speed: str = "fast"   # "fast" | "careful"
    talk: str = "silent"  # "silent" (default: only questions + failures) | "brief" | "chatty"
    echo_guard: bool = True  # mute the mic while hallflame is speaking

    # Task brain
    planner_provider: str = "auto"  # auto (Gemini, Groq as backup) | groq | gemini | claude | openai | ollama
    groq_api_key: str = ""
    groq_model: str = "qwen/qwen3.8-27b"  # vision + tool calls on Groq's free tier
    nvidia_api_key: str = ""
    nvidia_model: str = "nvidia/nemotron-3-ultra-550b-a55b"  # text-only; 2/3 in bench (lightning: 1/3)
    nvidia_vision: bool = False  # True for nvidia/nemotron-3.5-super-vl-120b-a12b (screenshots)
    planner_model: str = "gemini-3.5-flash-lite"  # fastest accurate model in benchmarks (scripts/bench_planner.py)
    planner_fallbacks: tuple[str, ...] = ("gemini-3.1-flash-lite", "gemini-3.5-flash")
    claude_model: str = "claude-opus-5-5"
    anthropic_api_key: str = ""
    openai_model: str = "gpt-5.5"
    openai_api_key: str = ""
    openai_base_url: str = ""

    workflows_dir: Path = field(default_factory=_default_workflows)

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv()
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise SystemExit("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
        fallbacks = os.getenv("HALLFLAME_PLANNER_FALLBACKS", ",".join(cls.planner_fallbacks))
        return cls(
            api_key=key,
            live_model=os.getenv("HALLFLAME_LIVE_MODEL", cls.live_model),
            voice=os.getenv("HALLFLAME_VOICE", cls.voice),
            speed=_choice("HALLFLAME_SPEED", "fast", ("fast", "careful")),
            talk=_choice("HALLFLAME_TALK", "silent", ("silent", "brief", "chatty")),
            echo_guard=_flag("HALLFLAME_ECHO_GUARD", True),
            planner_provider=_choice("HALLFLAME_PLANNER", "auto",
                                     ("auto", "groq", "nvidia", "gemini", "claude", "openai", "ollama")),
            nvidia_api_key=os.getenv("NVIDIA_API_KEY", "").strip(),
            nvidia_model=os.getenv("HALLFLAME_NVIDIA_MODEL", cls.nvidia_model),
            nvidia_vision=_flag("HALLFLAME_NVIDIA_VISION", "-vl-" in os.getenv("HALLFLAME_NVIDIA_MODEL", "")),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("HALLFLAME_GROQ_MODEL", cls.groq_model),
            planner_model=os.getenv("HALLFLAME_PLANNER_MODEL", cls.planner_model),
            planner_fallbacks=tuple(m.strip() for m in fallbacks.split(",") if m.strip()),
            claude_model=os.getenv("HALLFLAME_CLAUDE_MODEL", cls.claude_model),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
            openai_model=os.getenv("HALLFLAME_OPENAI_MODEL", cls.openai_model),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_base_url=os.getenv("HALLFLAME_OPENAI_BASE_URL", ""),
            workflows_dir=Path(os.getenv("HALLFLAME_WORKFLOWS_DIR", str(_default_workflows()))),
        )
