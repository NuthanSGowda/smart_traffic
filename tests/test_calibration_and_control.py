import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cv2
import numpy as np
import pytest
from config import Calibration, Settings, Thresholds, load_config
from traffic.decision import webster_split
from traffic.signal import SignalController
from vision.calibration import CalibrationError, four_point
from vision.detector import Det
from vision.metrics import Ground, MetricsEngine

cfg = load_config()
J1 = cfg.junction("J1")

# a synthetic camera: world plane (x across, y along the road, metres) -> image, strong perspective
W2I = cv2.getPerspectiveTransform(np.float32([[0, 0], [10, 0], [10, 40], [0, 40]]), np.float32([[560, 700], [720, 700], [660, 200], [620, 200]]))


def to_img(x, y):
    return cv2.perspectiveTransform(np.float32([[[x, y]]]), W2I)[0][0]


def measured_speed_kmh(cal, true_ms=10.0, x=5.0):
    """Drive a vehicle along the road at true_ms and let MetricsEngine estimate its speed."""
    eng = MetricsEngine([[400, 150], [900, 150], [900, 720], [400, 720]], [[500, 190], [800, 190]], Ground(cal), Thresholds(), Settings())
    speeds = []
    for f in range(60):
        t = f / 10.0
        px, py = to_img(x, 3 + true_ms * t)
        inst, _ = eng.update([Det(1, "car", .9, (px - 15, py - 30, px + 15, py))], t)
        if inst["avg_speed"] is not None:
            speeds.append(inst["avg_speed"])
    return float(np.mean(speeds[-20:]))


def test_four_point_calibration_recovers_speed_under_perspective():
    # calibrate from a 4 m x 12 m rectangle drawn somewhere else on the same road plane
    quad = [to_img(3, 10), to_img(7, 10), to_img(7, 22), to_img(3, 22)]
    good = four_point([q.tolist() for q in quad], 4, 12)
    err = abs(measured_speed_kmh(Calibration(**good)) - 36) / 36
    assert err < 0.04, f"homography speed error {err:.1%}"
    flat = abs(measured_speed_kmh(Calibration(meters_per_pixel=good["meters_per_pixel"])) - 36) / 36
    assert flat > 0.15 and flat > 4 * err, "a single metres-per-pixel value should be clearly worse under this perspective"


@pytest.mark.parametrize("pts,msg", [([[0, 0], [10, 0], [10, 10]], "exactly 4"), ([[0, 0], [100, 0], [0, 100], [100, 100]], "convex"),
                                     ([[0, 0], [5, 0], [5, 5], [0, 5]], "convex")])
def test_bad_calibration_is_rejected(pts, msg):
    with pytest.raises(CalibrationError, match=msg):
        four_point(pts, 3, 10)


def test_webster_split_follows_flow_ratio():
    main, cross = J1.signal.phases
    gm, gx, cyc = webster_split(main, cross, 1500, 300, 3400, 1700)
    assert gm > gx and 30 <= cyc <= 90
    gm2, gx2, _ = webster_split(main, cross, 300, 1200, 3400, 1700)
    assert gx2 > gm2


def test_cross_phase_target_needs_hysteresis_and_adaptive_flag():
    sig = J1.signal.model_copy(deep=True)
    sc = SignalController(sig, now=0.0)
    assert sc.propose_cross_green(1, 30, ["x"], 0) is False and sc.propose_cross_green(1, 30, ["x"], 5) is True and sc.cross_targets[1] == 25   # clamped to green_max
    sig.phases[1].adaptive = False
    assert SignalController(sig, now=0.0).propose_cross_green(1, 30, ["x"], 0) is False


def test_compare_control_runs_and_fixed_time_is_sane():
    from compare_control import run
    r = run(cfg, "fixed", 600, 300, 3, 7)
    assert 0 <= r["total_delay"] < 60 and r["served_main"] > 10


def test_operator_key_and_audit_log(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import main
    from fastapi.testclient import TestClient
    monkeypatch.setattr(main, "OPERATOR_KEY", "s3cret")
    with TestClient(main.app) as c:
        assert c.get("/api/auth").json() == {"required": True}
        body = {"action": "FORCE_RED", "duration": 30}
        assert c.post("/api/junctions/J1/signal/override", json=body).status_code == 401
        assert c.post("/api/junctions/J1/signal/override", json=body, headers={"X-Operator-Key": "wrong"}).status_code == 401
        assert c.post("/api/junctions/J1/signal/override", json=body, headers={"X-Operator-Key": "s3cret"}).status_code == 200
        assert c.get("/api/state").status_code == 200                       # reading stays open
        log = c.get("/api/audit").json()
        assert len(log) == 1 and log[0]["action"] == "signal FORCE_RED"
