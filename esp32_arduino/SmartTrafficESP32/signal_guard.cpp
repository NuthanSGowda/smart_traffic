#include "signal_guard.h"
#include <string.h>

namespace tl {

Config Config::defaults() {
  Config c;
  c.nGroups = 2;
  c.conflict[0][1] = c.conflict[1][0] = true;
  c.plan[0] = Phase(0x1, 20000, 4000, 2000);   // MAIN green
  c.plan[1] = Phase(0x2, 15000, 4000, 2000);   // CROSS green
  c.nPhases = 2;
  return c;
}

// ------------------------------------------------------------------ Guard
void Guard::begin(const Config& c, uint32_t now) {
  cfg_ = c;
  for (int g = 0; g < MAX_GROUPS; g++) { a_[g] = RED; want_[g] = RED; since_[g] = now; blockedSince_[g] = 0; }
  holdUntil_ = now + c.startupHoldMs;
  fault_ = false;
}

void Guard::setWanted(const Aspect* want) {
  for (int g = 0; g < cfg_.nGroups; g++) want_[g] = want[g];
}

bool Guard::canGo(int g, uint32_t now) const {
  if ((int32_t)(now - holdUntil_) < 0) return false;
  for (int h = 0; h < cfg_.nGroups; h++)
    if (h != g && cfg_.conflict[g][h] && !(a_[h] == RED && now - since_[h] >= cfg_.minAllRedMs)) return false;
  return true;
}

void Guard::tick(uint32_t now) {
  bool anyFault = false;
  for (int g = 0; g < cfg_.nGroups; g++) {
    switch (a_[g]) {
      case GREEN:
        if (want_[g] != GREEN) { a_[g] = YELLOW; since_[g] = now; }
        break;
      case YELLOW: {
        uint32_t el = now - since_[g];
        if ((el >= cfg_.minYellowMs && want_[g] != YELLOW) || el >= cfg_.maxYellowMs) { a_[g] = RED; since_[g] = now; }
        break;
      }
      case RED:
        if (want_[g] == GREEN) {
          if (canGo(g, now)) { a_[g] = GREEN; since_[g] = now; blockedSince_[g] = 0; }
          else {
            if (!blockedSince_[g]) blockedSince_[g] = now ? now : 1;
            if (now - blockedSince_[g] > 30000) anyFault = true;   // asked for green for 30 s but never allowed
          }
        } else blockedSince_[g] = 0;
        break;
    }
  }
  fault_ = anyFault;
}

// ------------------------------------------------------------------ FixedPlan
void FixedPlan::begin(const Config& c, uint32_t now) { cfg_ = c; phase_ = 0; sub_ = 2; t0_ = now; }   // start in all-red

void FixedPlan::tick(uint32_t now, Aspect* out) {
  for (int g = 0; g < MAX_GROUPS; g++) out[g] = RED;
  if (cfg_.nPhases == 0) return;
  const Phase& p = cfg_.plan[phase_];
  uint32_t dur = sub_ == 0 ? p.greenMs : sub_ == 1 ? p.yellowMs : p.allRedMs;
  if (now - t0_ >= dur) {
    t0_ = now;
    if (sub_ == 0) sub_ = 1;
    else if (sub_ == 1) sub_ = 2;
    else { sub_ = 0; phase_ = (phase_ + 1) % cfg_.nPhases; }
  }
  const Phase& q = cfg_.plan[phase_];
  if (sub_ == 2) return;
  for (int g = 0; g < cfg_.nGroups; g++)
    if (q.greenMask & (1 << g)) out[g] = sub_ == 0 ? GREEN : YELLOW;
}

// ------------------------------------------------------------------ Supervisor
void Supervisor::begin(const Config& c, uint32_t now) {
  cfg_ = c;
  guard_.begin(c, now);
  plan_.begin(c, now);
  for (int g = 0; g < MAX_GROUPS; g++) server_[g] = RED;
  haveServer_ = false; fallback_ = true; lastServer_ = now;
}

void Supervisor::reconfigure(const Config& c) {
  if (c.nGroups != cfg_.nGroups) return;      // group count change needs a re-flash / planned restart
  cfg_ = c;
  guard_.reconfigure(c);
}

void Supervisor::onServer(const Aspect* want, uint32_t now) {
  for (int g = 0; g < cfg_.nGroups; g++) server_[g] = want[g];
  lastServer_ = now; haveServer_ = true;
}

void Supervisor::tick(uint32_t now) {
  Aspect want[MAX_GROUPS];
  bool live = haveServer_ && (now - lastServer_) <= cfg_.timeoutMs;
  if (live) {
    if (fallback_) fallback_ = false;
    memcpy(want, server_, sizeof(want));
  } else {
    if (!fallback_) { fallback_ = true; plan_.begin(cfg_, now); }
    plan_.tick(now, want);
  }
  guard_.setWanted(want);
  guard_.tick(now);
}

}  // namespace tl
