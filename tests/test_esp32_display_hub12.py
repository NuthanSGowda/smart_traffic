"""Regression test for a real distortion bug: display_hub12.cpp (both deliveries) used to write all 6144 pixels
individually every update, most of them explicit "off" writes - a much heavier access pattern than anything the
user's proven-working test sketch does (which always clears the screen once, then sets only the "on" pixels via
lines/rects). The fix matches that proven pattern; this test keeps it from regressing back to the old one."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = [ROOT / "esp32/src/display_hub12.cpp", ROOT / "esp32_arduino/SmartTrafficESP32/display_hub12.cpp"]


def _update_body(text):
    key = "void update(" if "void update(" in text else "void displayUpdate("
    a = text.index(key)
    b = text.index("\n}", a)
    return text[a:b]


def test_screen_is_bulk_cleared_before_drawing():
    for f in FILES:
        body = _update_body(f.read_text())
        assert "dmd.clearScreen(true);" in body, f"{f}: must clear the screen once before drawing, like the working test sketch does"
        # clearScreen must come before the pixel loop, not after
        assert body.index("dmd.clearScreen(true);") < body.index("for (int y"), f"{f}: clearScreen must run before the pixel loop"


def test_only_lit_pixels_are_individually_written():
    for f in FILES:
        body = _update_body(f.read_text())
        assert "logicalPixel(x, y, true);" in body, f"{f}: lit pixels should be set individually"
        assert "logicalPixel(x, y, c[0]" not in body, f"{f}: must not unconditionally write every pixel on/off - only write the lit ones (background is already cleared)"
        assert "if (c[0] || c[1] || c[2])" in body, f"{f}: must skip writePixel entirely for background/off pixels"
