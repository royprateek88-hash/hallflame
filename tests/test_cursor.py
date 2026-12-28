"""The halo cursor: arcing flight, ring around the real pointer, state chip, DrawLayer lifecycle (offscreen)."""

import math
import sys

import pytest

from hallflame.overlay.flight import Flight, arc_lift, ease_in_out_cubic, flight_duration


def test_flight_arcs_up_screen_and_lands_on_target():
    f = Flight.plan((100, 500), (900, 500), at=0.0)
    assert f.point(0) == (100, 500)
    assert f.point(1) == (900, 500)
    mid = f.point(0.5)
    assert mid[0] == pytest.approx(500)
    assert mid[1] < 500 - 30  # bowed up-screen, not a straight line
    # flying right-to-left arcs up too, never down into the taskbar
    back = Flight.plan((900, 500), (100, 500), at=0.0)
    assert back.point(0.5)[1] < 500 - 30
    # vertical flight still bows sideways-up
    down = Flight.plan((500, 100), (500, 800), at=0.0)
    assert down.point(0.5)[1] == pytest.approx(450)


def test_flight_timing_and_easing():
    assert flight_duration(10) == pytest.approx(0.14)   # short hop floor
    assert flight_duration(100_000) == 0.34             # across-the-screen cap
    assert flight_duration(1200) == pytest.approx(0.32)  # no slower than the old straight glide
    assert arc_lift(100) == pytest.approx(18)
    assert arc_lift(10_000) == 90
    assert ease_in_out_cubic(0) == 0
    assert ease_in_out_cubic(0.5) == pytest.approx(0.5)
    assert ease_in_out_cubic(1) == 1
    assert ease_in_out_cubic(0.25) < 0.25       # gentle start
    assert ease_in_out_cubic(0.75) > 0.75       # gentle landing


def test_pose_tilts_mid_flight_and_settles():
    f = Flight.plan((0, 400), (800, 400), at=10.0)
    _, tilt_start, scale_start = f.pose(10.0)
    point, tilt_mid, scale_mid = f.pose(10.0 + f.duration / 2)
    _, tilt_end, scale_end = f.pose(10.0 + f.duration)
    assert tilt_start == pytest.approx(0)
    assert abs(tilt_mid) > 5 and scale_mid > 1.05   # leaning in, slightly bigger
    assert tilt_end == pytest.approx(0) and scale_end == pytest.approx(1)
    assert 0 < point[0] < 800


def test_trail_dots_shrink_and_fade():
    f = Flight.plan((0, 0), (1000, 0), at=0.0, seconds=1.2)
    trail = f.trail(f.duration / 2)
    assert len(trail) == 12
    diameters = [d for _, d, _ in trail]
    opacities = [o for _, _, o in trail]
    assert diameters == sorted(diameters, reverse=True)
    assert opacities == sorted(opacities, reverse=True)
    assert f.trail(f.duration + 1) == []  # gone once landed


pytest.importorskip("PySide6")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(sys.argv)


