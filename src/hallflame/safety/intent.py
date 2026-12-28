"""Hard rules from what the user actually asked for — enforced in code, not left to the model.

- Saving (Ctrl+S, a "Save" / "Save as" button) is allowed only if the request mentions saving,
  and never if it says "don't save" / "without saving" / "save mat karo".
- Closing a window (close_window, Alt+F4, Ctrl+W) is allowed only if the request mentions closing,
  quitting or exiting ("band karo" in Hinglish) — "minimize" never closes anything, and a tab is closed
  with Ctrl+W, not by closing the whole window.

`task` may hold several utterances, one per line, oldest first. The LATEST one that talks about the subject
decides ("don't save" ... "ok, now save it" → save). Within a line, a "don't" phrase beats a "wants" phrase.
"""

from __future__ import annotations

import re
import unicodedata

from hallflame.executor import win32

_W = r"[\w\u0900-\u097F]"  # a letter in either script (\w and \b don't know Devanagari vowel signs)
_START, _END = rf"(?<!{_W})", rf"(?!{_W})"
_NEG = r"(don'?t|do not|dont|without|no need to|never|not)"
_KAR = rf"(k(a)?r|कर){_W}*"
# "save nahi karna" forbids it; "save nahi hua", "band nahi ho raha", "close karo nahi to…" don't.
_COMPLAINT = (rf"\s+(ho|hu[aie]|huyi|huwa|hui|hue|hot[aie]|kiya|ki|rah{_W}*|toh?|k(a)?r\s+(pa|rah){_W}*"
              rf"|हो|हुआ|हुई|हुए|होता|होती|किया|की|रह{_W}*|तो|कर\s+(पा|रह){_W}*){_END}")
_MAT = rf"(mat|मत){_END}"
_NAHI = rf"(nahin?|nhi|नहीं|नही){_END}(?!{_COMPLAINT})"


def _forbids(verb: str) -> str:
    """Hinglish / Hindi "don't <verb>", the scripts mixed freely ("save मत करना", "बंद na karna")."""
    return (rf"{_START}{verb}\s+({_MAT}|{_NAHI})"
            rf"|{_START}{verb}\s+{_KAR}\s+{_MAT}|{_START}{verb}\s+(k(a)?rna|करना)\s+{_NAHI}"
            rf"|{_START}{verb}\s+(na|ना|न)\s+{_KAR}"   # but "save karo na" means "please save"
            rf"|{_START}(mat|मत)\s+{verb}"
            rf"|{_START}(bina|बिना)\s+((?!ki|k(a)?r|कि|कर){_W}+\s+){{0,2}}{verb}")


NO_SAVE = re.compile(
    rf"\b{_NEG}\s+(be\s+)?sav(e|ed|es|ing)\b"  # don't save, without saving, not be saved
    rf"|{_forbids('(save|सेव)')}", re.I)
# not "savings", "battery saver", "my saved passwords"
WANTS_SAVE = re.compile(r"\b(save|saves|saving)\b|\b(gets?|be|been|is|it|it'?s|stays?)\s+saved\b"
                        r"|सेव(?!ा|िंग्स)", re.I)

# Hinglish "band karo / band kar do / bandh kr" (a bare "band" is an English word: rubber band, music band).
_BAND = r"bandh?\s*k(a)?r\w*"
_BAND_HI = r"(बंद|बन्द|क्लोज|क्विट)"
WANTS_CLOSE = re.compile(
    r"\b(close|closed|closing|quit|kill)\b"
    r"|\bexit\b(?!\s+(the\s+|from\s+)?full\s*-?\s*screen)"   # "exit full screen" is not closing
    r"|\bshut\b(?!\s+up\b)"                                 # "shut up" is not closing
    rf"|\b{_BAND}|{_BAND_HI}",
    re.I)
NO_CLOSE = re.compile(
    rf"\b{_NEG}\s+(clos(e|ing)|quit|exit|shut)\b"
    rf"|{_forbids(rf'(bandh?|close|quit|{_BAND_HI})')}",
    re.I)
