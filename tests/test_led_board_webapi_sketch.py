"""The LED_Board_WebAPI sketch was extended under one rule: add things, never remove or change anything that was there.
tests/fixtures/LED_Board_WebAPI.original.ino is the file as uploaded; this test keeps the extended sketch honest against it."""
import difflib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = (ROOT / "tests/fixtures/LED_Board_WebAPI.original.ino").read_text().splitlines()
EXTENDED_PATH = ROOT / "esp32_arduino/LED_Board_WebAPI/LED_Board_WebAPI.ino"
EXTENDED = EXTENDED_PATH.read_text().splitlines()


def test_every_original_line_is_still_there_in_order():
    ops = difflib.SequenceMatcher(None, ORIGINAL, EXTENDED, autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal" or tag == "insert":
            continue
        assert tag == "replace", f"original lines {i1 + 1}-{i2} were deleted"
        # the only tolerated 'replace' is a line extended in place (the original text is still its prefix)
        assert i2 - i1 == 1 and j2 - j1 == 1, f"original lines {i1 + 1}-{i2} were rewritten"
        assert EXTENDED[j1].startswith(ORIGINAL[i1].rstrip()), f"original line {i1 + 1} was altered: {ORIGINAL[i1]!r}"


def test_at_most_one_line_was_extended_in_place_and_it_is_the_object_list():
    ops = [o for o in difflib.SequenceMatcher(None, ORIGINAL, EXTENDED, autojunk=False).get_opcodes() if o[0] == "replace"]
    assert len(ops) == 1
    _, i1, _, j1, _ = ops[0]
    assert '"bitmap_hex"' in ORIGINAL[i1] and '"countdown"' in EXTENDED[j1]


def test_every_addition_is_marked_and_the_feature_is_wired_end_to_end():
    src = EXTENDED_PATH.read_text()
    assert src.count("ADDED") >= 8
    assert 'strcmp(type, "countdown") == 0' in src                       # drawn
    assert src.count("sceneReceivedMs = millis();") == 2                 # stamped by BOTH scene-accepting handlers
    assert "animate = animate || sceneHasCountdown;" in src              # keeps redrawing so it visibly ticks
    assert '"bitmap_hex","countdown"' in src                             # advertised in /api/capabilities


def test_countdown_scan_only_runs_when_a_scene_changed_not_every_loop_pass():
    """loop() calls renderCustomScene() every iteration; scanning the object list unconditionally there would cost every pass."""
    src = EXTENDED_PATH.read_text()
    body = src[src.index("void renderCustomScene"):]
    scan = body.index("sceneHasCountdown = false;")
    assert "if (force || sceneDirty)" in body[max(0, scan - 120):scan]


def test_the_hard_won_display_rules_are_still_true_of_the_sketch():
    """From the earlier distortion bugs on this exact hardware: scan every loop pass, and clear once then draw only 'on' pixels."""
    src = EXTENDED_PATH.read_text()
    loop = src[src.index("void loop()"):]
    loop = loop[:loop.index("\n}\n")]
    assert "dmd.scanDisplayBySPI();" in loop
    assert "dmd.clearScreen(true);" in src[src.index("void renderCustomScene"):]
    draw = src[src.index("void drawBitmapHex"):src.index("void drawObject")]
    assert "logicalPixel(x + xx, y + yy, true)" in draw and "false)" not in draw     # bitmap draws only ON pixels
    assert src.count("{") == src.count("}") and src.count("(") == src.count(")")


def test_the_countdown_object_reads_its_fields_like_the_text_object_does():
    src = EXTENDED_PATH.read_text()
    block = src[src.index('strcmp(type, "countdown") == 0'):]
    block = block[:block.index("return;")]
    for needed in ('obj["value"]', 'obj["scale"]', 'obj["align"]', "drawTextAligned(x, y, buf, scale, align, thickness)", "if (shown < 0) shown = 0;"):
        assert needed in block, needed