def _render(draw, size=(220, 160)):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter

    img = QImage(size[0], size[1], QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    draw(p)
    p.end()
    return img


def _painted_pixels(img):
    return sum(1 for y in range(img.height()) for x in range(img.width())
               if img.pixelColor(x, y).alpha() > 10)


def test_shard_and_guide_arrow_paint_cleanly(app):
    from PySide6.QtCore import QPointF

    from hallflame.overlay.cursor import arrow_path, paint_arrow, paint_shard, shard_pixels

    path = arrow_path()
    bounds = path.boundingRect()
    assert bounds.left() == pytest.approx(0, abs=0.6)   # guide arrow tip at the origin
    assert bounds.top() == pytest.approx(0, abs=0.6)
    assert path.contains(QPointF(10, 10))
    assert not path.contains(QPointF(24, 2))

    for state in ("working", "approval", "done", "error", "stopped"):
        img = _render(lambda p, s=state: paint_shard(p, QPointF(80, 60), state=s))
        assert _painted_pixels(img) > 300, state
        for base in (32, 64):  # as a mouse pointer: opaque right behind the hotspot, whole shard inside
            bgra, size, (hx, hy) = shard_pixels(state, base)
            alpha = lambda x, y: bgra[(y * size + x) * 4 + 3]  # noqa: E731
            assert len(bgra) == size * size * 4 and alpha(hx + 3, hy + 4) == 255
            assert all(alpha(size - 1, i) == 0 and alpha(i, size - 1) == 0 for i in range(size)), "nothing cut off"

    arrow_img = _render(lambda p: paint_arrow(p, QPointF(40, 40)))
    assert _painted_pixels(arrow_img) > 200


def test_chip_flips_at_screen_edge(app):
    from PySide6.QtCore import QPointF, QRectF

    from hallflame.overlay.cursor import paint_chip

    bounds = QRectF(0, 0, 220, 160)
    img = _render(lambda p: paint_chip(p, QPointF(205, 140), "working", bounds=bounds))
    assert _painted_pixels(img) > 300
    # chip stayed inside the bounds instead of running off the right/bottom edge
    rightmost = max(x for y in range(img.height()) for x in range(img.width())
                    if img.pixelColor(x, y).alpha() > 200)
    assert rightmost < 220


def _layer(monkeypatch, pos=(500.0, 400.0)):
    from hallflame.overlay.drawings import DrawLayer

    layer = DrawLayer()
    monkeypatch.setattr(layer, "_pointer", lambda: pos)
    return layer


def test_draw_layer_companion_lifecycle(app, monkeypatch):
    import time

    layer = _layer(monkeypatch)
    assert not layer._companion_visible(0)
    layer._set_companion("working")
    layer._move_companion(500, 400)
    layer._move_companion(700, 380)
    assert layer._comp_state == "working"
    now = time.monotonic()
    assert layer._companion_visible(now)
    assert len(layer._comp_history) == 2
    layer._set_companion("approval")
    assert layer._comp_state == "approval"
    assert layer._companion_visible(now + 30)  # waits for your answer
    layer._set_companion("working")
    layer._set_companion("idle")               # task landed -> Done
    assert layer._comp_state == "done"
    assert layer._companion_visible(now)
    layer._comp_until = now - 1                # linger over
    layer._tick()
    assert layer._comp_state == "idle"
    assert not layer._companion_visible(now)


def test_paused_and_off_hide_the_shard_without_done(app, monkeypatch):
    import time

    layer = _layer(monkeypatch)
    layer._set_companion("working")
    now = time.monotonic()
    assert layer._companion_visible(now)
    layer._set_companion("paused")                    # you grabbed the mouse: hidden, no Done flash
    assert layer._comp_state == "idle" and not layer._companion_visible(now)
    layer._set_companion("working")
    layer._set_companion("off")                       # quiet dismiss: no Done flash
    assert layer._comp_state == "idle" and not layer._companion_visible(now)


def test_layer_is_idle_when_nothing_moves(app, monkeypatch):
    import time

    from hallflame.overlay import drawings

    layer = _layer(monkeypatch)
    layer._set_glow(True)
    assert layer._interval(time.monotonic()) == drawings.FAST_MS  # glow fading in
    layer._glow_t0 -= 5
    assert layer._interval(time.monotonic()) == drawings.SLOW_MS  # static glow: no 60 fps repaint
    layer._tick()
    assert layer._timer.interval() == drawings.SLOW_MS
    layer._set_companion("working")
    assert layer._timer.interval() == drawings.FAST_MS
    layer._comp_since -= 2.0
    layer._moved_at -= 2.0
    assert layer._interval(time.monotonic()) == drawings.WATCH_MS  # only watching for your hand
    layer._move_companion(300, 300)
    assert layer._timer.interval() == drawings.FAST_MS            # comet tail animates at 60 fps


def test_error_status_suppresses_done(app, monkeypatch):
    layer = _layer(monkeypatch)
    layer._set_companion("working")
    layer._on_status("Error: couldn't find the Save button")
    assert layer._comp_state == "error"
    layer._set_companion("idle")
    assert layer._comp_state == "error"    # no celebratory Done after a failure; the error lingers
