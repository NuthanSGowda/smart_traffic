"""Turns (own traffic + forecast + neighbours + scenario) into a recommended green time with human-readable reasons.
It only RECOMMENDS. The signal controller / safety layer decides what is actually allowed."""
from __future__ import annotations
from .scenario import SEVERITY, ORDER

FRAC = {"FREE_FLOW": 0.0, "MODERATE": 0.4, "RUSH_HOUR": 0.7, "HEAVY": 0.9, "INCIDENT": 0.4,
        "ROAD_BLOCK": 0.0, "EMERGENCY": 1.0}


def downstream_severity(exits, states, blocked_roads=()):
    """Turn-share weighted severity of the junctions this approach discharges into."""
    tot, worst, worst_sev = 0.0, None, 0
    for e, nxt in exits:
        sev = 5 if e.road_id in blocked_roads else SEVERITY.get(states.get(nxt, {}).get("scenario", "FREE_FLOW"), 1)
        tot += e.turn_share * sev
        if sev > worst_sev:
            worst, worst_sev = nxt, sev
    return tot, worst


def webster_split(main, cross, q_main_vph, q_cross_vph, sat_main, sat_cross):
    """Webster's method: cycle from the critical flow ratios, greens split in proportion. Returns (main green, cross green, cycle)."""
    ym, yc = min(0.85, q_main_vph / sat_main), min(0.85, q_cross_vph / sat_cross)
    Y = min(0.9, max(ym + yc, 0.05))
    lost = main.yellow + main.all_red + cross.yellow + cross.all_red + 4        # + start-up lost time
    cycle = max(30.0, min(90.0, (1.5 * lost + 5) / (1 - Y)))
    g_total = cycle - lost
    return g_total * ym / Y, g_total * yc / Y, cycle


def decide_green(phase, m, scenario, forecast, upstream, down_sev, down_worst, th, cross=None, cross_vph=None, sat_main=3400, sat_cross=1700):
    lo, hi = phase.green_min, phase.green_max
    rng, reasons = hi - lo, []
    if scenario["scenario"] == "CAMERA_FAILURE" or m is None:
        return phase.default_green, ["camera unavailable: fixed-time green"]
    frac = FRAC.get(scenario["scenario"], 0.4)
    t = lo + frac * rng
    reasons.append(f"scenario {scenario['scenario']}")
    q = m.get("queue_peak", m["queue_veh"])          # worst queue in the last cycle (the queue at green start), not the draining one
    demand = lo + q * th.headway_s
    if cross is not None and cross_vph is not None and scenario["scenario"] not in ("EMERGENCY", "INCIDENT", "ROAD_BLOCK"):
        gm, _, cyc = webster_split(phase, cross, m["arrival_rate"] * 60.0, cross_vph, sat_main, sat_cross)
        t = max(lo, min(hi, gm))
        demand = min(demand, t + 0.35 * rng)          # a big queue may stretch the Webster split, but not without limit
        reasons[-1] = f"scenario {scenario['scenario']}; Webster split for main {m['arrival_rate'] * 60:.0f} / cross {cross_vph:.0f} veh/h = {gm:.0f}s (cycle {cyc:.0f}s)"
    if demand > t:
        t = demand
        reasons.append(f"queue of {q:.0f} vehicles needs ~{demand:.0f}s to discharge")
    fc15 = (forecast or {}).get("15m", {}).get("level")
    if fc15 and ORDER.get(fc15, 0) > ORDER.get(scenario.get("level", "FREE_FLOW"), 0):
        t += 0.15 * rng
        reasons.append(f"forecast +15 min is {fc15}")
    if any(s.get("scenario") in ("HEAVY", "RUSH_HOUR", "EMERGENCY") for s in upstream):
        t += 3
        reasons.append("heavy/priority flow arriving from previous junction")
    cap = None
    if down_sev >= 3.5:
        cap = lo
    elif down_sev >= 2.8:
        cap = lo + 0.3 * rng
    elif down_sev >= 2.2:
        cap = lo + 0.6 * rng
    if cap is not None and t > cap:
        t = cap
        reasons.append(f"downstream {down_worst} congested - limiting release (spillback)")
    return int(round(max(lo, min(hi, t)))), reasons
