"""Settings loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    api_key: str
    live_model: str = "gemini-3.1-flash-live-preview"
    voice: str = "Puck"
    speed: str = "fast"  # "fast" | "careful"
    talk: str = "brief"  # "brief" | "chatty" | "silent"

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv()
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise SystemExit("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
        speed = os.getenv("HALLFLAME_SPEED", "fast").lower()
        if speed not in ("fast", "careful"):
            speed = "fast"
        return cls(
            api_key=key,
            live_model=os.getenv("HALLFLAME_LIVE_MODEL", cls.live_model),
            voice=os.getenv("HALLFLAME_VOICE", cls.voice),
            speed=speed,
            talk=os.getenv("HALLFLAME_TALK", "brief").lower(),
        )
