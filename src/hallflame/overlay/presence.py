"""What hallflame is doing right now, as ONE state the pill can show (pure logic, no Qt).

Many things are true at once (mic off, a task running, the network down); the pill shows the one that matters
most. The rule for reading it: every state has a word, except resting — moving green bars and no word means
"I'm listening, go ahead".
"""

from __future__ import annotations

import time

FLASH_SECONDS = {"done": 1.1, "stopped": 1.8, "error": 2.2}
HEAR_HOLD = 0.5       # s the "Hearing you" state outlasts your voice (gaps between words)
HEAR_LEVEL = 0.06     # mic level that counts as a voice
HEAR_CHUNKS = 2       # ...for this many 100 ms readings in a row (a click or a cough isn't one)
WORD_REST = 4.0       # s until the word "Listening" folds away

WORDS = {"listening": "Listening", "hearing": "Hearing you", "thinking": "Thinking", "working": "Working",
         "speaking": "Speaking", "approval": "Your OK?", "paused": "Paused", "muted": "Mic off", "nomic": "No mic",
         "connecting": "Connecting", "offline": "Offline", "done": "Done", "stopped": "Stopped", "error": "Error"}
TIPS = {"listening": "Mic is on: just talk", "hearing": "I can hear you", "thinking": "Got it, working out what to do",
        "working": "hallflame is doing it (Esc twice stops)", "speaking": "hallflame is talking (Esc stops it)",
        "approval": "Waiting for your Allow or Deny", "paused": "You have the mouse; I go on when you let go",
        "nomic": "No microphone found: plug one in, or click the keyboard button and type",
        "muted": "Mic is off: I can't hear you (Ctrl+Alt+Space)", "connecting": "Connecting to Gemini: not listening yet",
        "offline": "No connection: I can't hear you", "done": "Done", "stopped": "Stopped", "error": "That didn't work"}


class Presence:
    def __init__(self):
        self.muted = False
        self.no_mic = False        # Windows has no microphone to listen with
        self.net = "good"          # good | slow | connecting | offline
        self.voice = "listening"   # listening | thinking | speaking (from the voice session)
        self.task = False          # a multi-step task runs
        self.acting = False        # an instant command runs
        self.approval = False
        self.paused = False        # you have the mouse
        self._flash: tuple[str, float] | None = None  # done / stopped / error, until
        self._loud = 0
        self._heard_until = 0.0
        self._shown, self._since = "", 0.0

    @property
    def busy(self) -> bool:
        return self.task or self.acting

    def level(self, level: float, now: float | None = None) -> None:
        """One mic reading (every 100 ms)."""
        self._loud = self._loud + 1 if level >= HEAR_LEVEL else 0
        if self._loud >= HEAR_CHUNKS:
            self._heard_until = (time.monotonic() if now is None else now) + HEAR_HOLD

    def flash(self, kind: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if kind == "done" and self._flash and self._flash[0] != "done" and now < self._flash[1]:
            return  # it just failed or was stopped: no "Done" on top
        self._flash = (kind, now + FLASH_SECONDS[kind])

    def state(self, now: float | None = None) -> str:
        now = time.monotonic() if now is None else now
        state = self._pick(now)
        if state != self._shown:
            self._shown, self._since = state, now
        return state

    def _pick(self, now: float) -> str:
        if self.approval:
            return "approval"
        if self.busy:
            return "paused" if self.paused else "working"
        if self._flash and now < self._flash[1]:
            return self._flash[0]
        if self.net in ("connecting", "offline"):
            return self.net
        if self.voice in ("speaking", "thinking"):
            return self.voice
        if self.no_mic:
            return "nomic"
        if self.muted:
            return "muted"
        return "hearing" if now < self._heard_until else "listening"

    def word(self, now: float | None = None, hover: bool = False) -> str:
        """The word next to the flame ("" while it simply rests, listening)."""
        now = time.monotonic() if now is None else now
        state = self.state(now)
        if state == "listening" and not hover and now - self._since > WORD_REST:
            return ""
        return WORDS[state]
