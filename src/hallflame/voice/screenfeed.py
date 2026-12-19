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

log = logging.getLogger(__name__)

INTERVAL = 1.0      # seconds between checks
MAX_FRAME_W = 960   # px — plenty for the model, light on quota
MAX_ELEMENTS = 70   # elements listed per update


def _fingerprint(jpeg: bytes) -> str:
    """Tiny grayscale thumbnail hash: ignores compression noise, catches real changes."""
    from PIL import Image

    img = Image.open(io.BytesIO(jpeg)).convert("L").resize((32, 18))
    return hashlib.sha1(bytes(p // 16 for p in img.getdata())).hexdigest()


def _shrink(jpeg: bytes) -> bytes:
    from PIL import Image

    img = Image.open(io.BytesIO(jpeg))
    if img.width <= MAX_FRAME_W:
        return jpeg
    img = img.resize((MAX_FRAME_W, round(img.height * MAX_FRAME_W / img.width)))
    out = io.BytesIO()
    img.convert("RGB").save(out, format="JPEG", quality=65)
    return out.getvalue()


def element_digest(snapshot) -> str:
    """'Screen update' text: the window and its named, clickable things with their numbers."""
    lines = [f"Window: {snapshot.window_title}", f"Keyboard focus: {snapshot.focused or 'unknown'}"]
    named = [e for e in snapshot.elements.values() if (e.name or "").strip()]
    for e in named[:MAX_ELEMENTS]:
        lines.append(e.describe())
    if len(named) > MAX_ELEMENTS:
        lines.append(f"… {len(named) - MAX_ELEMENTS} more (scroll, or use do_task)")
    return "\n".join(lines)


class ScreenFeed:
    def __init__(self, agent, enabled: bool = True):
        self.agent = agent
        self.enabled = enabled
        self._poke = asyncio.Event()
        self._last_frame = ""
        self._last_digest = ""
        self.shown = None  # the snapshot whose numbered list the model was last shown

    def poke(self) -> None:
        """Something just happened (an action): send a fresh look soon."""
        self._poke.set()

    async def run(self, session) -> None:
        from google.genai import types

        self._last_frame = self._last_digest = ""  # new session: send everything once
        while True:
            try:
                await asyncio.wait_for(self._poke.wait(), timeout=INTERVAL)
            except asyncio.TimeoutError:
                pass
            poked = self._poke.is_set()
            self._poke.clear()
            if not self.enabled or self.agent.task_running:
                continue  # the task brain is driving and looking for itself
            if poked:
                await asyncio.sleep(0.25)  # let the UI react to the action first
            try:
                obs = await self.agent.observe(with_screenshot=True)
            except Exception as exc:  # noqa: BLE001 - never let the feed kill the voice session
                log.debug("screen feed: observe failed: %s", exc)
                continue
            snap = self.agent.last_snapshot
            if obs.jpeg:
                fp = _fingerprint(obs.jpeg)
                if fp != self._last_frame:
                    self._last_frame = fp
                    await session.send_realtime_input(
                        video=types.Blob(data=_shrink(obs.jpeg), mime_type="image/jpeg"))
            if snap is not None:
                digest = element_digest(snap)
                if digest != self._last_digest:
                    self._last_digest = digest
                    self.shown = snap  # click_mark numbers refer to THIS list, not to later readings
                    await session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(
                            text="(Screen update from hallflame — not the user; don't reply to this.)\n" + digest)]),
                        turn_complete=False)
