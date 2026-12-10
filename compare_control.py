"""Does the adaptive controller actually beat fixed-time and vehicle-actuated (VAC) control?  Runs the simulator headless.

  python compare_control.py                      # 30 simulated minutes per case
  python compare_control.py --minutes 60 --cross 500 --demand 400 800 1200 1600

Modes (same simulated traffic, same seed):
  fixed     main 20 s / cross 15 s, no actuation
  vac       vehicle-actuated: main green extends while vehicles keep arriving (gap-out after 3 s empty), min 10 s, max 45 s
  adaptive  this project: queue + forecast + neighbours + scenario -> green target, with gap-out
The cross road has no camera, so it is modelled as a simple queue (arrivals --cross veh/h, 0.5 veh/s discharge on green).
Total delay counts BOTH roads: a controller that just gives the main road more green will not look good here."""
from __future__ import annotations
import argparse
from collections import deque
from datetime import datetime

from config import load_config
from runtime import JunctionRuntime
from traffic.decision import decide_green, downstream_severity
from traffic.scenario import ScenarioEngine
from traffic.signal import SignalController
from vision.detector import SimDetector
from vision.metrics import Aggregator
from vision.pipeline import VisionPipeline
from vision.sources import SimSource

FREE = {"scenario": "FREE_FLOW"}


def run(cfg, mode, demand, cross_vph, minutes, seed, hint=None):
    j = cfg.junction("J1").model_copy(deep=True)
    main = j.signal.phases[0]
    cross_ph = j.signal.phases[1]
    cross_ph.adaptive = mode == "adaptive" and hint is not None
    if mode == "fixed":
        main.adaptive = False
    elif mode == "vac":
        main.default_green = main.green_max
    sig = SignalController(j.signal, now=0.0)
    dt = 0.1
    sim = SimSource(lambda: sig.main_state(sim.t)[0], realtime=False, render=False, demand_vph=demand, fps=1 / dt, seed=seed)
    det, pipe = SimDetector(sim), VisionPipeline(j, cfg.settings, sim.size)
    agg, recent = Aggregator(5), deque(maxlen=12)
    scen, latest, last_dec = ScenarioEngine(j.thresholds, cfg.settings.rush_hours), None, -99.0
    exits = [(e, cfg.roads[[r.id for r in cfg.roads].index(e.road_id)].to) for e in j.approach.exits]
    states = {x.id: FREE for x in cfg.junctions}
    q_cross = delay_cross = arrivals_cross = 0.0
    max_q = 0
    while sim.t < minutes * 60:
        _, ts = sim.read()
        inst = pipe.process(None, ts, det)
        a = agg.add(ts, inst)
        if a:
            recent.append(a)
            latest = JunctionRuntime._smooth(list(recent))
        if mode == "adaptive" and latest and ts - last_dec >= cfg.settings.decision_interval_s:
            last_dec = ts
            asp = sig.main_state(ts)[0]
            sc = scen.classify(datetime(2026, 9, 20, 14, 0), ts, latest, None, False, None, asp == "GREEN", False)
            down, worst = downstream_severity(exits, states, set())
            g, reasons = decide_green(main, latest, sc, None, [], down, worst, j.thresholds, cross_ph, hint, j.signal.saturation_vph, j.signal.cross_saturation_vph)
            sig.propose_green(g, reasons, ts)
            if hint is not None:
                from traffic.decision import webster_split
                sig.propose_cross_green(1, webster_split(main, cross_ph, latest["arrival_rate"] * 60, hint, j.signal.saturation_vph, j.signal.cross_saturation_vph)[1], ["webster"], ts)
        sig.tick(ts, inst["count"], False)
        max_q = max(max_q, inst["queue_veh"])
        arr = cross_vph / 3600 * dt
        q_cross = max(0.0, q_cross + arr - (0.5 * dt if sig.group_aspects()["CROSS"] == "GREEN" else 0.0))
        delay_cross += q_cross * dt
        arrivals_cross += arr
    waiting = [sim.t - v["t0"] - (sim.STOP_Y - 10) / v["v0"] for v in sim.vehicles if not v.get("crossed")]
    d_main = sim.delays + waiting
    n_main, n_cross = len(d_main), max(arrivals_cross, 1e-9)
    tot = sum(d_main) + delay_cross
    return {"main_delay": sum(d_main) / max(n_main, 1), "cross_delay": delay_cross / n_cross, "total_delay": tot / (n_main + n_cross),
            "max_queue": max_q, "served_main": len(sim.delays), "cross_queue_end": q_cross}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--demand", type=float, nargs="+", default=[600, 1200, 2000], help="main road veh/h")
    ap.add_argument("--cross", type=float, nargs="+", default=[300, 650], help="cross road veh/h (true value in the simulation)")
    ap.add_argument("--seeds", type=int, default=2)
    a = ap.parse_args()
    cfg = load_config()
    print(f"{a.minutes:.0f} simulated minutes per case, {a.seeds} seeds averaged. Delay = seconds lost per vehicle, both roads (lower is better).")
    print("adaptive: no hint = blind to the cross road | hint x1 = told the right cross demand | hint x0.5 / x2 = told half / double the truth\n")
    print(f"{'main':>5} {'cross':>5}  {'mode':<15} {'total':>8} {'main':>7} {'cross':>7}")
    for x in a.cross:
        for d in a.demand:
            cases = [("fixed", None), ("vac", None), ("adaptive, no hint", None), ("adaptive hint x1", x), ("adaptive hint x0.5", x * .5), ("adaptive hint x2", x * 2)]
            for name, hint in cases:
                mode = name.split(",")[0].split(" hint")[0]
                rs = [run(cfg, mode, d, x, a.minutes, 7 + s, hint) for s in range(a.seeds)]
                m = {k: sum(r[k] for r in rs) / len(rs) for k in rs[0]}
                print(f"{d:>5.0f} {x:>5.0f}  {name:<18} {m['total_delay']:>6.1f}s {m['main_delay']:>6.1f}s {m['cross_delay']:>6.1f}s")
            print()


if __name__ == "__main__":
    main()
