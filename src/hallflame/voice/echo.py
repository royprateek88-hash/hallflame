"""Speaker playback you can cut off instantly, plus echo handling that still lets you interrupt.

- Player: hallflame's voice goes into a buffer that's played by an audio callback, so `flush()`
  silences it immediately (no waiting for queued audio).
- EchoGuard: while hallflame speaks, the mic is replaced with silence so it doesn't hear itself
  through the speakers... unless you *barge in*: if the mic gets clearly louder than the echo
  level it has learned (your voice right at the mic), playback stops and your audio goes through,
  so Gemini hears you and stops talking. Pressing Esc once or clicking the flame also hushes it.
"""

from __future__ import annotations

import math
import threading
import time

TAIL_SECONDS = 0.3        # room echo after playback ends
BARGE_RATIO = 2.6         # mic must be this much louder than the learned echo level...
BARGE_MIN_RMS = 900.0     # ...and at least this loud (int16 RMS) ...
BARGE_CHUNKS = 3          # ...for this many 100 ms chunks in a row


class Player:
    """int16 mono playback with an instantly flushable buffer."""

    def __init__(self, rate: int = 24_000):
        self.rate = rate
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._stream = None
        self.silent = False    # there are no speakers: drop the sound, or it would count as "speaking" forever
        self.last_audio = 0.0  # monotonic time audio was last played
        self._level = 0.0      # loudness of what's playing, 0..1 (the flame's "speaking" wave)
        self._level_at = 0.0

    def start(self) -> None:
        import sounddevice as sd

        self._stream = sd.RawOutputStream(samplerate=self.rate, channels=1, dtype="int16",
                                          callback=self._callback, blocksize=0)
        self._stream.start()

    def close(self) -> None:
        if self._stream is not None:
            stream, self._stream = self._stream, None
            stream.stop()
            stream.close()

    def write(self, data: bytes) -> None:
        if self.silent:
            return
        with self._lock:
            self._buf.extend(data)

    def flush(self) -> None:
        with self._lock:
            self._buf.clear()

    @property
    def pending_seconds(self) -> float:
        with self._lock:
            return len(self._buf) / 2 / self.rate

    @property
    def playing(self) -> bool:
        return self.pending_seconds > 0 or time.monotonic() - self.last_audio < TAIL_SECONDS

    @property
    def level(self) -> float:
        """Loudness of hallflame's voice right now, 0..1 (fades to 0 when nothing plays)."""
        age = time.monotonic() - self._level_at
        return self._level if age < 0.15 else self._level * max(0.0, 1 - (age - 0.15) / 0.3)

    def _callback(self, outdata, frames, _time, _status) -> None:
        need = frames * 2
        with self._lock:
            chunk = bytes(self._buf[:need])
            del self._buf[:need]
        if chunk:
            self.last_audio = time.monotonic()
            import numpy as np

            samples = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype=np.int16).astype(np.float32)
            loud = float(np.sqrt(np.mean(samples * samples))) / 5000.0 if samples.size else 0.0
            self._level = min(1.0, max(loud, self._level * 0.8))
            self._level_at = self.last_audio
        outdata[:len(chunk)] = chunk
        if len(chunk) < need:
            outdata[len(chunk):] = b"\x00" * (need - len(chunk))


def rms(chunk: bytes) -> float:
    n = len(chunk) // 2
    if not n:
        return 0.0
    total = 0
    for i in range(0, n * 2, 2):
        v = int.from_bytes(chunk[i:i + 2], "little", signed=True)
        total += v * v
    return math.sqrt(total / n)


class EchoGuard:
    def __init__(self, enabled: bool = True, speaking=lambda: False, on_barge_in=lambda: None):
        self.enabled = enabled
        self._speaking = speaking        # callable: is hallflame's voice playing right now?
        self._on_barge_in = on_barge_in  # called once when the user talks over hallflame
        self._echo_level = 300.0         # learned loudness of hallflame's own voice at the mic
        self._loud = 0
        self._held: list[bytes] = []
        self.barged_in = False           # True from a barge-in until hallflame starts a new reply

    @property
    def speaking(self) -> bool:
        return self._speaking()

    def new_reply(self) -> None:
        """hallflame started a new spoken reply: guard the mic again."""
        self.barged_in = False

    def filter(self, chunk: bytes, level: float | None = None) -> bytes:
        """Return the chunk to send to Gemini: silence while hallflame talks, unless you barge in."""
        if not self.enabled or self.barged_in or not self._speaking():
            self._loud = 0
            return chunk
        level = rms(chunk) if level is None else level
        if level > max(self._echo_level * BARGE_RATIO, BARGE_MIN_RMS):
            self._loud += 1
            self._held.append(chunk)
            if self._loud >= BARGE_CHUNKS:
                held, self._held = b"".join(self._held), []
                self._loud = 0
                self.barged_in = True
                self._on_barge_in()
                return held  # include the start of what you said, not just from detection onwards
        else:
            self._loud = 0
            self._held = []
            # learn the echo level (slowly) from what the mic hears while hallflame talks
            self._echo_level = 0.9 * self._echo_level + 0.1 * max(level, 50.0)
        return bytes(len(chunk))
