"""The Arduino IDE sketch (esp32_arduino/) carries its own copy of the safety core and board-drawing code so it can
be a single self-contained folder. These must never silently drift from the tested PlatformIO originals (esp32/src/),
and the sketch's baked-in board size must match map.json."""
import filecmp
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1]
PIO = ROOT / "esp32/src"
INO = ROOT / "esp32_arduino/SmartTrafficESP32"


def test_shared_logic_files_are_identical_copies():
    for name in ["signal_guard.h", "signal_guard.cpp", "board_frame.cpp"]:
        assert filecmp.cmp(PIO / name, INO / name, shallow=False), f"{name} has drifted between esp32/src and esp32_arduino"


def test_arduino_ino_uses_no_leftover_display_abstraction():
    ino = (INO / "SmartTrafficESP32.ino").read_text()
    assert "displayBegin()" in ino and "displayPump()" in ino and "displayUpdate(" in ino
    assert "Display*" not in ino and "makeDisplay" not in ino and "disp->" not in ino


def test_arduino_loop_never_blocks_the_panel_scan():
    """Regression test for the "distorted board" bug: loop() (which drives dmd.scanDisplayBySPI() every
    iteration, on core 1) must never call anything that can block for a meaningful time - Wi-Fi/MQTT/JSON work
    belongs in netTask (core 0) instead. A blocking call here starves the panel's row multiplexing and the
    image tears/smears, which is exactly what was reported and fixed."""
    ino = (INO / "SmartTrafficESP32.ino").read_text()
    a = ino.index("void loop() {")
    b = ino.index("\n}\n", a)
    loop_body = ino[a:b]
    for call in ("mqtt.loop", "mqtt.connect", "WiFi.begin", "connectNetwork(", "publishStatus(", "sup.tick(", "deserializeJson", "WiFi.disconnect"):
        assert call not in loop_body, f"{call} must not be called from loop() - it can block and will distort the panel"
    assert "displayPump()" in loop_body.splitlines()[1], "displayPump() (the row-scan) must run unconditionally, every iteration"


def test_arduino_network_work_runs_on_its_own_task_off_the_display_core():
    ino = (INO / "SmartTrafficESP32.ino").read_text()
    assert "netTaskFn" in ino and "xTaskCreatePinnedToCore(netTaskFn" in ino
    # pinned away from core 1, where Arduino's own loop() (the display scan) runs
    line = next(l for l in ino.splitlines() if "xTaskCreatePinnedToCore(netTaskFn" in l)
    core = line.split(",")[-1].strip().rstrip(");").strip()
    assert core == "0", f"netTask must be pinned to core 0, not core {core}"
    for shared in ("sharedFrame", "sharedAspect", "sharedFallback"):
        assert f"xSemaphoreTake(stateMux" in ino and shared in ino, f"{shared} must be protected by the mutex"


def test_arduino_board_size_matches_map_json():
    from config import load_config
    h = (INO / "board_frame.h").read_text()
    cols = int([l for l in h.splitlines() if l.strip().startswith("#define BOARD_COLS")][0].split()[2])
    rows = int([l for l in h.splitlines() if l.strip().startswith("#define BOARD_ROWS")][0].split()[2])
    rb = load_config().junction("J1").route_board
    assert (cols, rows) == (rb.panels_cols, rb.panels_rows) == (3, 4)


def test_arduino_folder_compiles_and_matches_dashboard_pixel_for_pixel(tmp_path):
    import shutil, subprocess
    if not (shutil.which("g++") and shutil.which("node")):
        import pytest
        pytest.skip("needs g++ and node")
    exe = tmp_path / "host_test"
    subprocess.run(["g++", "-std=c++11", "-Wall", "-I", str(INO), str(PIO.parent / "test/host_test.cpp"),
                    str(INO / "signal_guard.cpp"), str(INO / "board_frame.cpp"), "-o", str(exe)], check=True)
    out = subprocess.run([str(exe)], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout

    dump = tmp_path / "dump"
    subprocess.run(["g++", "-std=c++11", "-I", str(INO), str(PIO.parent / "test/dump_pixels.cpp"),
                    str(INO / "board_frame.cpp"), "-o", str(dump)], check=True)
    cpp = subprocess.run([str(dump)], capture_output=True, text=True, check=True).stdout
    js = subprocess.run(["node", str(ROOT / "tests/overlay_dump.js"), "64", "96"], capture_output=True, text=True, check=True).stdout
    assert cpp == js
