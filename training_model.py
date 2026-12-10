"""Train the +5/+15/+30 minute traffic forecaster (density and speed). Never opens a camera.

  python training_model.py --csv data/j1_morning.csv --csv data/j1_evening.csv
  python training_model.py --db data/traffic.db --junction J1
  python training_model.py --synthetic 14          # 14 days of made-up data, to test the pipeline only

Time-based split (last 20% held out), compared against a 'nothing changes' baseline. Each run writes a new version folder;
current.txt is moved to it unless --no-promote. Old versions are never deleted."""
from __future__ import annotations
import argparse, json, sqlite3, sys, time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.multioutput import MultiOutputRegressor

from prediction.features import FEATURES, FEATURE_VERSION, HORIZONS, TARGETS, add_features, add_targets

MODEL_DIR = Path("models/traffic_forecast")


def synthetic(days: int) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    idx = pd.date_range("2026-08-01", periods=days * 1440, freq="1min")
    h = idx.hour + idx.minute / 60
    base = 2 + 9 * np.exp(-((h - 9) / 1.5) ** 2) + 11 * np.exp(-((h - 18) / 1.8) ** 2)
    base = base * np.where(idx.dayofweek < 5, 1.0, 0.55)
    noise = np.zeros(len(idx))
    for i in range(1, len(idx)):
        noise[i] = 0.9 * noise[i - 1] + rng.normal(0, 0.6)
    dens = np.clip(base + noise, 0, None)
    return pd.DataFrame({"density": dens, "avg_speed": np.clip(42 - 2.2 * dens + rng.normal(0, 2, len(idx)), 2, 45),
                         "total_vehicles": rng.poisson(dens * 1.5)}, index=idx)


def load(args) -> pd.DataFrame:
    parts = []
    if args.synthetic:
        parts.append(synthetic(args.synthetic))
    for p in args.csv or []:
        d = pd.read_csv(p)
        parts.append(d.set_index(pd.to_datetime(d["timestamp"]))[["density", "avg_speed", "total_vehicles"]])
    if args.db:
        con = sqlite3.connect(args.db)
        q = "SELECT * FROM observations" + (" WHERE junction_id=?" if args.junction else "")
        d = pd.read_sql(q, con, params=(args.junction,) if args.junction else ())
        parts.append(d.set_index(pd.to_datetime(d["timestamp"]))[["density", "avg_speed", "total_vehicles"]])
    if not parts:
        sys.exit("no data: use --csv, --db or --synthetic")
    df = pd.concat(parts).sort_index()
    return df[~df.index.duplicated(keep="last")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", action="append")
    ap.add_argument("--db")
    ap.add_argument("--junction")
    ap.add_argument("--synthetic", type=int, default=0)
    ap.add_argument("--holiday", action="append", default=[], help="YYYY-MM-DD (repeatable)")
    ap.add_argument("--no-promote", action="store_true")
    args = ap.parse_args()

    raw = load(args)
    feat = add_targets(add_features(raw, args.holiday))
    usable = feat[feat[TARGETS].notna().all(axis=1) & feat["density"].notna()]
    print(f"{len(raw)} raw minutes -> {len(usable)} usable rows ({len(usable) / 60:.1f} h)")
    if len(usable) < 500:
        sys.exit("need at least ~500 usable minutes (about 8-9 h of footage); collect/extract more data first")
    cut = int(len(usable) * 0.8)
    tr, te = usable.iloc[:cut], usable.iloc[cut:]
    make = lambda: MultiOutputRegressor(HistGradientBoostingRegressor(max_iter=250, learning_rate=0.06, max_depth=6, random_state=0))
    model = make().fit(tr[FEATURES], tr[TARGETS])
    pred = model.predict(te[FEATURES])
    metrics = {}
    print(f"\n{'target':<14}{'MAE':>8}{'RMSE':>8}{'R2':>8}{'baseline MAE':>15}")
    for k, name in enumerate(TARGETS):
        cur = te["density"] if name.startswith("density") else te["avg_speed"]
        base = mean_absolute_error(te[name], cur.fillna(cur.mean()))
        mae = mean_absolute_error(te[name], pred[:, k])
        rmse = float(np.sqrt(mean_squared_error(te[name], pred[:, k])))
        r2 = r2_score(te[name], pred[:, k])
        metrics[name] = {"mae": round(mae, 3), "rmse": round(rmse, 3), "r2": round(r2, 3), "baseline_mae": round(base, 3)}
        print(f"{name:<14}{mae:>8.2f}{rmse:>8.2f}{r2:>8.2f}{base:>15.2f}")
    final = make().fit(usable[FEATURES], usable[TARGETS])     # refit on everything for deployment
    version = "v_" + time.strftime("%Y%m%d_%H%M%S")
    out = MODEL_DIR / version
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(final, out / "model.joblib")
    meta = {"version": version, "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"), "feature_version": FEATURE_VERSION,
            "features": FEATURES, "targets": TARGETS, "horizons_min": HORIZONS, "rows": int(len(usable)),
            "data_span": [str(usable.index[0]), str(usable.index[-1])], "test_metrics": metrics,
            "note": "metrics come from the chronological hold-out; deployed model is refit on all rows"}
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    if not args.no_promote:
        cur = MODEL_DIR / "current.txt"
        if cur.exists():
            (MODEL_DIR / "previous.txt").write_text(cur.read_text())
        cur.write_text(version)
    print(f"\nsaved {out}" + ("" if args.no_promote else "  (now the current model)"))


if __name__ == "__main__":
    main()
