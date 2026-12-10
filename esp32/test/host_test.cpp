// Build & run on a PC:  g++ -std=c++11 -Wall -Wextra -Isrc test/host_test.cpp src/signal_guard.cpp -o host_test && ./host_test
#include <stdio.h>
#include <stdlib.h>
#include "signal_guard.h"
#include "board_frame.h"
using namespace tl;

static int failures = 0;
static uint32_t now = 1000;
#define CHECK(c, msg) do { if (!(c)) { printf("FAIL: %s  (t=%u)\n", msg, (unsigned)now); failures++; } } while (0)

struct Monitor {   // watches the lamp outputs and checks the invariants at every step
  Aspect prev[MAX_GROUPS]; uint32_t since[MAX_GROUPS]; uint32_t redSince[MAX_GROUPS]; bool init = false;
  void step(Supervisor& s, const Config& c) {
    if (!init) { for (int g = 0; g < c.nGroups; g++) { prev[g] = s.actual(g); since[g] = redSince[g] = now; } init = true; return; }
    for (int g = 0; g < c.nGroups; g++) {
      Aspect a = s.actual(g);
      if (a != prev[g]) {
        CHECK(!(prev[g] == GREEN && a == RED), "green went straight to red");
        CHECK(!(prev[g] == YELLOW && a == GREEN), "yellow went to green");
        CHECK(!(prev[g] == RED && a == YELLOW), "red went to yellow");
        if (prev[g] == YELLOW) CHECK(now - since[g] >= c.minYellowMs, "yellow shorter than minimum");
        if (a == GREEN) for (int h = 0; h < c.nGroups; h++) if (h != g && c.conflict[g][h]) {
          CHECK(s.actual(h) == RED, "conflicting group not red when going green");
          CHECK(now - redSince[h] >= c.minAllRedMs, "all-red clearance too short");
        }
        if (a == RED) redSince[g] = now;
        since[g] = now; prev[g] = a;
      }
      for (int h = g + 1; h < c.nGroups; h++)
        if (c.conflict[g][h]) CHECK(!(s.actual(g) != RED && s.actual(h) != RED), "two conflicting groups lit at once");
    }
  }
};

static void run(Supervisor& s, Monitor& m, const Config& c, const Aspect* want, int steps, bool serverAlive = true) {
  for (int i = 0; i < steps; i++) { now += 100; if (serverAlive) s.onServer(want, now); s.tick(now); m.step(s, c); }
}

