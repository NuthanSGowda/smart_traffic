"""Runtime: builds one vision loop + one control loop per real junction, and owns the shared network state.
Adding a junction = editing map.json; nothing here mentions J1/J2."""
from __future__ import annotations
import json, threading, time, traceback
from collections import deque
from datetime import datetime, timedelta
import cv2

from config import MAP_PATH, dump_config, load_config, parse_config, save_config
from vision.sources import make_source
from vision.detector import SimDetector, YoloDetector
from vision.pipeline import VisionPipeline
from vision.metrics import Aggregator
from traffic.scenario import ScenarioEngine, SCENARIOS
from traffic.decision import decide_green, downstream_severity
from traffic.signal import SignalController
from routing.network import Network
from routing.board import build_board
from routing.bitmap import BoardRenderer
from prediction.predictor import TrafficPredictor
from hardware.devices import make_device
from storage import Storage
from diagnostics import warnings as diag_warnings

FREE = {"scenario": "FREE_FLOW", "level": "FREE_FLOW", "severity": 1, "source": "AUTO"}


class JunctionRuntime:
    def __init__(self, rt, j):
        self.rt, self.j, self.id = rt, j, j.id
        self._stop = threading.Event()
        self.signal = SignalController(j.signal)
        self.scen = ScenarioEngine(j.thresholds, rt.cfg.settings.rush_hours)
        self.device = make_device(j.controller, j.id)
        self.agg5, self.agg60 = Aggregator(5), Aggregator(60)
        self.recent5, self.hist = deque(maxlen=12), deque(maxlen=240)   # 12 x 5 s = one full signal cycle of smoothing
        cutoff = datetime.now() - timedelta(minutes=30)      # warm start only from a fresh, contiguous history
        for r in rt.storage.recent_obs(j.id, 240):
            try:
                if datetime.fromisoformat(r["time"]) >= cutoff:
                    self.hist.append(r)
            except Exception:
                pass
        self.latest = self.instant = self.forecast = self.scenario = self.decision = self.board = None
        self.sig = self.signal.snapshot(time.time())
        self.manual_scenario, self.emergency_manual, self.emergency_until = None, False, 0.0
        self.sim, self.geom_dirty, self.frame_jpeg, self.raw, self.frame_size = None, False, None, None, None
        self.fps, self.health, self.error = 0.0, "STARTING", ""
        self.det_info, self.src_fps, self.skipped = None, None, 0
        self.last_metrics = self.last_decision = self.last_sent = self.last_enc = 0.0
        self.cmd_n = 0
        self.frame, self.frame_ver, self.frame_sig, self.frame_error, self.frame_retry = None, None, None, "", 0.0
        self.threads = [threading.Thread(target=self._vision_loop, daemon=True, name=f"vision-{j.id}"),
                        threading.Thread(target=self._control_loop, daemon=True, name=f"control-{j.id}")]

    def start(self):
        for t in self.threads:
            t.start()

    def stop(self):
        self._stop.set()
        for t in self.threads:
            t.join(timeout=3)
        close = getattr(self.device, "close", None)
        if close:
            close()

    # ------------------------------------------------------------------ vision
    def _vision_loop(self):
        src = None
        try:
            s = self.j.source
            if s.type == "sim":
                src = make_source(s, signal_getter=lambda: self.signal.main_state(time.time())[0], demand_vph=900)
                self.sim = src
            else:
                src = make_source(s)
            settings, pr = self.rt.cfg.settings, self.j.processing
            det, pipe, last, n, t_fps = None, None, -1e9, 0, time.time()
            while not self._stop.is_set():
                frame, ts = src.read()
                if ts is None:
                    self.health = "OFFLINE"
                    time.sleep(0.3)
                    continue
                size = (frame.shape[1], frame.shape[0]) if frame is not None else src.size
                if det is None:
                    self.health = "LOADING MODEL"
                    det = SimDetector(src) if src.kind == "sim" else YoloDetector(pr, set(settings.class_weights))
                    self.src_fps = getattr(src, "fps", None) if src.kind == "file" else None
                if pipe is None or self.geom_dirty:
                    pipe, self.geom_dirty, self.frame_size = VisionPipeline(self.j, settings, size), False, size
                if ts - last < 1.0 / pr.max_fps - 1e-6:
                    continue
                last = ts
                inst = pipe.process(frame, ts, det)
                self.det_info, self.skipped = det.info(), getattr(src, "skipped", 0)
                self.instant, self.last_metrics, self.health, self.error = inst, time.time(), "STREAMING", ""
                if self.latest is None:
                    self.latest = self._smooth([inst])
                if inst["emergency"]:
                    self.emergency_until = time.time() + 20
                a5 = self.agg5.add(ts, inst)
                if a5:
                    self.recent5.append(a5)
                    self.latest = self._smooth(list(self.recent5))
                a60 = self.agg60.add(ts, inst)
                if a60:
                    self._on_minute(a60)
                n += 1
                if time.time() - t_fps >= 1:
                    self.fps, n, t_fps = n / (time.time() - t_fps), 0, time.time()
                if frame is not None:
                    self.raw = frame
                    if time.time() - self.last_enc > 0.1:
                        asp, rem = self.sig["aspect"], self.sig["remaining"]
                        img = pipe.annotate(frame, ts, f"{asp} {'' if rem is None else int(rem)}s")
                        if img.shape[1] > 1100:
                            k = 1100 / img.shape[1]
                            img = cv2.resize(img, None, fx=k, fy=k)
                        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
                        if ok:
                            self.frame_jpeg, self.last_enc = buf.tobytes(), time.time()
        except Exception as e:
            self.health, self.error = "ERROR", f"{type(e).__name__}: {e}"
            traceback.print_exc()
        finally:
            if src:
                src.release()

    @staticmethod
    def _smooth(items):
        keys = ("count", "density", "avg_speed", "occupancy", "avg_dwell", "queue_veh", "queue_m", "stopped",
                "arrival_rate", "departure_rate")
        out = {}
        for k in keys:
            vals = [x[k] for x in items if x.get(k) is not None]
            out[k] = float(sum(vals) / len(vals)) if vals else None
        for k in ("arrival_rate", "departure_rate"):
            if out[k] is None:
                out[k] = 0.0
        out["queue_peak"] = max((x["queue_veh"] for x in items if x.get("queue_veh") is not None), default=0.0)
        return out

    def _on_minute(self, a60):
        rec = dict(a60)
        rec["time"] = datetime.now().replace(second=0, microsecond=0).isoformat(timespec="seconds")
        rec["total_vehicles"] = a60["arrivals"]
        rec["scenario"] = self.scenario["scenario"] if self.scenario else ""
        self.hist.append(rec)
        self.rt.storage.add_obs(self.id, rec)
        self.forecast = self.rt.predictor.predict(list(self.hist), self.j.thresholds)

    # ------------------------------------------------------------------ control
    def _device_config(self):
        sg, groups = self.j.signal, self.signal.groups
        gi = {g: i for i, g in enumerate(groups)}
        return {"groups": groups,
                "conflicts": [[gi[a], gi[b]] for a, b in sg.conflicts if a in gi and b in gi],
                "plan": [{"green": [gi[g] for g in p.groups_green], "green_s": p.default_green,
                          "yellow_s": max(3, p.yellow), "all_red_s": max(1, p.all_red)} for p in sg.phases],
                "timeout_s": 8, "min_yellow_s": 3, "min_all_red_s": 1}

    def _update_frame(self):
        """Re-render the board bitmap only when its content changes (the timer is drawn on the device)."""
        b = self.board
        sig = json.dumps([b["language"], b["grid"], [(r["name"], r["direction"], r["status"], r["scenario"], (r["alternate"] or {}).get("name"))
                                                      for r in b["routes"]]], ensure_ascii=False)
        if sig == self.frame_sig and not (self.frame_error and time.time() > self.frame_retry):
            return
        self.frame_sig, self.frame_retry = sig, time.time() + 10
        try:
            f = self.rt.renderer.render(b)
            self.frame, self.frame_ver, self.frame_error = f, (self.frame_ver or 0) + 1, ""
            self.device.send(f"traffic/board/{self.j.route_board.id}/frame", dict(f["message"], ver=self.frame_ver), retain=True)
        except Exception as e:
            self.frame, self.frame_error = None, f"{type(e).__name__}: {e}"

    def _control_loop(self):
        j, st = self.j, self.rt.cfg.settings
        self.device.send(f"traffic/junction/{self.id}/config", self._device_config(), retain=True)
        while not self._stop.is_set():
            now, dt = time.time(), datetime.now()
            try:
                j, states = self.j, self.rt.states
                exits = [(e, self.rt.network.edges[e.road_id][2]) for e in j.approach.exits] if j.approach else []
                up = [states.get(u, FREE) for u in (j.approach.upstream if j.approach else [])]
                stale = now - self.last_metrics > 10
                aspect, rem = self.signal.main_state(now)
                emergency = self.emergency_manual or now < self.emergency_until or any(s.get("scenario") == "EMERGENCY" for s in up)
                self.scenario = self.scen.classify(dt, now, self.latest, self.forecast, emergency, self.manual_scenario,
                                                   aspect == "GREEN", stale)
                m = self.latest
                self.rt.states[self.id] = {**{k: self.scenario[k] for k in ("scenario", "level", "severity", "source")},
                                           "density": m and m["density"], "queue": m and m["queue_veh"],
                                           "speed": m and m["avg_speed"], "updated": now}
                if now - self.last_decision >= st.decision_interval_s:
                    self.last_decision = now
                    down, worst = downstream_severity(exits, states, self.rt.network.blocked_roads())
                    mainp = j.signal.phases[self.signal.main]
                    sg = j.signal
                    xi = next((i for i in range(len(sg.phases)) if i != self.signal.main), None)
                    xp = sg.phases[xi] if xi is not None else None
                    from traffic.scenario import in_rush
                    xv = (sg.cross_demand_rush_vph if (sg.cross_demand_rush_vph is not None and in_rush(dt, st.rush_hours)) else sg.cross_demand_vph)
                    green, reasons = decide_green(mainp, None if stale else m, self.scenario, self.forecast, up, down, worst, j.thresholds,
                                                  xp, xv, sg.saturation_vph, sg.cross_saturation_vph)
                    if xp is not None and xv is not None and not stale and m and xp.adaptive:
                        from traffic.decision import webster_split
                        _, gx, cyc = webster_split(mainp, xp, m["arrival_rate"] * 60.0, xv, sg.saturation_vph, sg.cross_saturation_vph)
                        self.signal.propose_cross_green(xi, gx, [f"Webster split, cross {xv:.0f} veh/h, cycle {cyc:.0f}s"], now)
                    if self.signal.propose_green(green, reasons, now):
                        self.rt.storage.add_decision(self.id, self.signal.mode, mainp.id, green, self.scenario["scenario"], reasons)
                    self.decision = {"green": green, "reasons": reasons, "downstream_severity": round(down, 1)}
                count = 1 if (stale or self.instant is None) else self.instant["count"]
                self.signal.tick(now, count, emergency)
                self.sig = self.signal.snapshot(now)
                aspect, rem = self.signal.main_state(now)
                if j.route_board:
                    self.board = build_board(j, self.rt.network, states, st.alt_route_threshold_s, aspect, rem,
                                             self.scenario["scenario"], emergency, dt)
                    self._update_frame()
                if now - self.last_sent >= 1.0:
                    self.last_sent, self.cmd_n = now, self.cmd_n + 1
                    self.device.send(f"traffic/junction/{self.id}/command", {
                        "command_id": f"CMD-{self.cmd_n}", "timestamp": int(now), "junction_id": self.id,
                        "signal": {"aspect": aspect, "remaining": None if rem is None else round(rem, 1),
                                   "mode": self.signal.mode, "phase": self.sig["phase_id"],
                                   "groups": [self.sig["groups"][g] for g in self.signal.groups]},
                        "display": {"level": self.board["level"] if self.board else 0, "emergency": bool(emergency),
                                    "clock_min": dt.hour * 60 + dt.minute}})
                    if j.route_board and self.board:
                        self.device.send(f"traffic/board/{j.route_board.id}/command", {"timestamp": int(now), "board": self.board})
            except Exception:
                traceback.print_exc()
            time.sleep(0.25)

    # ------------------------------------------------------------------ view
    def view(self):
        j = self.j
        return {"name": j.name, "source": j.source.type, "frame_size": self.frame_size, "fps": round(self.fps, 1),
                "health": self.health, "error": self.error, "metrics": self.latest,
                "instant": {k: v for k, v in (self.instant or {}).items() if k in ("count", "by_class", "emergency")},
                "scenario": self.scenario, "manual_scenario": self.manual_scenario, "forecast": self.forecast,
                "signal": self.sig, "decision": self.decision, "board": self.board,
                "frame_ver": self.frame_ver, "frame_error": self.frame_error,
                "detector": self.det_info, "skipped_frames": self.skipped,
                "warnings": diag_warnings(j, self.frame_size, self.fps, self.src_fps, self.det_info),
                "emergency": self.emergency_manual or time.time() < self.emergency_until,
                "device": self.device.status(),
                "sim": {"demand_vph": self.sim.demand_vph} if self.sim is not None else None,
                "roi": j.roi.model_dump(), "stop_line": j.stop_line.model_dump(),
                "calibration": j.calibration.model_dump()}