# "leave Word open", "khula rehne do", "keep it unsaved": today's words against a taught "save it and close Word".
# Not "the file that is open" (khuli hai), nor "keep the title short, then open ...".
LEAVE_OPEN = re.compile(rf"\b(leave|keep)\b((?!\b(then|and|but|aur|phir)\b)[^.,;\n]){{0,40}}\b(open|running)\b"
                        rf"|\b(no|without)\s+clos(e|ing)\b"
                        rf"|{_START}(khul[aie]|खुल[ाीे])\s+((hi|hee|ही)\s+)?(r[ea]h?n[ea]|rakh|chh?o[dr]|रहने|रख|छोड)", re.I)
LEAVE_UNSAVED = re.compile(r"\bunsaved\b|\bskip\s+(the\s+)?sav(e|ing)\b|\b(no|without)\s+sav(e|ing)\b", re.I)
# the command, not a description ("the minimized one", "minimize wala")
WANTS_MINIMIZE = re.compile(rf"(\bminimi[sz]e|मिनिमाइज){_END}(?!\s+(wal|वाल))|\bhide\b", re.I)
# "close this tab", "yeh tab band karo" — but not "close Notepad and open a new tab"
_TAB = rf"(tabs?|टैब(्स)?){_END}"
CLOSE_TAB = re.compile(rf"\b(close|shut|quit|exit|kill)\s+((?!(and|then|aur|phir)\b)({_W}|['-])+\s+){{0,4}}{_TAB}"
                       rf"|{_START}{_TAB}\s+(ko\s+|को\s+)?(close|{_BAND}|{_BAND_HI})", re.I)
MENTIONS_WINDOW = re.compile(r"\b(window|windows|browser|app|application|program|everything|all)\b"
                             r"|विंडो|ब्राउजर|ऐप|एप्लिकेशन", re.I)
CLOSE_BUTTON = re.compile(r"^\s*(close|close window|close button|x|×|✕|✖)\s*$", re.I)

_ALIASES = {**win32.ALIASES, "control": "ctrl", "ctl": "ctrl", "return": "enter", "escape": "esc", "del": "delete",
            "option": "alt", "windows": "win", "meta": "win", "super": "win", "cmd": "win"}
_MOD_ORDER = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}


def norm_keys(keys: str) -> str:
    """Canonical form of a key combo: 'Shift + Control+S' -> 'ctrl+shift+s'."""
    parts = [p for p in str(keys).lower().replace(" ", "").replace("_", "").split("+") if p]
    parts = [_ALIASES.get(p, p) for p in parts]
    mods = sorted({p for p in parts if p in _MOD_ORDER}, key=_MOD_ORDER.get)
    return "+".join(mods + [p for p in parts if p not in _MOD_ORDER])


SAVE_KEYS = {norm_keys(k) for k in ("ctrl+s", "ctrl+shift+s", "f12")}
CLOSE_KEYS = {norm_keys(k) for k in ("alt+f4", "ctrl+w", "ctrl+f4", "ctrl+shift+w")}
SAVE_TARGET = re.compile(r"^\s*save(\s+as|\s+all)?\b", re.I)  # "Save", "Save as" — but not "Don't save"


def _keys(args: dict) -> str:
    return norm_keys(args.get("keys", ""))


def clean(text: str) -> str:
    """One spelling for the patterns: no nukta (क्लोज़ → क्लोज), straight apostrophes."""
    text = unicodedata.normalize("NFD", text or "").replace("\u093c", "").replace("\u2019", "'")
    return unicodedata.normalize("NFC", text)


def _combo(keys: str) -> str:
    """How people say or write a shortcut: "ctrl+s", "control S", "alt F 4"."""
    spoken = {"ctrl": "(ctrl|control|कंट्रोल)", "f4": r"f\s*4", "f12": r"f\s*12"}
    return r"\b" + r"[\s+\-]+".join(spoken.get(k, k) for k in keys.split("+")) + r"\b"


