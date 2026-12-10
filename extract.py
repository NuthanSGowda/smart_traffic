"""Offline feature extraction: video -> 1-minute traffic rows (CSV) for training_model.py.
Uses the SAME detector/tracker/metrics code as the live system, so training data matches live inference.

  python extract.py --video videos/morning.mp4 --start "2026-09-19 07:30:00" --out data/j1_morning.csv
  python extract.py --sim --hours 48 --out data/sim.csv        # no video/YOLO needed (pipeline test / demo data)

--start is the REAL wall-clock time the video began (time-of-day features depend on it)."""
from __future__ import annotations
import argparse, csv, time
from datetime import datetime, timedelta

from config import MAP_PATH, load_config
from storage import OBS_COLS
from vision.metrics import Aggregator
from vision.pipeline import VisionPipeline


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video")
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--hours", type=float, default=24, help="simulated hours (with --sim)")
    ap.add_argument("--start", default=None, help="real start time of the footage, e.g. '2026-09-19 07:30:00'")
    ap.add_argument("--map", default=str(MAP_PATH))
    ap.add_argument("--junction", default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    cfg = load_config(a.map)
    j = cfg.junction(a.junction) if a.junction else next(x for x in cfg.junctions if not x.virtual)
    start = datetime.fromisoformat(a.start) if a.start else datetime.now().replace(second=0, microsecond=0)
    if a.sim:
        from vision.sources import SimSource
        from vision.detector import SimDetector
        src = SimSource(realtime=False, render=False, demand_vph=900, daily_profile=True,
                        sim_start_hour=start.hour + start.minute / 60, fps=10)
        det, size, end_ts = SimDetector(src), src.size, a.hours * 3600
    else:
        if not a.video:
            ap.error("give --video or --sim")
        if not a.start:
            print("WARNING: no --start given, using 'now' as the video start time. Time-of-day features will be wrong.")
        from vision.sources import FileSource
        from vision.detector import YoloDetector
        src = FileSource(a.video, realtime=False, loop=False)
        det, size, end_ts = YoloDetector(j.processing, set(cfg.settings.class_weights)), src.size, float("inf")

    pipe, agg, last, rows, t0 = VisionPipeline(j, cfg.settings, size), Aggregator(60), -1e9, 0, time.time()
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(OBS_COLS)
        while True:
            frame, ts = src.read()
            if ts is None or ts > end_ts:
                break
            if ts - last < 1.0 / j.processing.max_fps - 1e-6:
                continue
            last = ts
            inst = pipe.process(frame, ts, det)
            m = agg.add(ts, inst)
            if m:
                when = (start + timedelta(seconds=ts - 60)).replace(second=0, microsecond=0)
                w.writerow([when.isoformat(timespec="seconds"), j.id] +
                           [m.get(c) if c != "total_vehicles" else m["arrivals"] for c in OBS_COLS[2:-1]] + [""])
                rows += 1
                if rows % 30 == 0:
                    print(f"{rows} minutes extracted ({time.time() - t0:.0f}s elapsed)", flush=True)
    src.release()
    print(f"done: {rows} one-minute rows -> {a.out}")


if __name__ == "__main__":
    main()
