import base64, copy, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pytest
from config import dump_config, load_config, parse_config
from routing.bitmap import BoardRenderer, FontError, TIMER_W
from routing.board import build_board
from routing.network import Network
from traffic.signal import SignalController

cfg = load_config()
net = Network(cfg)


def board(lang="en", rows=4, **st):
    d = copy.deepcopy(dump_config(cfg))
    d["junctions"][1]["route_board"]["language"] = lang
    d["junctions"][1]["route_board"]["panels_rows"] = rows
    j = parse_config(d).junction("J1")
    s = {x.id: {"scenario": "FREE_FLOW"} for x in cfg.junctions}
    s.update({k: {"scenario": v} for k, v in st.items()})
    return build_board(j, net, s, 60, "GREEN", 20)


def render(lang="en", rows=4, **st):
    try:
        return BoardRenderer().render(board(lang, rows, **st))
    except FontError as e:
        pytest.skip(str(e))


def test_frame_format_and_timer_column_left_free():
    rb = cfg.junction("J1").route_board
    w, h = rb.panels_cols * 32, rb.panels_rows * 16
    f = render()
    assert (f["w"], f["h"]) == (w, h) and len(base64.b64decode(f["message"]["data"])) == w * h // 2
    assert f["idx"][:, w - TIMER_W:].sum() == 0 or (f["idx"][:, w - TIMER_W + 1:] == 0).all()   # only the divider line may sit there
    assert f["png"][:4] == b"\x89PNG"


def test_frame_changes_with_status_language_and_alternate():
    a, b, c = render(), render(J2="HEAVY"), render("kn", J2="HEAVY")
    assert len({a["hash"], b["hash"], c["hash"]}) == 3
    assert (c["idx"] > 0).sum() > 500


def test_packing_roundtrip():
    f = render(J2="HEAVY")
    raw = np.frombuffer(base64.b64decode(f["message"]["data"]), np.uint8)
    idx = np.empty(raw.size * 2, np.uint8)
    idx[0::2], idx[1::2] = raw >> 4, raw & 15
    assert (idx.reshape(f["h"], f["w"]) == f["idx"]).all()


def test_group_aspects_never_show_two_lit_conflicting_groups():
    sc = SignalController(cfg.junction("J1").signal, now=0.0)
    t = 0.0
    while t < 200:
        sc.tick(t, 5, False)
        g = sc.group_aspects()
        assert not (g["MAIN"] != "RED" and g["CROSS"] != "RED")
        t += 0.25


@pytest.mark.skipif(not shutil.which("g++"), reason="g++ not installed")
@pytest.mark.parametrize("cols,rows", [(3, 4), (4, 4), (4, 6)])
def test_esp32_safety_core_host_tests(tmp_path, cols, rows):
    root = Path(__file__).resolve().parents[1] / "esp32"
    exe = tmp_path / "host_test"
    subprocess.run(["g++", "-std=c++11", "-Wall", f"-DBOARD_COLS={cols}", f"-DBOARD_ROWS={rows}", "-I", str(root / "src"),
                    str(root / "test/host_test.cpp"), str(root / "src/signal_guard.cpp"), str(root / "src/board_frame.cpp"), "-o", str(exe)], check=True)
    out = subprocess.run([str(exe)], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout


def test_kannada_harfbuzz_fallback_matches_raqm():
    pytest.importorskip("uharfbuzz")
    pytest.importorskip("freetype")
    import routing.bitmap as bm
    try:
        a = BoardRenderer().render(board("kn", J2="HEAVY"))
        bm.FORCE_HB = True
        b = BoardRenderer().render(board("kn", J2="HEAVY"))
    except FontError as e:
        pytest.skip(str(e))
    finally:
        bm.FORCE_HB = False
    la, lb = int((a["idx"] > 0).sum()), int((b["idx"] > 0).sum())
    assert abs(la - lb) / la < 0.15


def test_full_layout_on_six_rows_and_compact_on_four():
    full, compact = render(rows=6, J2="HEAVY"), render(rows=4, J2="HEAVY")
    assert full["h"] == 96 and compact["h"] == 64
    assert (full["idx"] > 0).sum() > (compact["idx"] > 0).sum() * 0.9      # full shows status text as well
    for f in (full, compact):
        assert not f["idx"][:, 128 - TIMER_W + 1:].any()                     # timer column stays free for the overlay


def test_board_dict_carries_overlay_info():
    from datetime import datetime
    b = build_board(cfg.junction("J1"), net, {x.id: {"scenario": "FREE_FLOW"} for x in cfg.junctions}, 60, "RED", 30, "HEAVY", True, datetime(2026, 9, 20, 14, 5))
    assert b["level"] == 4 and b["emergency"] is True and b["clock_min"] == 14 * 60 + 5