class Runtime:
    def __init__(self, path=MAP_PATH):
        self.path = path
        self.storage = Storage()
        self.jr: dict[str, JunctionRuntime] = {}
        self.build(load_config(path))

    def build(self, cfg):
        self.cfg = cfg
        self.network = Network(cfg)
        self.renderer = BoardRenderer(cfg.settings.font_en, cfg.settings.font_kn)
        self.network.blocked_roads = lambda: set(self.network.blocked)
        self.states = {j.id: dict(FREE) for j in cfg.junctions}
        self.predictor = TrafficPredictor(holidays=cfg.settings.holidays)
        self.jr = {j.id: JunctionRuntime(self, j) for j in cfg.junctions if not j.virtual}
        for r in self.jr.values():
            r.start()

    def stop(self):
        for r in self.jr.values():
            r.stop()

    def reload(self, cfg):
        blocked = set(self.network.blocked)
        self.stop()
        self.build(cfg)
        self.network.blocked |= {b for b in blocked if b in self.network.roads}

    def _swap_cfg(self, cfg):
        """Hot-swap config without restarting cameras (language, ROI, stop line, calibration)."""
        save_config(cfg, self.path)
        self.cfg = cfg
        self.renderer = BoardRenderer(cfg.settings.font_en, cfg.settings.font_kn)
        for jid, r in self.jr.items():
            r.j = cfg.junction(jid)

    # --------------- operator actions
    def override(self, jid, action, duration, phase_id, respect_min_green=False):
        self.jr[jid].signal.command(action, duration, phase_id, respect_min_green=respect_min_green)

    def set_scenario(self, jid, scenario):
        if scenario is not None and scenario not in SCENARIOS:
            raise ValueError(f"scenario must be one of {SCENARIOS}")
        if jid in self.jr:
            self.jr[jid].manual_scenario = scenario
        elif jid in self.states:
            self.states[jid] = dict(FREE) if scenario is None else {"scenario": scenario, "level": "FREE_FLOW", "severity": 3, "source": "MANUAL"}
        else:
            raise KeyError(jid)

    def block_road(self, road_id, blocked):
        if road_id not in self.network.roads:
            raise KeyError(road_id)
        (self.network.blocked.add if blocked else self.network.blocked.discard)(road_id)

    def set_emergency(self, jid, active):
        self.jr[jid].emergency_manual = active

    def set_language(self, board_id, lang):
        data = dump_config(self.cfg)
        for j in data["junctions"]:
            if j.get("route_board") and j["route_board"]["id"] == board_id:
                j["route_board"]["language"] = lang
                return self._swap_cfg(parse_config(data))
        raise KeyError(board_id)

    def patch_vision(self, jid, patch: dict):
        data = dump_config(self.cfg)
        j = next(x for x in data["junctions"] if x["id"] == jid)
        j.update({k: v for k, v in patch.items() if v is not None})
        cfg = parse_config(data)
        self._swap_cfg(cfg)
        self.jr[jid].geom_dirty = True

    def set_sim(self, jid, demand_vph=None, ambulance=False):
        s = self.jr[jid].sim
        if s is None:
            raise ValueError("junction is not using the simulator")
        if demand_vph is not None:
            s.demand_vph = max(0.0, min(4000.0, demand_vph))
        if ambulance:
            s.spawn_ambulance()

    # --------------- views
    def state(self):
        return {"time": time.time(), "junctions": {k: v.view() for k, v in self.jr.items()},
                "network": {"states": self.states, "blocked": sorted(self.network.blocked),
                            "nodes": [{"id": j.id, "name": j.name, "lat": j.lat, "lon": j.lon, "virtual": j.virtual} for j in self.cfg.junctions],
                            "roads": [{"id": r.id, "name": r.name, "from": r.from_, "to": r.to} for r in self.cfg.roads]},
                "predictor": self.predictor.source, "scenarios": SCENARIOS}
