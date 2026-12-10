"""Semantic route-board content. The board never gets pixels from here, only meaning:
destination, direction, next-junction condition, alternate route, timer. The dashboard (and later the ESP32)
turns that into P10 pixels, so language switching is just a lookup."""
from __future__ import annotations

STATUS = {
    "en": {"FREE_FLOW": "CLEAR", "MODERATE": "MODERATE", "RUSH_HOUR": "RUSH HOUR", "HEAVY": "HEAVY TRAFFIC",
           "INCIDENT": "INCIDENT", "ROAD_BLOCK": "ROAD BLOCK", "EMERGENCY": "EMERGENCY", "CAMERA_FAILURE": "CLEAR"},
    "kn": {"FREE_FLOW": "ಸುಗಮ ಸಂಚಾರ", "MODERATE": "ಸಾಧಾರಣ ದಟ್ಟಣೆ", "RUSH_HOUR": "ಜನದಟ್ಟಣೆ ಸಮಯ", "HEAVY": "ಭಾರೀ ದಟ್ಟಣೆ",
           "INCIDENT": "ಅಪಘಾತ", "ROAD_BLOCK": "ರಸ್ತೆ ತಡೆ", "EMERGENCY": "ತುರ್ತು ವಾಹನ", "CAMERA_FAILURE": "ಸುಗಮ ಸಂಚಾರ"},
}
WORDS = {"en": {"alt": "ALT", "via": "VIA"}, "kn": {"alt": "", "via": "ಮೂಲಕ"}}   # kn: an arrow icon replaces the word (too small to read on 16 px rows)
CLEAR = {"FREE_FLOW", "CAMERA_FAILURE"}
# this junction's own condition as a 0-4 bar meter (0 = unknown); drawn on the board under the countdown
LEVEL = {"FREE_FLOW": 1, "MODERATE": 2, "RUSH_HOUR": 3, "HEAVY": 4, "INCIDENT": 4, "ROAD_BLOCK": 4, "EMERGENCY": 4, "CAMERA_FAILURE": 0}


def build_board(jcfg, net, states, threshold_s, aspect, remaining, own_scenario=None, emergency=False, now_dt=None):
    rb = jcfg.route_board
    lang = rb.language
    routes = []
    for r in rb.routes:
        road = net.roads[r.road_id]
        nxt = road.to
        scenario = states.get(nxt, {}).get("scenario", "FREE_FLOW")
        dest = r.destination or nxt
        alt = None
        if scenario not in CLEAR or r.road_id in net.blocked:
            alt = net.alternate(jcfg.id, r.road_id, dest, states, threshold_s)
        if r.road_id in net.blocked:
            scenario = "ROAD_BLOCK"
        alt_name = None
        if alt:
            road_id = net.edges[alt["edge"]][0]
            match = next((x for x in rb.routes if x.road_id == road_id), None)
            alt_name = ((match.display_name_kn if lang == "kn" and match.display_name_kn else match.display_name)
                        if match else net.name(alt["edge"]))
        name = r.display_name_kn if lang == "kn" and r.display_name_kn else r.display_name
        routes.append({"road_id": r.road_id, "name": name, "name_en": r.display_name, "direction": r.direction,
                       "next_junction": nxt, "scenario": scenario, "status": STATUS[lang][scenario],
                       "alternate": ({"name": alt_name, "saves_s": alt["saves_s"]} if alt else None)})
    return {"board_id": rb.id, "language": lang, "words": WORDS[lang], "signal": aspect,
            "timer": None if remaining is None else int(round(remaining)),
            "level": LEVEL.get(own_scenario, 0) if own_scenario else 0, "emergency": bool(emergency),
            "clock_min": None if now_dt is None else now_dt.hour * 60 + now_dt.minute, "routes": routes,
            "grid": {"w": rb.panels_cols * rb.panel_px[0], "h": rb.panels_rows * rb.panel_px[1]}}