_COMBOS = {k: re.compile(_combo(k), re.I) for k in SAVE_KEYS | CLOSE_KEYS}
_NO_COMBOS = {k: re.compile(rf"\b{_NEG}\s+(\w+\s+){{0,3}}{_combo(k)}|{_combo(k)}\s+({_W}+\s+)?{_MAT}", re.I)
              for k in _COMBOS}


def _asked_for_keys(task: str, keys: str, *about: re.Pattern) -> bool | None:
    """The user named this very shortcut ("press Alt F4"): True = press it, False = "don't press it".
    None if they didn't, or said something about saving/closing since."""
    if keys not in _COMBOS:
        return None
    for line in reversed(task.splitlines()):
        if re.match(r"\w+ \{", line):  # our own "press_keys {...}" note, not the user's words
            continue
        if _NO_COMBOS[keys].search(line):
            return False
        if _COMBOS[keys].search(line):
            return not any(p.search(line) for p in about[:1])
        if any(p.search(line) for p in about):
            return None
    return None


def decides(line: str) -> bool:
    """Does this line itself settle whether something may be saved or closed?"""
    line = clean(line)
    return any(p.search(line) for p in (NO_SAVE, WANTS_SAVE, WANTS_CLOSE, NO_CLOSE, WANTS_MINIMIZE,
                                        *_COMBOS.values()))


def _deciding(task: str, *about: re.Pattern) -> str:
    """The latest line that mentions the subject ('' if none does)."""
    return next((line for line in reversed(task.splitlines()) if any(p.search(line) for p in about)), "")


def blocked(task: str, tool: str, args: dict, target_name: str = "") -> str | None:
    """Return why this action isn't allowed for this request, or None."""
    task = clean(task)
    keys = _keys(args) if tool == "hotkey" else ""
    if keys in SAVE_KEYS | CLOSE_KEYS:
        named = _asked_for_keys(task, keys, *((NO_SAVE, WANTS_SAVE) if keys in SAVE_KEYS else (NO_CLOSE, WANTS_CLOSE)))
        if named is not None:
            return None if named else f"blocked: the user said NOT to press {keys}. Leave it."
    is_save = ((tool == "hotkey" and _keys(args) in SAVE_KEYS)
               or (tool in ("click", "click_at") and bool(SAVE_TARGET.match(target_name or ""))))
    if is_save:
        line = _deciding(task, NO_SAVE, WANTS_SAVE)
        if NO_SAVE.search(line):
            return "blocked: the user said NOT to save. Don't save; if a save dialog is open, choose \"Don't save\"."
        if not line:
            return ("blocked: the user didn't ask to save, so don't save anything. "
                    "Leave the text unsaved and finish the task.")
    line = _deciding(task, WANTS_CLOSE, NO_CLOSE)
    wants_close = bool(WANTS_CLOSE.search(line)) and not NO_CLOSE.search(line)
    is_close = tool == "close_window" or (tool == "hotkey" and _keys(args) in CLOSE_KEYS)
    if is_close and not wants_close:
        return ("blocked: the user didn't ask to close anything. To minimize use window_state('minimize'); "
                "otherwise leave the window open.")
    if tool == "close_window" and CLOSE_TAB.search(line) and not MENTIONS_WINDOW.search(line) \
            and not WANTS_CLOSE.search(CLOSE_TAB.sub(" ", line)):  # (nothing else to close)
        return "blocked: the user asked to close a TAB, not the window. Press ctrl+w to close the current tab."
    # The title-bar Close (X) button when the user asked to minimize. (Other "Close" buttons — dialogs,
    # banners — stay allowed: tasks often need them.)
    if (tool in ("click", "click_at") and CLOSE_BUTTON.match(target_name or "")
            and WANTS_MINIMIZE.search(task) and not wants_close):
        return "blocked: the user asked to minimize, not close. Use window_state('minimize')."
    return None
