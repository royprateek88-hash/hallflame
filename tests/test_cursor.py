"""The shard companion cursor: arcing flight, flame-tip hotspot, state pill (offscreen)."""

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


def test_shard_point_is_the_hotspot(app):
    from PySide6.QtCore import QPointF

    from hallflame.overlay.cursor import shard_path, paint_companion

    path = shard_path()
    bounds = path.boundingRect()
    assert bounds.left() == pytest.approx(0, abs=0.6)   # tip at the origin
    assert bounds.top() == pytest.approx(0, abs=0.6)
    assert bounds.width() == pytest.approx(22, abs=1.5)
    assert bounds.height() == pytest.approx(27, abs=1.5)
    assert path.contains(QPointF(11, 14))               # facet centre is inside
    assert not path.contains(QPointF(24, 2))            # empty corner stays empty
    assert not path.contains(QPointF(2, 24))            # arrowhead silhouette, not a filled blob

    for state in ("working", "paused", "error", "done", "listening", "thinking"):
        img = _render(lambda p, s=state: paint_companion(
            p, QPointF(60, 40), state=s, t=0.4, level=0.6,
            burst=0.2 if s == "done" else None))
        assert _painted_pixels(img) > 300, state


def test_label_pill_flips_at_screen_edge(app):
    from PySide6.QtCore import QPointF, QRectF

    from hallflame.overlay.cursor import paint_label_pill

    bounds = QRectF(0, 0, 220, 160)
    img = _render(lambda p: paint_label_pill(p, QPointF(205, 140), "working", bounds=bounds))
    assert _painted_pixels(img) > 500
    # pill stayed inside the bounds instead of running off the right/bottom edge
    rightmost = max(x for y in range(img.height()) for x in range(img.width())
                    if img.pixelColor(x, y).alpha() > 200)
    assert rightmost < 220


def _layer(monkeypatch, cursor):
    from hallflame.overlay.drawings import DrawLayer

    layer = DrawLayer()
    monkeypatch.setattr(layer, "_cursor_at_tip", lambda: cursor["at_tip"])
    return layer


def test_draw_layer_companion_lifecycle(app, monkeypatch):
    import time

    layer = _layer(monkeypatch, {"at_tip": True})
    assert not layer._companion_visible(0)
    layer._move_companion(500, 400)
    layer._move_companion(700, 380)
    assert layer._comp_state == "working"
    now = time.monotonic()
    assert layer._companion_visible(now)
    assert len(layer._comp_history) == 2
    layer._set_companion("approval")
    assert layer._comp_state == "approval"
    assert layer._companion_visible(now + 30)  # waits at the target for your answer
    layer._set_companion("working")
    layer._set_companion("idle")           # task landed -> Done check
    assert layer._comp_state == "done"
    assert layer._companion_visible(now)
    layer._comp_until = now - 1            # linger over
    layer._tick()
    assert layer._comp_state == "idle"
    assert not layer._companion_visible(now)


def test_no_second_cursor_left_behind(app, monkeypatch):
    import time

    cursor = {"at_tip": True}
    layer = _layer(monkeypatch, cursor)
    layer._move_companion(500, 400)
    now = time.monotonic()
    assert layer._companion_visible(now)
    assert not layer._companion_visible(now + 1.5)  # hallflame stopped driving: shard goes away
    cursor["at_tip"] = False                          # you moved the real mouse (after the flight)
    assert not layer._companion_visible(now + 0.5)
    cursor["at_tip"] = True
    layer._set_companion("paused")                    # you grabbed the mouse: hidden, no Done check
    assert layer._comp_state == "idle" and not layer._companion_visible(now)


def test_layer_is_idle_when_nothing_moves(app, monkeypatch):
    import time

    from hallflame.overlay import drawings

    layer = _layer(monkeypatch, {"at_tip": True})
    layer._set_glow(True)
    assert layer._animating(time.monotonic())               # glow fading in
    layer._glow_t0 -= 5
    assert not layer._animating(time.monotonic())           # static glow: no 60 fps repaint
    layer._tick()
    assert layer._timer.interval() == drawings.SLOW_MS
    layer._move_companion(300, 300)
    assert layer._animating(time.monotonic())
    assert layer._timer.interval() == drawings.FAST_MS


def test_error_status_suppresses_done(app, monkeypatch):
    layer = _layer(monkeypatch, {"at_tip": True})
    layer._move_companion(500, 400)
    layer._on_status("Error: couldn't find the Save button")
    assert layer._comp_state == "error"
    layer._set_companion("idle")
    assert layer._comp_state == "error"    # no celebratory check after a failure; the error lingers
