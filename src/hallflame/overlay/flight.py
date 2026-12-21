"""The companion cursor's flight path: a quadratic Bezier that arcs up-screen to the target.

The real Windows cursor rides this path, so flights stay snappy (0.14–0.34 s) even though
they read as flying, not gliding. Pure math, no Qt, unit tested.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MAX_TILT = 40.0        # degrees the shard leans into its travel
TRAIL_SAMPLES = 12
TRAIL_STEP = 0.022     # seconds between trail dots


def ease_in_out_cubic(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return 4 * u * u * u if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2


def arc_lift(distance: float) -> float:
    """How far the path bows up-screen: noticeable on long flights, subtle on hops."""
    return min(distance * 0.18, 90.0)


def flight_duration(distance: float) -> float:
    """Seconds for a flight: a short hop is quick, across the screen still feels like flying."""
    # same pace as the old straight glide (0.12-0.32 s): the arc should read as flying, not cost time
    return min(max(0.12 + distance / 6000.0, 0.14), 0.34)


@dataclass(frozen=True)
class Flight:
    start: tuple[float, float]
    control: tuple[float, float]
    end: tuple[float, float]
    duration: float
    start_time: float = 0.0

    @classmethod
    def plan(cls, start: tuple[float, float], end: tuple[float, float],
             at: float = 0.0, seconds: float | None = None) -> "Flight":
        sx, sy = start
        tx, ty = end
        dx, dy = tx - sx, ty - sy
        d = max(0.001, math.hypot(dx, dy))
        mid = ((sx + tx) / 2, (sy + ty) / 2)
        # The two unit normals of start->end; pick the one pointing up-screen (negative y).
        nx, ny = -dy / d, dx / d
        if ny > 0 or (ny == 0 and nx > 0):
            nx, ny = -nx, -ny
        lift = arc_lift(d)
        control = (mid[0] + nx * lift, mid[1] + ny * lift)
        return cls(start, control, end,
                   duration=seconds if seconds is not None else flight_duration(d),
                   start_time=at)

    def progress(self, at: float) -> float:
        if self.duration <= 0:
            return 1.0
        return min(max((at - self.start_time) / self.duration, 0.0), 1.0)

    def finished(self, at: float) -> bool:
        return at >= self.start_time + self.duration

    def point(self, e: float) -> tuple[float, float]:
        a, b, c = (1 - e) ** 2, 2 * (1 - e) * e, e * e
        return (a * self.start[0] + b * self.control[0] + c * self.end[0],
                a * self.start[1] + b * self.control[1] + c * self.end[1])

    def tangent(self, e: float) -> tuple[float, float]:
        return (2 * (1 - e) * (self.control[0] - self.start[0]) + 2 * e * (self.end[0] - self.control[0]),
                2 * (1 - e) * (self.control[1] - self.start[1]) + 2 * e * (self.end[1] - self.control[1]))

    def pose(self, at: float) -> tuple[tuple[float, float], float, float]:
        """(point, tilt degrees, scale) of the companion at time `at`.

        The shard's point faces up-left at rest; it rotates toward its travel
        direction, most at mid-flight, and settles upright as it lands.
        """
        u = self.progress(at)
        e = ease_in_out_cubic(u)
        tx, ty = self.tangent(e)
        angle = math.degrees(math.atan2(ty, tx)) + 135
        while angle > 180:
            angle -= 360
        while angle < -180:
            angle += 360
        w = math.sin(math.pi * u)
        tilt = max(-MAX_TILT, min(MAX_TILT, angle * w))
        return self.point(e), tilt, 1 + 0.12 * w

    def trail(self, at: float) -> list[tuple[tuple[float, float], float, float]]:
        """Spark trail behind the shard: (point, diameter, opacity), newest first."""
        if self.finished(at):
            return []
        out = []
        for i in range(1, TRAIL_SAMPLES + 1):
            t = at - i * TRAIL_STEP
            if t <= self.start_time:
                break
            k = (i - 1) / (TRAIL_SAMPLES - 1)
            out.append((self.point(ease_in_out_cubic(self.progress(t))),
                        7 - 6 * k, 0.45 * (1 - k)))
        return out
