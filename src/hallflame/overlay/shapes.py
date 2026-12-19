"""Plain shape records for the drawing layer (no Qt import, so the agent can build them anywhere)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Shape:
    kind: str           # "box" | "pointer" | "label"
    x: float            # physical screen pixels
    y: float
    w: float = 0
    h: float = 0
    text: str = ""
    expires: float = 0.0  # time.monotonic() deadline; 0 = until cleared
