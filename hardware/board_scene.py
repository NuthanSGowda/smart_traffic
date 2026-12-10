"""Turns the board frame the server already renders (routing/bitmap.py) into the JSON scene understood by the
LED_Board_WebAPI sketch's POST /api/display, using only object types that sketch already has (bitmap_hex, rect,
text) plus its one addition, "countdown".

The MQTT path draws the timer column (lamp bar, countdown, level meter, clock) on the ESP32 itself from board_frame.cpp.
The web API has no such layer, so the same column is composed here out of ordinary scene objects. Layout constants match
board_frame.cpp / index.html composeOverlay() so all three show the same thing; colour is irrelevant on a single-colour panel.
"""
from __future__ import annotations
import base64
import numpy as np
from routing.bitmap import TIMER_W

_HEX = np.array(list("0123456789ABCDEF"))


def frame_to_bits(message: dict) -> np.ndarray:
    """Server frame message ({'w','h','data': base64 of 4-bit palette indices}) -> (h, w) array of 0/1 (any non-black pixel = 1)."""
    w, h = int(message["w"]), int(message["h"])
    raw = np.frombuffer(base64.b64decode(message["data"]), np.uint8)
    if raw.size * 2 < w * h:
        raise ValueError(f"frame data too short for {w}x{h}: {raw.size} bytes")
    idx = np.empty(raw.size * 2, np.uint8)
    idx[0::2], idx[1::2] = raw >> 4, raw & 15
    return (idx[: w * h].reshape(h, w) != 0).astype(np.uint8)


def bits_to_hex_rows(bits: np.ndarray) -> list[str]:
    """One hex string per row, 4 pixels per character, leftmost pixel = the character's most significant bit -
    exactly what the sketch's drawBitmapHex() decodes (nibble & (1 << (3 - bit)))."""
    h, w = bits.shape
    pad = (-w) % 4
    if pad:
        bits = np.pad(bits, ((0, 0), (0, pad)))
    nib = bits.reshape(h, -1, 4) @ np.array([8, 4, 2, 1])
    return ["".join(_HEX[r]) for r in nib]


def frame_to_hex_rows(message: dict) -> tuple[list[str], int, int]:
    bits = frame_to_bits(message)
    return bits_to_hex_rows(bits), bits.shape[1], bits.shape[0]


def build_scene(rows: list[str], w: int, h: int, timer, level: int = 0, emergency: bool = False, clock_min=None) -> dict:
    tx = w - TIMER_W
    oy = (h - 64) // 2 if h > 64 else 0
    cx = tx + 19                      # centre used for the countdown and clock (matches board_frame.cpp's placement)
    objs: list[dict] = [{"type": "bitmap_hex", "x": 0, "y": 0, "rows": rows},
                        {"type": "rect", "x": tx + 2, "y": oy + 2, "w": max(1, w - 4 - (tx + 2)), "h": 4, "fill": True}]
    if timer is None:
        objs.append({"type": "text", "x": cx, "y": oy + 9, "scale": 3, "align": "center", "text": "--"})
    else:
        objs.append({"type": "countdown", "x": cx, "y": oy + 9, "scale": 3, "align": "center", "value": max(0, min(99, int(timer)))})
    lit = 4 if emergency else max(0, min(4, int(level)))
    for k in range(lit):                # unlit segments are simply not drawn: on a single-colour panel that is "off"
        objs.append({"type": "rect", "x": tx + 2 + k * 8, "y": oy + 37, "w": 7, "h": 6, "fill": True})
    clock = "--:--" if clock_min is None or clock_min < 0 else f"{(clock_min // 60) % 24:02d}:{clock_min % 60:02d}"
    objs.append({"type": "text", "x": cx, "y": oy + 50, "scale": 1, "align": "center", "text": clock})
    return {"clear": True, "objects": objs}
