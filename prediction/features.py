"""Feature engineering shared by training_model.py (offline) and the live predictor. One implementation, no drift."""
from __future__ import annotations
import numpy as np
import pandas as pd

HORIZONS = [5, 15, 30]
FEATURES = ["time_sin", "time_cos", "dow_sin", "dow_cos", "is_weekday", "is_holiday", "density", "avg_speed",
            "total_vehicles", "rolling_1h_avg", "rolling_2h_avg", "rolling_3h_avg", "density_delta_15m"]
TARGETS = [f"{v}_{h}m" for h in HORIZONS for v in ("density", "speed")]
FEATURE_VERSION = "f1"


def add_features(df: pd.DataFrame, holidays=()) -> pd.DataFrame:
    """df: index = timestamps; columns include density, avg_speed, total_vehicles (1-minute rows). Returns a 1-minute grid."""
    df = df.copy()
    df.index = pd.to_datetime(df.index)
    df = df[["density", "avg_speed", "total_vehicles"]].astype(float).sort_index().resample("1min").mean()
    idx = df.index
    mins = idx.hour * 60 + idx.minute
    df["time_sin"], df["time_cos"] = np.sin(2 * np.pi * mins / 1440), np.cos(2 * np.pi * mins / 1440)
    df["dow_sin"], df["dow_cos"] = np.sin(2 * np.pi * idx.dayofweek / 7), np.cos(2 * np.pi * idx.dayofweek / 7)
    df["is_weekday"] = (idx.dayofweek < 5).astype(int)
    df["is_holiday"] = idx.strftime("%Y-%m-%d").isin(list(holidays)).astype(int)
    for h in (1, 2, 3):
        df[f"rolling_{h}h_avg"] = df["density"].rolling(f"{h}h", min_periods=5).mean()
    df["density_delta_15m"] = df["density"] - df["density"].shift(15)
    return df


def add_targets(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for h in HORIZONS:
        df[f"density_{h}m"] = df["density"].shift(-h)
        df[f"speed_{h}m"] = df["avg_speed"].shift(-h)
    return df
