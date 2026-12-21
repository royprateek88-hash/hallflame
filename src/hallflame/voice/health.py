"""Network health: tells "hallflame is stuck" apart from "the network is slow / down".

Two signals feed it:
- a cheap TCP connect probe to Google's API host every few seconds (pure network round-trip), and
- how long the voice model takes to start answering after you finish a request.

States: "connecting" (starting up), "good", "slow", "offline" (no connection / reconnecting). The flame pill
shows an icon only when it isn't "good". A busy AI model (503 / quota) is *not* a network problem and is
reported separately by the planner, so it never shows up here.
"""

from __future__ import annotations

import asyncio
import statistics
import time
from collections import deque
from typing import Callable

PROBE_HOST = "generativelanguage.googleapis.com"
PROBE_EVERY = 8.0          # seconds between probes
PROBE_TIMEOUT = 3.0
SLOW_PROBE_MS = 450.0      # median connect time above this = slow network
SLOW_REPLY_S = 4.0         # the voice model taking longer than this to start answering = slow
FAILS_FOR_OFFLINE = 2      # consecutive failed probes before we call it offline


class NetHealth:
    def __init__(self, on_change: Callable[[str, str], None] = lambda _s, _d: None):
        self._on_change = on_change
        self.state = "connecting"
        self.detail = "Connecting…"
        self._session_up = False
        self._ever_up = False
        self._probes: deque[float] = deque(maxlen=3)   # recent connect times, ms
        self._fails = 0
        self._replies: deque[float] = deque(maxlen=3)  # recent reply delays, s

    # ---------------------------------------------------------------- inputs

    def session_up(self) -> None:
        self._session_up = self._ever_up = True
        self._fails = 0
        self._update()

    def session_down(self) -> None:
        self._session_up = False
        self._update()

    def probe(self, ms: float | None) -> None:
        """Result of one TCP connect probe (None = failed / timed out)."""
        if ms is None:
            self._fails += 1
        else:
            self._fails = 0
            self._probes.append(ms)
        self._update()

    def reply(self, seconds: float) -> None:
        """Time from the end of your request to the first sign of an answer."""
        self._replies.append(seconds)
        self._update()

    # ---------------------------------------------------------------- state

    def _update(self) -> None:
        ms = statistics.median(self._probes) if self._probes else None
        slow_replies = sum(1 for s in self._replies if s > SLOW_REPLY_S)
        if self._fails >= FAILS_FOR_OFFLINE:
            state, detail = "offline", "No connection to Google — check your internet"
        elif not self._session_up:
            state, detail = ("offline", "Reconnecting…") if self._ever_up else ("connecting", "Connecting…")
        elif ms is not None and ms > SLOW_PROBE_MS:
            state, detail = "slow", f"Slow network: {ms:.0f} ms to Google"
        elif slow_replies >= 2:
            state, detail = "slow", f"Slow replies: {self._replies[-1]:.1f} s (network or server)"
        else:
            state = "good"
            detail = f"Connected: {ms:.0f} ms" if ms is not None else "Connected"
        if (state, detail) != (self.state, self.detail):
            changed_state = state != self.state
            self.state, self.detail = state, detail
            if changed_state or state != "good":
                self._on_change(state, detail)

    # ---------------------------------------------------------------- probe loop

    async def run_probes(self, host: str = PROBE_HOST, every: float = PROBE_EVERY) -> None:
        while True:
            self.probe(await connect_ms(host))
            await asyncio.sleep(every)


async def connect_ms(host: str, port: int = 443, timeout: float = PROBE_TIMEOUT) -> float | None:
    """Milliseconds to open a TCP connection (DNS included), or None if it failed."""
    start = time.perf_counter()
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    ms = (time.perf_counter() - start) * 1000
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return ms
