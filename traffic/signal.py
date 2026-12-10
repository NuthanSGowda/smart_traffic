"""Signal controller + safety rules. The AI/decision engine only proposes a green target; everything that reaches the lamps
goes through this state machine, which enforces: yellow, all-red, no direct green->green jumps, max green for AUTO, hysteresis on
plan changes, emergency priority (time-capped) and operator override (time-capped).

Operator commands may cut a running green short (the operator decides), but yellow and all-red always follow."""
from __future__ import annotations
import time
from collections import deque

MIN_YELLOW, MIN_ALL_RED = 3, 1
MANUAL_MAX, EMERGENCY_MAX = 300, 90
HYST_DELTA = 4            # seconds a new plan must differ by ...
HYST_CONFIRMATIONS = 2    # ... in the same direction, on this many consecutive decisions
MANUAL_TAIL = 5.0         # after a manual hold ends, the running green gets this many more seconds before AUTO takes over


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


class SignalController:
    def __init__(self, sig, now=None):
        self.ph = [p.model_dump() for p in sig.phases]
        self.group = sig.main_group
        self.groups = list(dict.fromkeys(g for p in sig.phases for g in p.groups_green))
        self.main = next(i for i, p in enumerate(self.ph) if self.group in p["groups_green"])
        now = time.time() if now is None else now
        self.idx, self.sub, self.t0 = self.main, "GREEN", now
        self.target = float(self.ph[self.main]["default_green"])
        self.dur = self._green_for(self.idx)
        self.manual, self.manual_green, self.mode, self.emg_since = None, None, "AUTO", None
        self.pend, self.pend_n, self.empty_since = None, 0, None
        self.cross_targets, self._pend_x = {}, {}
        self.log = deque(maxlen=40)

    # ---- helpers ----
    def _y(self, i): return max(MIN_YELLOW, self.ph[i]["yellow"])
    def _ar(self, i): return max(MIN_ALL_RED, self.ph[i]["all_red"])

    def _green_for(self, i):
        p = self.ph[i]
        want = (self.target if i == self.main else self.cross_targets.get(i, p["default_green"])) if p["adaptive"] else p["default_green"]
        return clamp(want, p["green_min"], p["green_max"])

    def _go(self, sub, now):
        self.sub, self.t0 = sub, now

    def _log(self, now, msg):
        self.log.appendleft({"t": now, "msg": msg})

    # ---- planning input (from the decision engine) ----
    def propose_green(self, new, reasons, now=None):
        now = time.time() if now is None else now
        if self.manual_green is not None:            # operator fixed the green time: AUTO plans are ignored until Resume
            return False
        p = self.ph[self.main]
        new = clamp(new, p["green_min"], p["green_max"])
        cur = self.target
        if abs(new - cur) < HYST_DELTA:
            self.pend, self.pend_n = None, 0
            return False
        self.pend_n = self.pend_n + 1 if (self.pend is not None and (new - cur) * (self.pend - cur) > 0) else 1
        self.pend = new
        if self.pend_n < HYST_CONFIRMATIONS:
            return False
        self.target, self.pend, self.pend_n = float(new), None, 0
        if self.idx == self.main and self.sub == "GREEN":
            self.dur = self._green_for(self.main)
        self._log(now, f"main green {cur:.0f}s -> {new:.0f}s: " + "; ".join(reasons))
        return True

    def propose_cross_green(self, idx, new, reasons, now=None):
        """Same hysteresis as propose_green, for an adaptive non-main phase."""
        now = time.time() if now is None else now
        p = self.ph[idx]
        if not p["adaptive"] or self.manual_green is not None:
            return False
        new = clamp(new, p["green_min"], p["green_max"])
        cur = self.cross_targets.get(idx, float(p["default_green"]))
        if abs(new - cur) < HYST_DELTA:
            self._pend_x.pop(idx, None)
            return False
        prev = self._pend_x.get(idx)
        n = prev[1] + 1 if (prev and (new - cur) * (prev[0] - cur) > 0) else 1
        self._pend_x[idx] = (new, n)
        if n < HYST_CONFIRMATIONS:
            return False
        self.cross_targets[idx] = float(new)
        self._pend_x.pop(idx, None)
        self._log(now, f"{p['name'].lower().replace('_', ' ')} {cur:.0f}s -> {new:.0f}s: " + "; ".join(reasons))
        return True

    # ---- operator commands ----
    def command(self, action, duration=60, phase_id=None, now=None, respect_min_green=False):
        """FORCE_GREEN / FORCE_RED (main road) / FORCE_YELLOW (end the running green) / SET_PHASE hold a phase for `duration` s;
        SET_DURATION fixes the main green time (until RESUME); RESUME returns to AUTO."""
        now = time.time() if now is None else now
        a = action.upper()
        if a == "RESUME":
            self.manual, self.manual_green = None, None
            self._log(now, "operator: resume AUTO")
            return
        others = [i for i in range(len(self.ph)) if i != self.main]
        if a == "SET_DURATION":
            p = self.ph[self.main]
            self.manual_green = clamp(float(duration), p["green_min"], p["green_max"])
            self.target, self.pend, self.pend_n = self.manual_green, None, 0
            if self.idx == self.main and self.sub == "GREEN":
                self.dur = self.manual_green
            self._log(now, f"operator: main green fixed at {self.manual_green:.0f}s until Resume")
            return
        duration = clamp(float(duration), 5, MANUAL_MAX)
        if a == "FORCE_GREEN":
            idx = self.main
        elif a == "FORCE_RED":
            idx = others[0] if others else self.main
        elif a == "FORCE_YELLOW":
            idx = (self.idx + 1) % len(self.ph)
        elif a == "SET_PHASE":
            idx = next((i for i, p in enumerate(self.ph) if p["id"] == phase_id), None)
            if idx is None:
                raise ValueError(f"unknown phase {phase_id}")
        else:
            raise ValueError(f"unknown action {action}")
        self.manual = {"idx": idx, "dur": duration, "until": None, "action": a, "respect_min": bool(respect_min_green) and a != "FORCE_YELLOW"}
        if self.sub == "GREEN" and self.idx != idx and not self.manual["respect_min"]:
            self._go("YELLOW", now)                   # cut the running green short; yellow + all-red still follow
        self._log(now, f"operator: {a} for {duration:.0f}s" + (" (waits for minimum green)" if self.manual["respect_min"] else ""))

    # ---- state machine ----
    def tick(self, now, count, emergency):
        p, el = self.ph[self.idx], now - self.t0
        want = None
        if emergency:
            self.emg_since = self.emg_since or now
            if now - self.emg_since <= EMERGENCY_MAX:
                if self.mode != "EMERGENCY":
                    self._log(now, "emergency priority: serving main approach")
                want = (self.main, "EMERGENCY")
        else:
            self.emg_since = None
        if want is None and self.manual:
            mm = self.manual
            if mm["until"] is not None and now >= mm["until"]:
                self._log(now, "operator hold finished -> AUTO")
                self.manual = None
                if self.sub == "GREEN":
                    self.dur = el + MANUAL_TAIL
            else:
                want = (mm["idx"], "MANUAL")
        self.mode = want[1] if want else "AUTO"
        tgt = want[0] if want else None
        if self.sub == "GREEN":
            if self.manual and tgt == self.idx and self.manual["until"] is None and self.mode == "MANUAL":
                self.manual["until"] = now + self.manual["dur"]
            if tgt is not None and tgt != self.idx:
                respect = self.mode == "EMERGENCY" or (self.manual or {}).get("respect_min", False)
                if el >= p["green_min"] or not respect:
                    self._go("YELLOW", now)
            elif tgt is None:
                gap = False
                if p["adaptive"] and self.manual_green is None:
                    self.empty_since = (self.empty_since or now) if count == 0 else None
                    gap = el >= p["green_min"] and self.empty_since is not None and now - self.empty_since >= 3
                if el >= self.dur or gap:
                    if gap and el < self.dur:
                        self._log(now, "gap-out: approach empty, ending green early")
                    self._go("YELLOW", now)
        elif self.sub == "YELLOW":
            if el >= self._y(self.idx):
                self._go("ALL_RED", now)
        elif el >= self._ar(self.idx):                   # ALL_RED finished -> next phase
            self.idx = tgt if tgt is not None else (self.idx + 1) % len(self.ph)
            self.dur = self._green_for(self.idx)
            self.empty_since = None
            self._go("GREEN", now)

    # ---- outputs ----
    def _sub_dur(self):
        return {"GREEN": self.dur, "YELLOW": self._y(self.idx), "ALL_RED": self._ar(self.idx)}[self.sub]

    def _green_remaining(self, now):
        """Seconds left of the CURRENT green, or None when it is held with no end time (emergency on the main road)."""
        el, p = now - self.t0, self.ph[self.idx]
        if self.mode == "EMERGENCY":
            return None if self.idx == self.main else max(0.0, p["green_min"] - el)
        m = self.manual
        if self.mode == "MANUAL" and m:
            if m["idx"] == self.idx:
                return max(0.0, m["until"] - now) if m["until"] is not None else m["dur"]
            return max(0.0, p["green_min"] - el) if m["respect_min"] else 0.0
        return max(0.0, self.dur - el)

    def main_state(self, now):
        """(aspect of the main approach, seconds until it changes or None if unknown/held)."""
        if self.idx == self.main and self.sub in ("GREEN", "YELLOW"):
            if self.sub == "GREEN":
                return "GREEN", self._green_remaining(now)
            return "YELLOW", max(0.0, self.t0 + self._y(self.idx) - now)
        n, i = len(self.ph), self.idx
        if self.sub == "GREEN":
            t = (self._green_remaining(now) or 0.0) + self._y(i) + self._ar(i)
        elif self.sub == "YELLOW":
            t = max(0.0, self.t0 + self._y(i) - now) + self._ar(i)
        else:
            t = max(0.0, self.t0 + self._ar(i) - now)
        tgt = self.main if self.mode == "EMERGENCY" else (self.manual["idx"] if self.mode == "MANUAL" and self.manual else None)
        nxt = tgt if (tgt is not None and tgt != i) else (i + 1) % n
        while nxt != self.main:
            hold = self.manual["dur"] if (self.mode == "MANUAL" and self.manual and self.manual["idx"] == nxt) else self._green_for(nxt)
            t += hold + self._y(nxt) + self._ar(nxt)
            nxt = (nxt + 1) % n
        return "RED", t

    def group_aspects(self):
        """Lamp state of every signal group right now (what the field controller should show)."""
        p = self.ph[self.idx]
        return {g: (("GREEN" if self.sub == "GREEN" else "YELLOW" if self.sub == "YELLOW" else "RED")
                    if g in p["groups_green"] else "RED") for g in self.groups}

    def status_text(self, now):
        """One plain sentence about what an operator/emergency command is doing right now ('' in AUTO)."""
        el, p = now - self.t0, self.ph[self.idx]
        txt = ""
        if self.mode == "EMERGENCY":
            if self.idx == self.main and self.sub == "GREEN":
                txt = "Emergency: holding the main road green"
            elif self.sub == "GREEN":
                wait = max(0.0, p["green_min"] - el)
                txt = f"Emergency: current green must finish its {p['green_min']} s minimum ({wait:.0f} s left), then yellow and all-red"
            else:
                txt = "Emergency: yellow / all-red, then the main road turns green"
        elif self.mode == "MANUAL" and self.manual:
            m, name = self.manual, self.ph[self.manual["idx"]]["name"].replace("_", " ").lower()
            if self.idx == m["idx"] and self.sub == "GREEN":
                left = max(0.0, m["until"] - now) if m["until"] is not None else m["dur"]
                txt = f"Holding {name}: {left:.0f} s left, then back to AUTO"
            elif self.sub == "GREEN":
                wait = max(0.0, p["green_min"] - el)
                txt = f"Waiting for the {p['green_min']} s minimum green ({wait:.0f} s left), then switching to {name}"
            else:
                txt = f"Switching to {name}: yellow / all-red in progress"
        if self.manual_green is not None:
            txt = (txt + " | " if txt else "") + f"Main green fixed at {self.manual_green:.0f} s until Resume"
        return txt

    def snapshot(self, now):
        aspect, rem = self.main_state(now)
        p = self.ph[self.idx]
        return {"aspect": aspect, "remaining": None if rem is None else round(rem, 1), "mode": self.mode,
                "phase_id": p["id"], "phase": p["name"], "sub": self.sub, "target_green": round(self.target),
                "cross_targets": {self.ph[i]["id"]: round(v) for i, v in self.cross_targets.items()},
                "green_limits": [self.ph[self.main]["green_min"], self.ph[self.main]["green_max"]],
                "groups": self.group_aspects(), "manual": self.manual, "manual_green": self.manual_green,
                "status": self.status_text(now), "log": [{"t": x["t"], "msg": x["msg"]} for x in list(self.log)[:12]]}
