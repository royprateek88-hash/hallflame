"""Skills: how YOU want a task done, taught in words ("when I say invoice, open the Invoices sheet in ...").

One small markdown file each in %APPDATA%\\hallflame\\skills, so they can be read, edited or deleted by hand. The
task brain gets the matching skill's steps and follows them on the screen as it is now, instead of replaying
recorded clicks (that's what routines do, workflows.py). A skill never skips an approval.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path

from hallflame.agent import frontmatter
from hallflame.agent.exact import QUOTED

log = logging.getLogger(__name__)

HINTS = "## What was done last time"
MAX_STEPS_TEXT = 3000
LISTED = 40  # skills named in the voice prompt
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)", re.I)  # not allowed as file names on Windows
_FILLER = set("a an the my me please do make run start now ok hey for it karo kar kr do dena dona de na bhai yaar ka ki ke ko "
              "wala wali kaam banao bana please task thing skill".split())
_GENERIC = {"skill", "the", "my", "a", "an", "task", "routine", "wala", "wali", "ka", "ki", "ke"}


@dataclass
class Skill:
    name: str
    when: tuple[str, ...] = ()  # what the user says for it
    steps: str = ""
    hints: str = ""
    trusted: bool = True  # its "save" and "close" were said by the user (False: they came from somewhere else)
    grants: bool = True   # this time: may its steps save and close? (not stored; see SkillStore.pick)

    def to_text(self) -> str:
        when = "".join(f"  - {frontmatter.quote(w)}\n" for w in self.when)
        return (f"---\nname: {frontmatter.quote(self.name)}\n" + (f"when:\n{when}" if when else "")
                + ("" if self.trusted else "may_save_or_close: no\n") + f"---\n{self.steps.strip()}\n"
                + (f"\n{HINTS}\n{self.hints.strip()}\n" if self.hints.strip() else ""))

    @classmethod
    def from_text(cls, text: str, fallback: str) -> "Skill":
        fields, body = frontmatter.parse(text)
        when = fields.get("when") or ()
        steps, _, hints = body.partition(HINTS)
        return cls(str(fields.get("name") or fallback), tuple([when] if isinstance(when, str) else map(str, when)),
                   steps.strip(), hints.strip(), str(fields.get("may_save_or_close", "")).lower() not in ("no", "false"))

    def for_planner(self) -> str:
        text = (f"HOW THE USER WANTS THIS DONE (skill \"{self.name}\", taught by them). Follow it, adapted to what's on "
                "screen now. Where the TASK says something else, the TASK wins:\n" + self.steps[:MAX_STEPS_TEXT])
        return text + (f"\nIt went like this last time (only a hint; the screen may differ):\n{self.hints[:1500]}"
                       if self.hints else "")


def _slug(name: str) -> str:
    # letters of any script, and the marks that belong to them (Hindi vowel signs aren't \w)
    s = re.sub(r"[^\w\u0900-\u097f]+|_", "-", name.lower()).strip("-")[:60] or "skill"
    return f"{s}-skill" if _RESERVED.fullmatch(s) else s


def _key(name: str) -> str:
    """"the Invoice skill" and "invoice" are the same skill."""
    words = _slug(name).split("-")
    return "-".join(w for w in words if w not in _GENERIC) or "-".join(words)


def _has_phrase(phrase: str, text: str) -> bool:
    phrase = phrase.strip().lower()
    return bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text.lower()) is not None


class SkillStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def _files(self) -> list[tuple[Path, Skill]]:
        out = []
        for path in sorted(self.folder.glob("*.md")) if self.folder.is_dir() else []:
            try:
                out.append((path, Skill.from_text(path.read_text(encoding="utf-8"), path.stem)))
            except (OSError, ValueError) as exc:
                log.warning("a skill file can't be read: %s", type(exc).__name__)
        return out

    def all(self) -> list[Skill]:
        return [s for _p, s in self._files()]

    def _find(self, name: str) -> tuple[Path, Skill] | None:
        if not name.strip():
            return None
        files, key = self._files(), _key(name)
        return (next(((p, s) for p, s in files if _key(s.name) == key), None)
                or next(((p, s) for p, s in files if any(_key(w) == key for w in s.when)), None))

    def get(self, name: str) -> Skill | None:
        found = self._find(name)
        return found[1] if found else None

    def save(self, name: str, when: list[str], steps: str, hints: str = "", trusted: bool = True) -> tuple[Skill, bool]:
        """(skill, True if it changed one that was there). A correction never makes a second file."""
        name = frontmatter.one_line(name, 60)
        when = list(dict.fromkeys(w for w in (frontmatter.one_line(x, 80).lower() for x in when) if w))
        old = self._find(name) or next((f for w in when if (f := self._find(w))), None)
        path = self.folder / f"{_slug(name)}.md"
        if old:
            path, was = old
            name = was.name
            when = list(dict.fromkeys([*was.when, *when]))
            hints = hints or was.hints
        skill = Skill(name, tuple(when[:12]), steps.strip()[:MAX_STEPS_TEXT], hints, trusted)
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(skill.to_text(), encoding="utf-8")
        tmp.replace(path)
        return skill, old is not None

    def forget(self, name: str) -> Skill | None:
        found = self._find(name)
        if found:
            found[0].unlink()
        return found[1] if found else None

    def match(self, request: str) -> Skill | None:
        """The skill whose trigger (or name) is in the request; the longest one if there are several."""
        best: tuple[int, Skill] | None = None
        for s in self.all():
            for phrase in (*s.when, s.name):
                if _has_phrase(phrase, request) and (best is None or len(phrase) > best[0]):
                    best = (len(phrase), s)
        return best[1] if best else None

    def pick(self, named: str, request: str) -> Skill | None:
        """The skill for a task, and whether its steps may save and close: only if the voice model named it, or the
        request is hardly more than its trigger. A trigger that merely occurs in a longer request is a hint."""
        if named and (s := self.get(named)):
            return replace(s, grants=s.trusted)
        request = QUOTED.sub(" ", request)  # what's to be typed is not a request
        s = self.match(request)
        if s is None:
            return None
        words = [w for w in re.findall(r"[\w\u0900-\u097f]+", request.lower()) if w not in _FILLER]
        trigger = max((set(p.lower().split()) for p in (*s.when, s.name) if _has_phrase(p, request)), key=len)
        return replace(s, grants=s.trusted and sum(w in trigger for w in words) > 0.5 * len(words))

    def voice_text(self) -> str:
        skills = self.all()
        if not skills:
            return ""
        lines = [f"- {s.name}" + (f" (says: {', '.join(s.when[:4])})" if s.when else "") for s in skills[:LISTED]]
        return ("\nSkills the user taught you. When a request means one of these, call do_task with skill=<its name>, "
                "even if one instant command seems enough:\n" + "\n".join(lines) + "\n")


def hints_from(workflow) -> str:
    """A recorded task in words. Typed text (also key by key) is left out: it belongs to that one time, and may be
    private. Names come from the screen, so they are kept short and on one line."""
    if workflow.private:
        return ""
    out = []
    for step in workflow.steps[:25]:
        args = {k: v for k, v in step.args.items() if k not in ("text", "why", "said") and v not in ("", None, False)}
        if step.tool == "hotkey" and len(str(args.get("keys", ""))) == 1:
            continue
        args = {k: frontmatter.one_line(v, 80) if isinstance(v, str) else v for k, v in args.items()}
        label = frontmatter.one_line(step.element.get("name") or "", 40).replace('"', "'") if step.element else ""
        target = f' "{label}"' if label else ""
        out.append(f"- {step.tool}{target}" + (" " + ", ".join(f"{k}={v}" for k, v in args.items()) if args else ""))
    return "\n".join(out)
