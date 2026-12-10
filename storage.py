"""SQLite persistence: 1-minute observations (training data), signal decisions, events. Repository-style so it can move to PostgreSQL later."""
from __future__ import annotations
import json, sqlite3, threading, time
from pathlib import Path

OBS_COLS = ["timestamp", "junction_id", "count", "density", "avg_speed", "occupancy", "avg_dwell", "queue_veh",
            "queue_m", "stopped", "total_vehicles", "arrival_rate", "departure_rate", "scenario"]


class Storage:
    def __init__(self, path="data/traffic.db"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(f"""
            CREATE TABLE IF NOT EXISTS observations({', '.join(c + (' TEXT' if c in ('timestamp','junction_id','scenario') else ' REAL') for c in OBS_COLS)});
            CREATE INDEX IF NOT EXISTS ix_obs ON observations(junction_id, timestamp);
            CREATE TABLE IF NOT EXISTS decisions(ts REAL, junction_id TEXT, mode TEXT, phase TEXT, target_green REAL,
                scenario TEXT, reasons TEXT, source TEXT);
            CREATE TABLE IF NOT EXISTS events(ts REAL, junction_id TEXT, type TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS audit(ts REAL, actor TEXT, action TEXT, detail TEXT);""")

    def add_obs(self, jid, rec):
        row = [rec["time"], jid] + [rec.get(c) for c in OBS_COLS[2:]]
        with self.lock:
            self.db.execute(f"INSERT INTO observations VALUES({','.join('?' * len(OBS_COLS))})", row)
            self.db.commit()

    def recent_obs(self, jid, minutes=200):
        with self.lock:
            cur = self.db.execute("SELECT * FROM observations WHERE junction_id=? ORDER BY timestamp DESC LIMIT ?", (jid, minutes))
            rows = [dict(zip(OBS_COLS, r)) for r in cur.fetchall()]
        for r in rows:
            r["time"] = r["timestamp"]
        return rows[::-1]

    def add_decision(self, jid, mode, phase, target, scenario, reasons, source="AUTO"):
        with self.lock:
            self.db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?)",
                            (time.time(), jid, mode, phase, target, scenario, json.dumps(reasons, ensure_ascii=False), source))
            self.db.commit()

    def add_audit(self, actor, action, detail=""):
        with self.lock:
            self.db.execute("INSERT INTO audit VALUES(?,?,?,?)", (time.time(), actor, action, detail))
            self.db.commit()

    def recent_audit(self, n=30):
        with self.lock:
            cur = self.db.execute("SELECT ts,actor,action,detail FROM audit ORDER BY ts DESC LIMIT ?", (n,))
            return [dict(zip(["ts", "actor", "action", "detail"], r)) for r in cur.fetchall()]

    def add_event(self, jid, type_, detail):
        with self.lock:
            self.db.execute("INSERT INTO events VALUES(?,?,?,?)", (time.time(), jid, type_, detail))
            self.db.commit()

    def decisions(self, jid, n=30):
        with self.lock:
            cur = self.db.execute("SELECT ts,mode,phase,target_green,scenario,reasons FROM decisions WHERE junction_id=? ORDER BY ts DESC LIMIT ?", (jid, n))
            return [dict(zip(["ts", "mode", "phase", "target_green", "scenario", "reasons"], r)) for r in cur.fetchall()]
