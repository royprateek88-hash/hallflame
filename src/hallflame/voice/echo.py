"""Echo guard: stop hallflame from hearing its own voice through the speakers.

While audio is playing (plus a short tail for room echo), mic chunks are replaced with
silence before they reach Gemini. Sending silence (instead of nothing) keeps the server's
voice-activity detection timing sane. To interrupt hallflame while it talks, use the
overlay's Stop button or press Esc twice — or turn the guard off when using headphones.
"""

from __future__ import annotations

import threading
import time

TAIL_SECONDS = 0.35


class EchoGuard:
    def __init__(self, enabled: bool = True, out_rate: int = 24_000):
        self.enabled = enabled
        self.out_rate = out_rate
        self._lock = threading.Lock()
        self._speaking_until = 0.0

    def on_playback(self, num_samples: int) -> None:
        """Call when `num_samples` of output audio are queued for playback."""
        dur = num_samples / self.out_rate
        with self._lock:
            now = time.monotonic()
            self._speaking_until = max(self._speaking_until, now) + dur

    def on_interrupted(self) -> None:
        with self._lock:
            self._speaking_until = time.monotonic()

    @property
    def speaking(self) -> bool:
        return time.monotonic() < self._speaking_until

    def filter(self, chunk: bytes) -> bytes:
        """Return the chunk unchanged, or silence if hallflame is (or just was) speaking."""
        if not self.enabled:
            return chunk
        if time.monotonic() < self._speaking_until + TAIL_SECONDS:
            return bytes(len(chunk))
        return chunk
