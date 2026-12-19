"""Keep dictated text EXACT.

The voice model re-writes text when it passes it to a tool, and sometimes miscopies it (seen live:
"(a+b)^2" became "(H+b)^2"). We keep the user's own words (typed command or live transcript) and,
when the model's text is a near-copy of something the user said, we use the user's version instead.
"""

from __future__ import annotations

import difflib
import re

QUOTED = re.compile(r"[\"“”'‘’]([^\"“”]{1,2000}?)[\"“”]")
AFTER_TYPE = re.compile(r"\b(?:type|write|enter|dictate|put)\s+(.+?)(?:\s+(?:in|into|on|then|and then)\s+(?:the|my|a)\b|[.!?]?$)",
                        re.I | re.S)


def candidates(user_words: str) -> list[str]:
    """Pieces of what the user said that look like text to type."""
    out = [m.group(1).strip() for m in QUOTED.finditer(user_words)]
    m = AFTER_TYPE.search(user_words)
    if m:
        piece = m.group(1).strip().strip("\"“”'‘’")
        out.append(piece)
    return [c for c in out if c]


def exact_text(model_text: str, user_words: str, threshold: float = 0.72) -> str:
    """Return the user's exact text if `model_text` is a (mis)copy of it; otherwise model_text unchanged."""
    if not model_text or not user_words:
        return model_text
    best, best_ratio = None, 0.0
    for cand in candidates(user_words):
        if cand == model_text:
            return model_text
        ratio = difflib.SequenceMatcher(None, cand, model_text).ratio()
        if ratio > best_ratio:
            best, best_ratio = cand, ratio
    return best if best is not None and best_ratio >= threshold else model_text


def exact_in_task(task: str, user_words: str) -> str:
    """Fix quoted text inside a do_task description the same way."""
    def fix(m: re.Match) -> str:
        inner = m.group(1)
        return m.group(0).replace(inner, exact_text(inner, user_words))
    return QUOTED.sub(fix, task)
