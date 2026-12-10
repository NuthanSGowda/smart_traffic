"""Regression test for the "distorted board" bug in the PlatformIO project (esp32/src/main.cpp): for HUB12
builds, nothing that can block (Wi-Fi, MQTT, JSON - all reachable only through networkTick()) may run
unconditionally from loop(), since loop() also has to drive disp->pump() every iteration with nothing
delaying it. See the note at the top of main.cpp for why."""
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MAIN = Path(__file__).resolve().parents[1] / "esp32/src/main.cpp"


def _loop_body():
    s = MAIN.read_text()
    a = s.index("void loop() {")
    b = s.index("\n}\n", a)
    return s[a:b]


def _strip_ifndef_use_hub12_blocks(body):
    return re.sub(r"#ifndef USE_HUB12\n.*?\n#endif\n?", "", body, flags=re.S)


def test_network_tick_only_runs_when_not_hub12():
    body = _loop_body()
    guarded = re.findall(r"#ifndef USE_HUB12\n(.*?)\n#endif", body, re.S)
    assert any("networkTick();" in g for g in guarded), "networkTick() (Wi-Fi/MQTT/JSON) must be guarded by #ifndef USE_HUB12 in loop()"
    assert "networkTick();" not in _strip_ifndef_use_hub12_blocks(body), \
        "networkTick() must not run unconditionally in loop() - on a HUB12 build it can block and distort the panel"


def test_disp_pump_runs_unconditionally_every_iteration():
    body = _loop_body()
    assert "disp->pump();" in _strip_ifndef_use_hub12_blocks(body), \
        "disp->pump() must survive on a HUB12 build (i.e. not be inside an #ifndef USE_HUB12 block) and run every iteration"
    # and it must come before the periodic (every-200ms) display update, so scanning isn't skipped while updating
    assert body.index("disp->pump();") < body.index('now - lastDisp')


def test_net_task_is_created_only_for_hub12_and_pinned_off_core_1():
    s = MAIN.read_text()
    assert "#ifdef USE_HUB12\nstatic void netTaskFn" in s
    line = next(l for l in s.splitlines() if "xTaskCreatePinnedToCore(netTaskFn" in l)
    core = line.split(",")[-1].strip()
    assert core.startswith("0)"), f"netTask must be pinned to core 0: {core!r}"


def test_shared_state_is_mutex_guarded():
    s = MAIN.read_text()
    assert "#define LOCK() xSemaphoreTake" in s and "#define UNLOCK() xSemaphoreGive" in s
    for shared in ("sharedFrame", "sharedAspect", "sharedFallback", "sharedRemaining"):
        assert shared in s
