// Field-controller safety core. Pure C++ (no Arduino headers) so it is unit-tested on a PC: see test/host_test.cpp
//
//   server command ─┐
//                   ├─> Supervisor ──wanted aspects──> Guard ──actual aspects──> lamps
//   local fixed plan┘   (server / fallback)             (last line of defence)
//
// Guard rules, whatever the source asks for:
//   * GREEN -> YELLOW (>= minYellow) -> RED. Never GREEN -> RED directly, never YELLOW -> GREEN.
//   * a group may turn GREEN only when every conflicting group has been RED for >= minAllRed.
//   * after power-up everything is RED for startupHoldMs.
//   * a yellow that is asked to stay is dropped to RED after maxYellowMs.
#pragma once
#include <stdint.h>

namespace tl {

enum Aspect : uint8_t { RED = 0, YELLOW = 1, GREEN = 2 };
constexpr int MAX_GROUPS = 4;
constexpr int MAX_PHASES = 6;

struct Phase {
  uint8_t greenMask;   // bit g set = group g is green in this phase
  uint32_t greenMs, yellowMs, allRedMs;
  Phase(uint8_t m = 0, uint32_t g = 0, uint32_t y = 0, uint32_t a = 0) : greenMask(m), greenMs(g), yellowMs(y), allRedMs(a) {}
};

struct Config {
  int nGroups = 2;
  bool conflict[MAX_GROUPS][MAX_GROUPS] = {};
  uint32_t minYellowMs = 3000, minAllRedMs = 1000, maxYellowMs = 10000, startupHoldMs = 3000, timeoutMs = 8000;
  Phase plan[MAX_PHASES];
  int nPhases = 0;

  // Sensible default: 2 groups (MAIN, CROSS) that conflict, 20 s / 15 s greens.
  static Config defaults();
};

class Guard {
 public:
  void begin(const Config& c, uint32_t now);
  void reconfigure(const Config& c) { cfg_ = c; }      // keeps lamp state
  void setWanted(const Aspect* want);
  void tick(uint32_t now);
  Aspect actual(int g) const { return a_[g]; }
  bool fault() const { return fault_; }

 private:
  bool canGo(int g, uint32_t now) const;
  Config cfg_;
  Aspect a_[MAX_GROUPS], want_[MAX_GROUPS];
  uint32_t since_[MAX_GROUPS], blockedSince_[MAX_GROUPS], holdUntil_ = 0;
  bool fault_ = false;
};

// Runs when the server has been silent: a plain fixed-time cycle from Config::plan.
class FixedPlan {
 public:
  void begin(const Config& c, uint32_t now);
  void tick(uint32_t now, Aspect* out);
 private:
  Config cfg_;
  int phase_ = 0, sub_ = 0;       // sub: 0 green, 1 yellow, 2 all-red
  uint32_t t0_ = 0;
};

class Supervisor {
 public:
  void begin(const Config& c, uint32_t now);
  void reconfigure(const Config& c);
  void onServer(const Aspect* want, uint32_t now);
  void tick(uint32_t now);
  bool fallback() const { return fallback_; }
  Aspect actual(int g) const { return guard_.actual(g); }
  bool fault() const { return guard_.fault(); }
  int groups() const { return cfg_.nGroups; }
 private:
  Config cfg_;
  Guard guard_;
  FixedPlan plan_;
  Aspect server_[MAX_GROUPS];
  uint32_t lastServer_ = 0;
  bool haveServer_ = false, fallback_ = true;
};

}  // namespace tl