int main() {
  Config c = Config::defaults();
  const Aspect MAIN_G[2] = {GREEN, RED}, CROSS_G[2] = {RED, GREEN}, BOTH_G[2] = {GREEN, GREEN}, Y_G[2] = {YELLOW, RED};

  { // 1. startup hold: all red for 3 s even if the server wants green immediately
    Supervisor s; s.begin(c, now); Monitor m; uint32_t start = now;
    for (int i = 0; i < 25; i++) { run(s, m, c, MAIN_G, 1); if (now < start + c.startupHoldMs) CHECK(s.actual(0) == RED, "green during startup hold"); }
    run(s, m, c, MAIN_G, 20);
    CHECK(s.actual(0) == GREEN && s.actual(1) == RED && !s.fallback(), "main should be green after hold");
  }
  { // 2. server flips main -> cross instantly: must go through yellow (>=3 s) and all-red (>=1 s)
    Supervisor s; s.begin(c, now); Monitor m; int yellowMs = 0, allRed = 0; bool sawCrossGreen = false;
    run(s, m, c, MAIN_G, 80);
    for (int i = 0; i < 150; i++) { run(s, m, c, CROSS_G, 1);
      if (s.actual(0) == YELLOW) yellowMs += 100;
      if (s.actual(0) == RED && s.actual(1) == RED) allRed += 100;
      if (s.actual(1) == GREEN) sawCrossGreen = true; }
    CHECK(yellowMs >= 3000, "yellow not shown for >= 3 s");
    CHECK(allRed >= 1000, "no all-red clearance");
    CHECK(sawCrossGreen, "cross never got green");
  }
  { // 3. a broken server asking for green on both groups: only one may be lit
    Supervisor s; s.begin(c, now); Monitor m;
    run(s, m, c, BOTH_G, 400);
    CHECK(!(s.actual(0) == GREEN && s.actual(1) == GREEN), "both green");
  }
  { // 4. server goes silent -> fallback cycle after the timeout; both groups get green; then the server returns
    Supervisor s; s.begin(c, now); Monitor m; bool g0 = false, g1 = false;
    run(s, m, c, MAIN_G, 80);
    uint32_t silentFrom = now;
    for (int i = 0; i < 700; i++) { run(s, m, c, MAIN_G, 1, false);
      if (now - silentFrom > c.timeoutMs + 200) { CHECK(s.fallback(), "should be in fallback"); if (s.actual(0) == GREEN) g0 = true; if (s.actual(1) == GREEN) g1 = true; } }
    CHECK(g0 && g1, "fallback plan must serve both groups");
    run(s, m, c, MAIN_G, 300);
    CHECK(!s.fallback() && s.actual(0) == GREEN, "server control should resume with main green");
  }
  { // 5. a yellow that is asked to stay is not held forever
    Supervisor s; s.begin(c, now); Monitor m;
    run(s, m, c, MAIN_G, 80);
    run(s, m, c, Y_G, 150);
    CHECK(s.actual(0) == RED, "yellow held past maxYellow");
  }
  { // 6. board frame: unpack + overlay
    static board::Frame f; static uint8_t packed[board::W * board::H / 2];
    for (size_t i = 0; i < sizeof(packed); i++) packed[i] = (i % 2) ? 0x12 : 0x30;      // px pairs (3,0) and (1,2)
    CHECK(board::unpack(packed, sizeof(packed), f) && f.valid, "unpack failed");
    CHECK(!board::unpack(packed, 10, f), "wrong size must be rejected");
    board::unpack(packed, sizeof(packed), f);
    CHECK(f.idx[0] == 3 && f.idx[1] == 0 && f.idx[2] == 1 && f.idx[3] == 2, "nibble order wrong");
    board::Overlay o; o.timerSec = 23; o.aspect = 2; o.level = 4; o.clockMin = 14 * 60 + 5;
    uint8_t rgb[3]; board::pixel(f, 0, 0, o, rgb);
    CHECK(rgb[0] == 255 && rgb[1] == 176 && rgb[2] == 0, "palette index 3 should be amber");
    board::Frame blank; blank.valid = false;
    auto lit = [&](const board::Overlay& q) { int n = 0; for (int y = 0; y < board::H; y++) for (int x = board::W - board::TIMER_W; x < board::W; x++) { board::pixel(blank, x, y, q, rgb); n += (rgb[0] | rgb[1] | rgb[2]) != 0; } return n; };
    int full = lit(o); board::Overlay q = o; q.timerSec = -1; q.clockMin = -1; int dash = lit(q);
    CHECK(full > 300 && full < 900, "overlay should light a plausible number of LEDs");
    CHECK(dash > 0 && dash < full, "'--' / '--:--' should light fewer LEDs");
    auto magenta = [&](const board::Overlay& q) { int n = 0; for (int y = 0; y < board::H; y++) for (int x = board::W - board::TIMER_W; x < board::W; x++) { board::pixel(blank, x, y, q, rgb); n += rgb[0] == 255 && rgb[1] == 85 && rgb[2] == 255; } return n; };
    board::Overlay e = o; e.emergency = true; e.blink = false; int off = magenta(e); e.blink = true; int on = magenta(e);
    CHECK(off == 0 && on > 100, "emergency meter must flash magenta");
  }

  { // 7. level meter: unlit segments must be TRUE black, so a monochrome (single-colour) panel shows them as off,
    // not lit at a dim brightness
    static board::Frame blank2; blank2.valid = false;
    board::Overlay p; p.timerSec = -1; p.clockMin = -1; p.level = 2;  // 2 of 4 bars lit
    int tx = board::W - board::TIMER_W, oy = board::H > 64 ? (board::H - 64) / 2 : 0, offBlack = 0, onNonBlack = 0;
    for (int x = tx + 2; x < tx + 2 + 31; x++) {
      if (((x - tx - 2) % 8) >= 7) continue;
      int k = (x - tx - 2) / 8;
      uint8_t rgb[3]; board::pixel(blank2, x, oy + 37, p, rgb);
      bool black = rgb[0] == 0 && rgb[1] == 0 && rgb[2] == 0;
      if (k < p.level) { if (!black) onNonBlack++; } else { if (black) offBlack++; else CHECK(false, "unlit meter segment is not black"); }
    }
    CHECK(onNonBlack == 14 && offBlack == 14, "exactly the lit segments (2 of 4, 7 px wide) should be non-black, the rest true black");
  }
  if (failures) { printf("%d FAILURES\n", failures); return 1; }
  printf("all signal guard tests passed\n");
  return 0;
}
