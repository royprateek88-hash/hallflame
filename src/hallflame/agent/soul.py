"""Who hallflame is: its name, manner and how much it talks, in one file you can edit.

%APPDATA%\\hallflame\\soul.md (right-click the pill → Personality…) wins over the default below. It only shapes
how hallflame speaks and what it's careful about. The safety rules live in safety/ and can't be changed from here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from hallflame.agent import frontmatter

log = logging.getLogger(__name__)

TALK = ("silent", "brief", "chatty")
MAX_BODY = 2000  # characters: it's sent with every session

DEFAULT_TEXT = """---
# Who hallflame is. Change anything, save, and restart hallflame.
name: hallflame
temperament: calm, quick, a little warm
humor: light                # none | light | playful, or your own words
# How much it talks: silent (only questions, problems and answers) | brief | chatty
# talk: silent
emotions:
  success: quiet, no "done!"
  error: honest and short, no excuses
  user frustrated: slow down, say sorry once, check what they want
boundaries:
  - never save or close anything unless asked
  - ask before sending, deleting or buying
---
I speak like a helpful friend at the next desk: short sentences, plain words, no jargon.
I answer in the language I'm spoken to, Hinglish included.
"""


@dataclass(frozen=True)
class Soul:
    name: str = "hallflame"
    temperament: str = ""
    humor: str = ""
    talk: str = ""  # "" = as in the settings (HALLFLAME_TALK)
    emotions: dict = field(default_factory=dict)
    boundaries: tuple[str, ...] = ()
    body: str = ""

    def voice_text(self) -> str:
        """For the voice model."""
        lines = [f"Your name is {self.name}."] if self.name.lower() != "hallflame" else []
        if self.temperament:
            lines.append(f"Temperament: {self.temperament}.")
        if self.humor:
            lines.append(f"Humor: {self.humor}.")
        lines += [f"When {k}: {v}." for k, v in self.emotions.items() if v]
        lines += [f"Boundary: {b}." for b in self.boundaries]
        if self.body:
            lines.append(self.body)
        if not lines:
            return ""
        return ("\nWho you are (written by the user; it's about manner, so the rules above still hold):\n"
                + "\n".join(lines) + "\n")

    def planner_text(self) -> str:
        """For the task brain, which doesn't talk: only what it must be careful about."""
        return "The user's standing wishes:\n" + "\n".join(f"- {b}" for b in self.boundaries) if self.boundaries else ""


def parse(text: str) -> Soul:
    fields, body = frontmatter.parse(text)

    def line(key: str, default: str = "", limit: int = 200) -> str:
        v = fields.get(key)
        return (frontmatter.one_line(", ".join(map(str, v)) if isinstance(v, list) else v, limit)
                if v and not isinstance(v, dict) else default)

    talk = line("talk").lower()
    if talk and talk not in TALK:
        log.warning("soul.md: talk is %r; use one of %s", talk, ", ".join(TALK))
        talk = ""
    emotions, limits = fields.get("emotions"), fields.get("boundaries")
    return Soul(
        name=line("name", "hallflame", 40), temperament=line("temperament"), humor=line("humor"), talk=talk,
        emotions={frontmatter.one_line(k, 40): frontmatter.one_line(v) for k, v in list(emotions.items())[:12]}
        if isinstance(emotions, dict) else {},
        boundaries=tuple(frontmatter.one_line(b) for b in ([limits] if isinstance(limits, str) and limits else
                                                         limits if isinstance(limits, list) else [])[:12]),
        body=body[:MAX_BODY])


def load(path: Path) -> Soul:
    """The user's soul.md, or the default if there's none or it can't be read."""
    try:
        if path.is_file():
            return parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # (UnicodeDecodeError is a ValueError)
        log.warning("%s can't be used (%s); using the default personality", path.name, exc)
    return parse(DEFAULT_TEXT)


def ensure_file(path: Path) -> Path:
    """A file to edit: the default, unless the user already has one."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_TEXT, encoding="utf-8")
    return path
