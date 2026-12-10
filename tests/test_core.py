import copy, json, math, sys, time
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from config import ConfigError, load_config, parse_config, dump_config
from routing.network import Network
from routing.board import build_board
from traffic.scenario import ScenarioEngine
from traffic.decision import decide_green, downstream_severity
from traffic.signal import SignalController, MIN_YELLOW
from prediction.features import add_features
from prediction.predictor import TrafficPredictor
import pandas as pd

cfg = load_config()
J1 = cfg.junction("J1")


def states(**kw):
    s = {j.id: {"scenario": "FREE_FLOW"} for j in cfg.junctions}
    s.update({k: {"scenario": v} for k, v in kw.items()})
    return s


# ---------- config ----------
def test_config_loads_and_edges_two_way():
    assert len([e for e in dump_config(cfg)["edges"] if e["road_id"] == "R_J1_J2"]) == 2


@pytest.mark.parametrize("mutate,msg", [
    (lambda d: d["roads"][1].__setitem__("to", "J99"), "unknown junction"),
    (lambda d: d["junctions"][1]["roi"].__setitem__("polygon", [[1, 1], [2, 2]]), "at least 3"),
    (lambda d: d["junctions"][1]["signal"]["phases"][0].__setitem__("yellow", 1), "yellow"),
    (lambda d: d["junctions"][1]["approach"]["exits"][0].__setitem__("turn_share", 0.9), "sum to 1"),
    (lambda d: d["junctions"][1]["signal"]["phases"][0]["groups_green"].append("CROSS"), "conflicting"),
    (lambda d: d["junctions"][1]["route_board"].__setitem__("panels_rows", 3), "board is"),
])
def test_config_rejects_bad_edits(mutate, msg):
    d = copy.deepcopy(dump_config(cfg))
    mutate(d)
    with pytest.raises(ConfigError, match=msg):
        parse_config(d)


# ---------- routing / board ----------
def test_no_alternate_when_clear():
    assert Network(cfg).alternate("J1", "R_J1_J2", "J4", states(), 60) is None


def test_alternate_when_direct_junction_heavy():
    a = Network(cfg).alternate("J1", "R_J1_J2", "J4", states(J2="HEAVY"), 60)
    assert a and a["edge"] == "R_J1_J3"


def test_roadblock_forces_alternate_and_board_text():
    net = Network(cfg)
    net.blocked.add("R_J1_J2")
    b = build_board(J1, net, states(), 60, "GREEN", 12)
    r = b["routes"][0]
    assert r["scenario"] == "ROAD_BLOCK" and r["alternate"]["name"] == "Brigade Road"
    assert b["timer"] == 12


def test_board_kannada_switch():
    d = copy.deepcopy(dump_config(cfg))
    d["junctions"][1]["route_board"]["language"] = "kn"
    j = parse_config(d).junction("J1")
    b = build_board(j, Network(cfg), states(J2="HEAVY"), 60, "RED", 30)
    assert b["routes"][0]["name"] == "ಮೆಜೆಸ್ಟಿಕ್" and b["routes"][0]["status"] == "ಭಾರೀ ದಟ್ಟಣೆ"


# ---------- scenario + decision ----------
M_HEAVY = dict(density=16, avg_speed=6, queue_veh=9, stopped=6, occupancy=30, avg_dwell=20, arrival_rate=20, departure_rate=10, count=12)
M_FREE = dict(M_HEAVY, density=1, avg_speed=35, queue_veh=0, stopped=0, count=1)


def classify(m, **kw):
    e = ScenarioEngine(J1.thresholds, cfg.settings.rush_hours)
    a = dict(now_dt=datetime(2026, 9, 20, 14, 0), now_s=1000.0, m=m, forecast=None, emergency=False, manual=None, green=True, stale=False)
    a.update(kw)
    return e.classify(**a)


