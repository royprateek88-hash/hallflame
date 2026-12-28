"""Let the voice model SEE: stream the active window to Gemini Live, Skydive-style.

Skydive's speed comes from one realtime model that hears you and watches the screen continuously, then
acts directly — no separate planning round trips. We do the same with Gemini Live:

- a video frame of the active window, sent about once a second and right after each action, but only
  when something visibly changed (to save quota);
- a compact list of what's clickable, with numbers ("[7] Button "Save""), sent as silent context when
  it changes — so the model can `click_mark(7)` precisely instead of guessing pixel positions
  (tested: guessing coordinates from a frame missed by ~340 px; names/numbers hit exactly).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import time

from hallflame import logsafe

log = logging.getLogger(__name__)

INTERVAL = 1.0      # seconds between checks
REREAD = 4.0        # re-read the element list at least this often, even if the picture looks the same
SETTLE = 0.25       # let the UI react to an action before looking
MAX_FRAME_W = 960   # px — plenty for the model, light on quota
MAX_ELEMENTS = 70   # elements listed per update

_VALUE = re.compile(r' value=".*?"(?= \(|$)', re.M)
_STATES = re.compile(r' \([^()]*\)$', re.M)


def _fingerprint(jpeg: bytes) -> str:
    """Tiny grayscale thumbnail hash: ignores compression noise, catches real changes."""
    from PIL import Image

    img = Image.open(io.BytesIO(jpeg)).convert("L").resize((32, 18))
    return hashlib.sha1(bytes(p // 16 for p in img.tobytes())).hexdigest()


def _peek_front() -> bytes | None:
    """A quick picture of the front window (~0.1 s, no UI Automation): it's the video frame the model sees,
    already at feed size, and it tells whether anything changed at all."""
    from hallflame.executor import win32
    from hallflame.perception import screen

    hwnd = win32.target_window()
    shot = screen.capture(hwnd, max_width=MAX_FRAME_W, quality=65) if hwnd else None
    return shot.jpeg if shot else None


def element_digest(snapshot) -> str:
    """'Screen update' text: the window and its named, clickable things with their numbers."""
    lines = [f"Window: {snapshot.window_title}", f"Keyboard focus: {snapshot.focused or 'unknown'}"]
    named = [e for e in snapshot.elements.values() if (e.name or "").strip()]
    for e in named[:MAX_ELEMENTS]:
        lines.append(e.describe())
    if len(named) > MAX_ELEMENTS:
        lines.append(f"… {len(named) - MAX_ELEMENTS} more (scroll, or use do_task)")
    return "\n".join(lines)


def change_key(digest: str) -> str:
    """What counts as a change: values and states are left out, so a ticking clock or a moving slider
    doesn't re-send the whole list (they're still in the text that is sent)."""
    return _STATES.sub("", _VALUE.sub("", digest))


class ScreenFeed:
    def __init__(self, agent, enabled: bool = True, peek=None):
        self.agent = agent
        self.enabled = enabled
        self._poke = asyncio.Event()
        self._last_frame = ""   # fingerprint of the last frame sent
        self._last_digest = ""
        self._read_at = 0.0     # when the element list was last read
        self._unsent = None     # (snapshot, digest) waiting until the model isn't mid-turn
        self._session = None
        self._peek = peek or (lambda: asyncio.to_thread(_peek_front))
        self.shown = None  # the snapshot whose numbered list the model was last shown
        # Set by the voice session. busy: hallflame is handling a request, so stay off the single UI
        # Automation worker (commands queued behind the feed's reads). can_talk: a text message won't cut
        # into the model's turn — client content interrupts generation, which cancels pending tool calls.
        self.busy = lambda: False
        self.can_talk = lambda: True
        self.muted = lambda: False  # mic off: nothing is sent on its own, the picture included
        self._was_sharing = True

    @property
    def sharing(self) -> bool:
        return self.enabled and not self.muted()

    def poke(self) -> None:
        """Something just happened (an action): send a fresh look soon."""
        self._poke.set()

    def forget(self) -> None:
        """The model never received the last list (its call was cancelled): send it again, and refuse
        click_mark numbers until it has."""
        self._last_digest, self.shown, self._unsent = "", None, None
        self._poke.set()

    def _hands_off(self) -> bool:
        acting = getattr(self.agent, "acting", None)
        return (not self.sharing or self.agent.task_running or self.busy()
                or (acting is not None and acting.is_set()))

    async def run(self, session) -> None:
        self._session = session
        self._last_frame = self._last_digest = ""  # new session: send everything once
        self._unsent, self._read_at = None, 0.0
        while True:
            try:
                await asyncio.wait_for(self._poke.wait(), timeout=INTERVAL)
            except asyncio.TimeoutError:
                pass
            poked = self._poke.is_set()
            self._poke.clear()
            if self.sharing != self._was_sharing:
                self._was_sharing = self.sharing
                log.info("screen feed %s", "on" if self.sharing else "paused")
                if self.sharing:
                    self._read_at = 0.0  # look again right away
                else:  # what the model saw goes stale from here: no numbers, nothing left to send
                    self._unsent = None
                    self._last_frame = self._last_digest = ""
                    self.shown = None
            if self._hands_off():
                continue  # the task brain is driving and looking for itself, or a command is running
            if self._unsent is not None and self.can_talk():
                await self._send_digest(session, *self._unsent)
            if poked:
                await asyncio.sleep(SETTLE)  # let the UI react to the action first
            # Reading the element tree takes 0.3-8 s on the one UI Automation worker every command needs;
            # the quick picture first tells whether anything changed at all.
            changed = await self._send_frame(session)
            if not (poked or changed or time.monotonic() - self._read_at >= REREAD):
                continue
            if self._hands_off():
                continue  # a request arrived meanwhile: it goes first
            try:  # with a screenshot: a task starting right after can reuse this reading whole
                await self.agent.observe(with_screenshot=True)
            except Exception as exc:  # noqa: BLE001 - never let the feed kill the voice session
                log.debug("screen feed: observe failed: %s", logsafe.error(exc))
                continue
            self._read_at = time.monotonic()
            snap = self.agent.last_snapshot
            if snap is None:
                continue
            digest = element_digest(snap)
            if change_key(digest) == change_key(self._last_digest):
                self._unsent = None
            elif self.can_talk():
                await self._send_digest(session, snap, digest)
            else:
                self._unsent = (snap, digest)  # sent once the model's turn is over

    async def _send_frame(self, session) -> bool:
        """Send a frame of the front window if it changed; True if it did (or can't be told)."""
        from google.genai import types

        try:
            jpeg = await self._peek()
        except Exception as exc:  # noqa: BLE001
            log.debug("screen feed: frame capture failed: %s", logsafe.error(exc))
            return True
        if not jpeg:
            self._last_frame = ""  # (a private app: send the next window's picture even if it looks the same)
            return True
        if not self.sharing:  # switched off while the picture was taken
            return False
        fp = _fingerprint(jpeg)
        if fp == self._last_frame:
            return False
        self._last_frame = fp
        if session is not None:  # video goes in as realtime input: it never interrupts the model
            await session.send_realtime_input(video=types.Blob(data=jpeg, mime_type="image/jpeg"))
        return True

    async def _send_digest(self, session, snap, digest: str) -> None:
        from google.genai import types

        from hallflame.perception import private

        self._unsent = None
        if not self.sharing or private.is_private(getattr(snap, "hwnd", None)) and snap.elements:
            return  # (switched off, or put on the private list, while it waited)
        self._last_digest = digest
        self.shown = snap  # click_mark numbers refer to THIS list, not to later readings
        log.info("screen feed: sent the element list for %s (%d lines)", logsafe.text(snap.window_title),
                 digest.count("\n") + 1)
        await session.send_client_content(
            turns=types.Content(role="user", parts=[types.Part(
                text="(Screen update from hallflame — not the user; don't reply to this.)\n" + digest)]),
            turn_complete=False)

    async def look_now(self) -> str:
        """Right after an instant command: read the screen and return the new element list as text for the
        tool response (empty if nothing changed). Sending it as its own message instead would interrupt the
        model mid-turn, and the server cancels pending tool calls when that happens."""
        if not self.sharing:
            return ""
        await asyncio.sleep(SETTLE)
        try:
            await self.agent.observe(with_screenshot=True)
        except Exception as exc:  # noqa: BLE001
            log.debug("screen feed: look after action failed: %s", logsafe.error(exc))
            return ""
        self._read_at = time.monotonic()
        try:
            await self._send_frame(self._session)
        except Exception as exc:  # noqa: BLE001 - the session may be gone; the text still goes back
            log.debug("screen feed: frame not sent: %s", logsafe.error(exc))
        snap = self.agent.last_snapshot
        if snap is None or not self.sharing:
            return ""
        digest = element_digest(snap)
        self._unsent = None
        if change_key(digest) == change_key(self._last_digest):
            return ""
        self._last_digest = digest
        self.shown = snap
        log.info("screen feed: element list for %s returned with the tool response", logsafe.text(snap.window_title))
        return "\n\nScreen now (numbers for click_mark):\n" + digest
