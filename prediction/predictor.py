"""TrafficPredictor: loads models/traffic_forecast/current.txt -> version dir; falls back to a simple trend forecast."""
from __future__ import annotations
import json
from pathlib import Path
import pandas as pd
from .features import add_features, FEATURES, HORIZONS, TARGETS
from traffic.scenario import level_of


class TrafficPredictor:
    def __init__(self, model_dir="models/traffic_forecast", holidays=()):
        self.dir, self.holidays = Path(model_dir), holidays
        self.model, self.meta = None, {}
        self.load()

    def load(self):
        try:
            cur = (self.dir / "current.txt").read_text().strip()
            import joblib
            self.model = joblib.load(self.dir / cur / "model.joblib")
            self.meta = json.loads((self.dir / cur / "meta.json").read_text())
        except Exception:
            self.model, self.meta = None, {}

    @property
    def source(self):
        return f"model:{self.meta.get('version')}" if self.model is not None else "fallback:trend"

    def predict(self, history: list[dict], th):
        """history: list of 1-minute rows ({'time','density','avg_speed','total_vehicles'}). Returns {'5m': {...}, ...} or None."""
        if len(history) < 3:
            return None
        df = add_features(pd.DataFrame(history).set_index("time")[["density", "avg_speed", "total_vehicles"]], self.holidays)
        last = df.iloc[-1]
        out = {}
        if self.model is not None:
            try:
                y = self.model.predict(pd.DataFrame([last[FEATURES]]))[0]
                for k, name in enumerate(TARGETS):
                    v, h = name.split("_")
                    out.setdefault(h, {})["speed" if v == "speed" else "density"] = max(0.0, float(y[k]))
            except Exception:
                out = {}
        if not out:
            d15 = last["density_delta_15m"]
            slope = 0.0 if pd.isna(d15) else float(d15) / 15.0
            for h in HORIZONS:
                out[f"{h}m"] = {"density": max(0.0, float(last["density"]) + 0.5 * slope * h),
                                "speed": None if pd.isna(last["avg_speed"]) else float(last["avg_speed"])}
        for h, v in out.items():
            v["level"] = level_of(v["density"], v.get("speed"), 0, th)
        out["source"] = self.source
        return out
