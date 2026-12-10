"""The timer column (countdown, lamp bar, level meter, clock) is drawn twice: by the dashboard (JS) and by the ESP32
(C++). This test runs both and requires identical pixels, at the real board size (3x4 panels, 96x64) and two other
sizes to prove the code isn't hardcoded to one board."""
import shutil, subprocess
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not (shutil.which("g++") and shutil.which("node")), reason="needs g++ and node")
@pytest.mark.parametrize("cols,rows", [(3, 4), (4, 4), (4, 6)])
def test_dashboard_and_firmware_draw_the_same_pixels(tmp_path, cols, rows):
    exe = tmp_path / "dump"
    subprocess.run(["g++", "-std=c++11", f"-DBOARD_COLS={cols}", f"-DBOARD_ROWS={rows}", "-I", str(ROOT / "esp32/src"),
                    str(ROOT / "esp32/test/dump_pixels.cpp"), str(ROOT / "esp32/src/board_frame.cpp"), "-o", str(exe)], check=True)
    cpp = subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout
    js = subprocess.run(["node", str(ROOT / "tests/overlay_dump.js"), str(rows * 16), str(cols * 32)], capture_output=True, text=True, check=True).stdout
    assert cpp == js and len(cpp.splitlines()) == 60
