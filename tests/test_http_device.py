"""HttpDevice: the server pushing board content to an ESP32 running the LED_Board_WebAPI sketch (POST /api/display).
A mock board mimics that sketch's contract (root JSON object, 15000-byte limit, {"ok": true}, /api/capabilities)."""
import base64, json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pytest
from config import Controller, load_config, validate_detailed, dump_config
from hardware.board_scene import bits_to_hex_rows, build_scene, frame_to_bits, frame_to_hex_rows
from hardware.devices import HttpDevice, SimDevice, make_device
from routing.bitmap import BoardRenderer, FontError, TIMER_W
from routing.board import build_board
from routing.network import Network

cfg = load_config()


def real_frame(**st):
    s = {x.id: {"scenario": "FREE_FLOW"} for x in cfg.junctions}
    s.update({k: {"scenario": v} for k, v in st.items()})
    try:
        f = BoardRenderer().render(build_board(cfg.junction("J1"), Network(cfg), s, 60, "GREEN", 20))
    except FontError as e:
        pytest.skip(str(e))
    return f


class MockBoard:
    """Stands in for the ESP32. behaviour is adjustable per test."""
    def __init__(self, width=96, height=64):
        self.posts, self.width, self.height = [], width, height
        self.delay, self.status, self.reply = 0.0, 200, {"ok": True, "message": "Scene accepted"}
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def do_GET(self):
                if self.path == "/api/capabilities":
                    self._send(200, {"ok": True, "width": outer.width, "height": outer.height})
                else:
                    self._send(404, {"ok": False})
            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0)); body = self.rfile.read(n)
                if self.path != "/api/display":
                    return self._send(404, {"ok": False})
                if len(body) > 15000:                       # same limit as the sketch's handleDisplay()
                    return self._send(413, {"ok": False, "message": "JSON payload too large"})
                time.sleep(outer.delay)
                doc = json.loads(body)
                assert isinstance(doc, dict)                # "Root JSON must be an object"
                outer.posts.append((time.time(), doc, len(body)))
                self._send(outer.status, outer.reply)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown(); self.srv.server_close()


@pytest.fixture
def board():
    b = MockBoard()
    yield b
    b.close()


def ctl(port, host="127.0.0.1"):
    return Controller(device_id="ESP32-J1", protocol="http", http_host=host, http_port=port)


def msg(frame, ver=1):
    return dict(frame["message"], ver=ver)


def cmd(timer=20, level=0, emergency=False, clock_min=600):
    return {"timestamp": 1, "board": {"timer": timer, "level": level, "emergency": emergency, "clock_min": clock_min}}


def wait_for(cond, secs=4.0):
    t = time.time()
    while time.time() - t < secs:
        if cond():
            return True
        time.sleep(0.02)
    return False


# ---------------------------------------------------------------- encoding
def decode_like_esp32(rows, w=96, h=64):
    """Python port of the sketch's drawBitmapHex(): nibble & (1 << (3 - bit))."""
    out = np.zeros((h, w), np.uint8)
    for y, r in enumerate(rows[:h]):
        for n, ch in enumerate(r):
            v = int(ch, 16)
            for b in range(4):
                x = n * 4 + b
                if x < w and v & (1 << (3 - b)):
                    out[y, x] = 1
    return out