def test_scenarios():
    assert classify(M_FREE)["scenario"] == "FREE_FLOW"
    assert classify(M_HEAVY)["scenario"] == "HEAVY"
    assert classify(M_FREE, emergency=True)["scenario"] == "EMERGENCY"
    assert classify(M_FREE, manual="ROAD_BLOCK")["source"] == "MANUAL"
    assert classify(None, stale=True)["scenario"] == "CAMERA_FAILURE"


def test_queue_at_red_is_not_an_incident_but_standing_on_green_is():
    e = ScenarioEngine(J1.thresholds, cfg.settings.rush_hours)
    stuck = dict(M_HEAVY, avg_speed=0.5, stopped=5)
    kw = dict(now_dt=datetime(2026, 9, 20, 14, 0), m=stuck, forecast=None, emergency=False, manual=None, stale=False)
    for t in (0, 30, 100):
        assert e.classify(now_s=t, green=False, **kw)["scenario"] != "INCIDENT"
    e.classify(now_s=200, green=True, **kw)
    assert e.classify(now_s=260, green=True, **kw)["scenario"] == "INCIDENT"


def test_downstream_congestion_limits_green():
    p = J1.signal.phases[0]
    sc = classify(M_HEAVY)
    exits = [(e, cfg.roads[[r.id for r in cfg.roads].index(e.road_id)].to) for e in J1.approach.exits]
    free_sev, w0 = downstream_severity(exits, states(), set())
    heavy_sev, w1 = downstream_severity(exits, states(J2="HEAVY", J3="HEAVY"), set())
    g_free, _ = decide_green(p, M_HEAVY, sc, None, [], free_sev, w0, J1.thresholds)
    g_heavy, r = decide_green(p, M_HEAVY, sc, None, [], heavy_sev, w1, J1.thresholds)
    assert g_free > g_heavy == p.green_min and any("downstream" in x for x in r)


# ---------- signal safety ----------
def run(sc, seconds, count=5, emergency=False, dt=0.25, t=0.0):
    end = t + seconds
    while t < end:
        sc.tick(t, count, emergency)
        t += dt
    return t


def test_full_cycle_respects_yellow_and_all_red_and_never_skips():
    sc = SignalController(J1.signal, now=0.0)
    seen, t = [], 0.0
    while t < 200:
        sc.tick(t, 5, False)
        seen.append((sc.idx, sc.sub))
        t += 0.25
    order = [seen[0]] + [b for a, b in zip(seen, seen[1:]) if a != b]
    for (i, s), (i2, s2) in zip(order, order[1:]):
        assert (s, s2) in [("GREEN", "YELLOW"), ("YELLOW", "ALL_RED"), ("ALL_RED", "GREEN")]
        if s == "ALL_RED":
            assert i2 != i


def test_min_green_and_max_green_and_hysteresis():
    sc = SignalController(J1.signal, now=0.0)
    assert sc.propose_green(45, ["x"], 0) is False          # needs 2 consecutive confirmations
    assert sc.propose_green(45, ["x"], 5) is True and sc.target == 45
    assert sc.propose_green(200, ["x"], 6) is False and sc.target == 45   # clamped to green_max, no change
    sc2 = SignalController(J1.signal, now=0.0)
    sc2.propose_green(sc2.target + 2, ["small change"], 0)
    assert sc2.target == 20                                  # < 4 s change ignored


def test_manual_red_cuts_green_at_once_but_keeps_yellow_and_all_red():
    sc = SignalController(J1.signal, now=0.0)
    t = run(sc, 3)                                           # only 3 s into the green (minimum is 10 s)
    sc.command("FORCE_RED", 30, now=t)
    assert sc.sub == "YELLOW"                                # the green is cut at once
    sc.tick(t, 5, False)
    assert "Switching" in sc.status_text(t)
    seen = []
    for _ in range(400):
        sc.tick(t, 5, False)
        if not seen or seen[-1][0] != (sc.idx, sc.sub): seen.append(((sc.idx, sc.sub), t))
        t += 0.25
    order = [k for k, _ in seen]
    assert order[:4] == [(0, "YELLOW"), (0, "ALL_RED"), (1, "GREEN"), (1, "YELLOW")]     # yellow -> all-red -> cross green (held) -> yellow
    dur = {k: seen[i + 1][1] - tm for i, (k, tm) in enumerate(seen[:4])}     # first pass only
    assert dur[(0, "YELLOW")] >= 4 - 0.3 and dur[(0, "ALL_RED")] >= 2 - 0.3 and 29 <= dur[(1, "GREEN")] <= 36
    assert sc.mode == "AUTO" or sc.manual is None


