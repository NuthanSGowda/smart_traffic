"""Scenario = base traffic level + overlays (rush hour / incident / emergency). Rules first, ML forecast as an input."""
from __future__ import annotations

SEVERITY = {"FREE_FLOW": 1, "MODERATE": 2, "RUSH_HOUR": 3, "HEAVY": 4, "INCIDENT": 4, "ROAD_BLOCK": 5,
            "EMERGENCY": 5, "CAMERA_FAILURE": 3}
SCENARIOS = ["FREE_FLOW", "MODERATE", "RUSH_HOUR", "HEAVY", "INCIDENT", "ROAD_BLOCK", "EMERGENCY"]
ORDER = {"FREE_FLOW": 0, "MODERATE": 1, "HEAVY": 2}


def level_of(density, speed, queue, th) -> str:
    speed = 99 if speed is None else speed
    if density >= th.heavy_density or queue >= th.heavy_queue:
        return "HEAVY"
    if density >= th.moderate_density and speed <= th.heavy_speed_kmh:
        return "HEAVY"
    if density >= th.moderate_density or queue >= th.moderate_queue:
        return "MODERATE"
    return "FREE_FLOW"


def in_rush(now_dt, windows) -> bool:
    hm = now_dt.strftime("%H:%M")
    return any(a <= hm <= b for a, b in windows)


class ScenarioEngine:
    def __init__(self, th, rush_hours):
        self.th, self.rush, self._inc_since = th, rush_hours, None

    def classify(self, now_dt, now_s, m, forecast, emergency, manual, green, stale):
        def out(s, lvl, conf, src, reasons, overlays=(), confirm=False):
            return {"scenario": s, "level": lvl, "severity": SEVERITY[s], "confidence": conf, "source": src,
                    "overlays": list(overlays), "reasons": reasons, "needs_confirmation": confirm}
        if manual:
            return out(manual, "FREE_FLOW", 1.0, "MANUAL", ["set by operator"])
        if stale or m is None:
            return out("CAMERA_FAILURE", "FREE_FLOW", 1.0, "AUTO", ["no fresh camera data - fixed-time fallback"])
        th = self.th
        lvl = level_of(m["density"], m["avg_speed"], m["queue_veh"], th)
        reasons = [f"density {m['density']:.1f} PCU", f"queue {m['queue_veh']:.0f} veh", f"speed {'-' if m['avg_speed'] is None else round(m['avg_speed'])} km/h"]
        scenario, overlays, conf = lvl, [], 0.9
        fc_lvl = None
        if forecast and "30m" in forecast:
            fc_lvl = forecast["30m"].get("level")
        if in_rush(now_dt, self.rush):
            overlays.append("RUSH_HOUR")
            if lvl == "MODERATE" or (lvl == "FREE_FLOW" and fc_lvl == "HEAVY"):
                scenario = "RUSH_HOUR"
                reasons.append("rush-hour window")
        # incident: vehicles standing still while the signal is GREEN, for a sustained time
        stuck = green and m["stopped"] >= th.stopped_incident and (m["avg_speed"] or 0) <= 2
        if stuck:
            self._inc_since = self._inc_since or now_s
        else:
            self._inc_since = None
        confirm = False
        if self._inc_since and now_s - self._inc_since >= th.incident_persist_s:
            scenario, conf, confirm = "INCIDENT", 0.6, True
            reasons.append(f"{m['stopped']:.0f} vehicles stationary on green for {now_s - self._inc_since:.0f}s")
        if emergency:
            return out("EMERGENCY", lvl, 0.95, "EMERGENCY", ["emergency vehicle approaching"] + reasons, overlays)
        return out(scenario, lvl, conf, "AUTO", reasons, overlays, confirm)