def test_hex_rows_decode_to_exactly_the_rendered_frame():
    f = real_frame(J2="HEAVY")
    rows, w, h = frame_to_hex_rows(msg(f))
    assert (w, h) == (f["w"], f["h"]) and all(len(r) == w // 4 for r in rows)
    assert (decode_like_esp32(rows, w, h) == (f["idx"] != 0)).all()


def test_hex_rows_handle_widths_not_divisible_by_four():
    bits = (np.random.default_rng(3).random((8, 30)) > 0.5).astype(np.uint8)
    rows = bits_to_hex_rows(bits)
    assert (decode_like_esp32(rows, 30, 8) == bits).all() and len(rows[0]) == 8


def test_short_frame_data_is_rejected():
    with pytest.raises(ValueError):
        frame_to_bits({"w": 96, "h": 64, "data": base64.b64encode(b"\x00" * 10).decode()})


# ---------------------------------------------------------------- scene composition
def test_scene_layout_matches_board_frame_cpp_and_stays_in_bounds():
    rows = ["0" * 24] * 64
    sc = build_scene(rows, 96, 64, timer=23, level=3, emergency=False, clock_min=18 * 60 + 42)
    assert sc["clear"] is True
    types = [o["type"] for o in sc["objects"]]
    assert types[0] == "bitmap_hex" and types.count("countdown") == 1 and types.count("text") == 1
    cd = next(o for o in sc["objects"] if o["type"] == "countdown")
    assert cd["value"] == 23 and cd["scale"] == 3 and cd["align"] == "center" and cd["x"] == 96 - TIMER_W + 19
    meter = [o for o in sc["objects"] if o["type"] == "rect" and o["y"] == 37]
    assert len(meter) == 3 and [o["x"] for o in meter] == [62, 70, 78]
    assert next(o for o in sc["objects"] if o["type"] == "text")["text"] == "18:42"
    for o in sc["objects"]:
        if o["type"] == "rect":
            assert 0 <= o["x"] and o["x"] + o["w"] <= 96 and 0 <= o["y"] and o["y"] + o["h"] <= 64
    assert len(json.dumps(sc)) < 15000                      # the sketch rejects bodies above this


def test_scene_special_cases():
    rows = ["0" * 24] * 64
    held = build_scene(rows, 96, 64, timer=None, level=0, emergency=False, clock_min=None)
    assert [o for o in held["objects"] if o["type"] == "text"][0]["text"] == "--"
    assert not any(o["type"] == "countdown" for o in held["objects"])
    assert [o["text"] for o in held["objects"] if o["type"] == "text"] == ["--", "--:--"]
    emg = build_scene(rows, 96, 64, timer=5, level=1, emergency=True, clock_min=0)
    assert len([o for o in emg["objects"] if o["type"] == "rect" and o["y"] == 37]) == 4
    assert build_scene(rows, 96, 64, timer=500, level=9, emergency=False, clock_min=0)["objects"][2]["value"] == 99


# ---------------------------------------------------------------- device against the mock board
def test_first_frame_and_command_produce_one_post_with_the_right_scene(board):
    d = HttpDevice(ctl(board.port), "J1")
    try:
        f = real_frame(J2="HEAVY")
        d.send("traffic/board/RB_J1/frame", msg(f))
        d.send("traffic/board/RB_J1/command", cmd(timer=23, level=3))
        assert wait_for(lambda: board.posts)
        doc = board.posts[0][1]
        rows = doc["objects"][0]["rows"]
        assert (decode_like_esp32(rows) == (f["idx"] != 0)).all()
        assert next(o for o in doc["objects"] if o["type"] == "countdown")["value"] == 23
        assert wait_for(lambda: d.status()["online"]) and d.status()["protocol"] == "http" and not d.status()["fault"]
    finally:
        d.close()


def test_lamp_topics_are_ignored_and_nothing_is_posted_without_a_frame(board):
    d = HttpDevice(ctl(board.port), "J1")
    try:
        d.send("traffic/junction/J1/command", {"signal": {"groups": ["GREEN", "RED"]}})
        d.send("traffic/junction/J1/config", {"groups": ["MAIN", "CROSS"]}, retain=True)
        d.send("traffic/board/RB_J1/command", cmd())                 # no frame yet: nothing to draw
        time.sleep(1.3)
        assert board.posts == []
    finally:
        d.close()


def test_throttling_repeated_identical_commands_do_not_spam_the_board(board):
    d = HttpDevice(ctl(board.port), "J1")
    try:
        d.send("traffic/board/RB_J1/frame", msg(real_frame()))
        d.send("traffic/board/RB_J1/command", cmd(timer=20))
        assert wait_for(lambda: len(board.posts) == 1)
        for _ in range(15):                                          # ~1 Hz commands while the board counts down by itself
            d.send("traffic/board/RB_J1/command", cmd(timer=20))
            time.sleep(0.05)
        time.sleep(1.2)
        assert len(board.posts) == 1
        d.send("traffic/board/RB_J1/command", cmd(timer=3))          # phase changed: timer jumped -> resync now
        assert wait_for(lambda: len(board.posts) == 2)
        d.send("traffic/board/RB_J1/frame", msg(real_frame(J2="HEAVY"), ver=2))   # board content changed
        assert wait_for(lambda: len(board.posts) == 3)
        d.send("traffic/board/RB_J1/command", cmd(timer=3, level=4))               # level meter changed
        assert wait_for(lambda: len(board.posts) == 4)
        d.send("traffic/board/RB_J1/command", cmd(timer=None, level=4))            # held: "--"
        assert wait_for(lambda: len(board.posts) == 5)
        assert not any(o["type"] == "countdown" for o in board.posts[-1][1]["objects"])
    finally:
        d.close()


def test_needs_post_rules_directly():
    d = HttpDevice.__new__(HttpDevice)
    p = {"ver": 1, "level": 2, "emergency": False, "timer": 20, "clock_min": 600, "t": 100.0}
    d._posted = p
    want = {"rows": ["0"], "ver": 1, "level": 2, "emergency": False, "timer": 20, "clock_min": 600}
    assert d._needs_post(want, 101.0) is False
    assert d._needs_post({**want, "timer": 19}, 101.0) is False       # what the board itself shows after 1 s
    assert d._needs_post({**want, "timer": 17}, 101.0) is True        # drifted by >= 2 s
    assert d._needs_post({**want, "clock_min": 601}, 101.0) is True
    assert d._needs_post(want, 100.0 + HttpDevice.RESYNC_S + 0.1) is True
    d._posted = None
    assert d._needs_post(want, 1.0) is True and d._needs_post({"ver": 1}, 1.0) is False


def test_send_never_blocks_even_when_the_board_hangs(board):
    board.delay = 3.0
    d = HttpDevice(ctl(board.port), "J1")
    try:
        f = msg(real_frame())
        t = time.time()
        for i in range(30):
            d.send("traffic/board/RB_J1/frame", dict(f, ver=i))
            d.send("traffic/board/RB_J1/command", cmd(timer=20 - i % 5))
        elapsed = time.time() - t
        assert elapsed < 0.5, f"send() blocked for {elapsed:.2f}s - it would stall the signal state machine"
    finally:
        d.close()


def test_unreachable_board_is_reported_not_raised():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()      # a port nothing listens on
    d = HttpDevice(ctl(port), "J1")
    try:
        d.send("traffic/board/RB_J1/frame", msg(real_frame()))
        d.send("traffic/board/RB_J1/command", cmd())
        assert wait_for(lambda: d.note != "")
        st = d.status()
        assert st["online"] is False and st["fault"] is True and "cannot reach" in st["note"]
    finally:
        d.close()


def test_recovers_after_the_board_comes_back(board):
    board.status, board.reply = 500, {"ok": False, "message": "busy"}
    d = HttpDevice(ctl(board.port), "J1")
    try:
        d.send("traffic/board/RB_J1/frame", msg(real_frame()))
        d.send("traffic/board/RB_J1/command", cmd())
        assert wait_for(lambda: d.fails >= 1) and "rejected" in d.note
        board.status, board.reply = 200, {"ok": True}
        assert wait_for(lambda: d.status()["online"], 8.0) and d.note == "" and d.fails == 0
    finally:
        d.close()


def test_size_mismatch_is_flagged():
    b = MockBoard(width=128, height=64)
    d = HttpDevice(ctl(b.port), "J1")
    try:
        d.send("traffic/board/RB_J1/frame", msg(real_frame()))       # server renders 96x64
        d.send("traffic/board/RB_J1/command", cmd())
        assert wait_for(lambda: "size mismatch" in d.status()["note"])
        assert d.status()["fault"] is True
    finally:
        d.close(); b.close()


def test_close_stops_the_worker_thread(board):
    d = HttpDevice(ctl(board.port), "J1")
    th = d._thread
    assert th.is_alive()
    d.close()
    th.join(3)
    assert not th.is_alive()


# ---------------------------------------------------------------- wiring
def test_make_device_and_config_support_http():
    assert isinstance(make_device(Controller(protocol="sim")), SimDevice)
    d = make_device(Controller(protocol="http", http_host="127.0.0.1", http_port=9), "J1")
    try:
        assert isinstance(d, HttpDevice) and d.base == "http://127.0.0.1:9"
    finally:
        d.close()
    data = dump_config(cfg)
    data["junctions"][1]["controller"].update(protocol="http", http_host="  ")
    errs = validate_detailed(data)
    assert any(e["path"] == "junctions.1.controller.http_host" for e in errs)
    data["junctions"][1]["controller"]["http_host"] = "192.168.4.1"
    assert validate_detailed(data) == []


def test_full_runtime_pushes_real_board_content_and_cleans_up(tmp_path, monkeypatch, board):
    """Whole server -> mock ESP32: the runtime builds the board, the HttpDevice posts it, and stopping the runtime stops the worker."""
    data = dump_config(cfg)
    data["junctions"][1]["controller"].update(protocol="http", http_host="127.0.0.1", http_port=board.port)
    (tmp_path / "map.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    import runtime
    rt = runtime.Runtime(tmp_path / "map.json")
    try:
        rt.set_scenario("J2", "HEAVY")
        assert wait_for(lambda: len(board.posts) >= 2, 12.0), "the runtime never pushed a scene to the board"
        doc = board.posts[-1][1]
        assert doc["clear"] is True and doc["objects"][0]["type"] == "bitmap_hex" and len(doc["objects"][0]["rows"]) == 64
        assert any(o["type"] in ("countdown", "text") for o in doc["objects"])
        assert rt.state()["junctions"]["J1"]["device"]["protocol"] == "http"
        th = rt.jr["J1"].device._thread
    finally:
        rt.stop()
    th.join(3)
    assert not th.is_alive()