def test_manual_can_wait_for_minimum_green():
    sc = SignalController(J1.signal, now=0.0)
    t = run(sc, 3)
    sc.command("FORCE_RED", 20, now=t, respect_min_green=True)
    t = run(sc, 5, t=t)
    assert (sc.idx, sc.sub) == (0, "GREEN") and "minimum green" in sc.status_text(t)
    t = run(sc, 4, t=t)
    assert sc.sub in ("YELLOW", "ALL_RED")


def test_manual_hold_countdown_is_real_not_dashes():
    sc = SignalController(J1.signal, now=0.0)
    t = run(sc, 12)
    sc.command("FORCE_GREEN", 30, now=t)
    t = run(sc, 1, t=t)
    a, rem = sc.main_state(t)
    assert a == "GREEN" and rem is not None and 28 <= rem <= 30
    sc2 = SignalController(J1.signal, now=0.0)
    t = run(sc2, 12)
    sc2.command("FORCE_RED", 20, now=t)
    t = run(sc2, 5, t=t)                                      # yellow (4 s) is over, all-red running
    a, rem = sc2.main_state(t)
    assert a == "RED" and 24 <= rem <= 29                     # rest of yellow/all-red + 20 s hold + its yellow/all-red


def test_set_duration_fixes_main_green_until_resume():
    sc = SignalController(J1.signal, now=0.0)
    sc.command("SET_DURATION", 33, now=0)
    assert sc.target == 33 and sc.propose_green(12, ["auto plan"], 1) is False and sc.propose_green(12, ["auto plan"], 2) is False and sc.target == 33
    assert "fixed at 33" in sc.status_text(0)
    sc.command("RESUME", now=3)
    assert sc.manual_green is None and sc.propose_green(12, ["auto plan"], 4) is False and sc.propose_green(12, ["auto plan"], 5) is True


def test_emergency_gets_main_green_after_safe_transition():
    sc = SignalController(J1.signal, now=0.0)
    t = run(sc, 40)                                          # wait until we're on the cross phase
    while sc.idx != 1:
        t = run(sc, 1, t=t)
    t = run(sc, 12, emergency=True, t=t)
    for _ in range(80):
        t = run(sc, 1, emergency=True, t=t)
        if sc.idx == 0 and sc.sub == "GREEN":
            break
    assert sc.idx == 0 and sc.sub == "GREEN" and sc.mode == "EMERGENCY"


def test_gap_out_ends_green_early_when_approach_empty():
    sc = SignalController(J1.signal, now=0.0)
    run(sc, 30, count=0)
    assert sc.sub != "GREEN" or sc.idx != 0


# ---------- features + predictor ----------
def _hist(n=200):
    idx = pd.date_range("2026-09-19 06:00", periods=n, freq="1min")
    return pd.DataFrame({"density": [3 + i * 0.05 for i in range(n)], "avg_speed": 30.0, "total_vehicles": 4}, index=idx)


def test_features_shape_and_fallback_prediction(tmp_path):
    f = add_features(_hist())
    assert {"time_sin", "rolling_3h_avg", "density_delta_15m"} <= set(f.columns)
    hist = [{"time": t.isoformat(), **r} for t, r in _hist().to_dict("index").items()]
    p = TrafficPredictor(model_dir=tmp_path).predict(hist, J1.thresholds)
    assert p["source"] == "fallback:trend" and p["30m"]["density"] > p["5m"]["density"]
