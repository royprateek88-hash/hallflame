"""Perception formatting (no desktop needed)."""

from hallflame.perception.screen import Shot
from hallflame.perception.uia import Element, Snapshot


def test_page_text_elements_render_compactly():
    snap = Snapshot("Example - Google Chrome", [
        Element(1, "HyperlinkControl", "Docs", (0, 0, 5, 5), None),
        Element(2, "TextControl", "Welcome to Example", (0, 0, 5, 5), None),
        Element(3, "EditControl", "Search", (0, 0, 5, 5), None, "cats\ndogs", ["FOCUSED"]),
    ], focused='Edit "Search" (text field)')
    lines = snap.to_text().splitlines()
    assert lines[2:] == ['[1] Hyperlink "Docs"', '[2] Text "Welcome to Example"',
                         '[3] Edit "Search" value="cats⏎dogs" (FOCUSED)']


def test_empty_snapshot_tells_model_to_use_screenshot():
    assert "rely on the screenshot" in Snapshot("Game", []).to_text()


def test_shot_maps_normalised_coords_to_screen():
    shot = Shot(b"", left=100, top=50, width=1000, height=500)
    assert shot.to_screen(0, 0) == (100, 50)
    assert shot.to_screen(500, 500) == (600, 300)
    assert shot.to_screen(2000, -5) == (1100, 50)  # clamped
