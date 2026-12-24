"""Keep dictated text EXACT.

The voice model re-writes text when it passes it to a tool, and sometimes miscopies it (seen live:
"(a+b)^2" became "(H+b)^2"). We keep the user's own words (typed command or live transcript) and,
when the model's text is a near-copy of something the user said, we use the user's version instead.

The live transcript is speech recognition, so its casing, spacing and punctuation are not literal: when the
two differ only in those, the model's text wins (unless the transcript has symbols the model dropped).
"""

from __future__ import annotations

import difflib
import re

# Paired quotes only. A single quote opens only at a word start (so "I'm", "user's" never open a quote)
# and closes only at a word end.
QUOTED = re.compile(r"[\"“]([^\"“”]{1,2000})[\"”]"
                    r"|(?<!\w)['‘]([^\n]{1,2000}?)['’](?!\w)")
AFTER_TYPE = re.compile(r"\b(?:type|write|enter|dictate|put)\s+(.+?)(?:\s+(?:in|into|on|then|and then)\s+(?:the|my|a)\b|[.!?]?$)",
                        re.I | re.S)
_QUOTES = "\"“”'‘’"


def _group(m: re.Match) -> int:
    """Index of the quote alternative that matched."""
    return next(i for i in range(1, (m.re.groups or 0) + 1) if m.group(i) is not None)


def candidates(user_words: str) -> list[str]:
    """Pieces of what the user said that look like text to type."""
    out = [m.group(_group(m)).strip() for m in QUOTED.finditer(user_words)]
    if not out:  # no quotes: the words after "type ..." are the text
        m = AFTER_TYPE.search(user_words)
        if m:
            out.append(m.group(1).strip().strip(_QUOTES))
    return [c for c in out if c]


def _letters(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def _symbols(s: str) -> set[str]:
    return set(re.findall(r"[^\w\s]", s))


def _only_style_differs(cand: str, model_text: str) -> bool:
    """Same letters and digits; the transcript adds no symbol the model left out (casing/spacing/punctuation)."""
    return _letters(cand) == _letters(model_text) and _symbols(cand) <= _symbols(model_text)


def exact_text(model_text: str, user_words: str, threshold: float = 0.72) -> str:
    """Return the user's exact text if `model_text` is a (mis)copy of it; otherwise model_text unchanged."""
    if not model_text or not user_words:
        return model_text
    best, best_ratio = None, 0.0
    for cand in candidates(user_words):
        if cand == model_text or _only_style_differs(cand, model_text):
            return model_text
        ratio = difflib.SequenceMatcher(None, cand, model_text).ratio()
        if ratio > best_ratio:
            best, best_ratio = cand, ratio
    return best if best is not None and best_ratio >= threshold else model_text


def exact_in_task(task: str, user_words: str) -> str:
    """Fix quoted text inside a do_task description the same way."""
    def fix(m: re.Match) -> str:
        g = _group(m)
        start, end = m.start(g) - m.start(), m.end(g) - m.start()
        whole = m.group(0)
        return whole[:start] + exact_text(m.group(g), user_words) + whole[end:]
    return QUOTED.sub(fix, task)
