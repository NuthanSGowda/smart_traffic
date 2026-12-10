// Prints a checksum per test overlay so a script can compare it with the dashboard's JavaScript (tests/test_overlay_crosscheck.py)
#include <stdio.h>
#include "board_frame.h"
int main() {
  static board::Frame f; f.valid = true;
  for (int y = 0; y < board::H; y++) for (int x = 0; x < board::W; x++) f.idx[y * board::W + x] = (x * 3 + y * 5) % 8;
  const int T[4] = {-1, 7, 23, 99}, L[5] = {0, 1, 2, 3, 4}, C[5] = {-1, 0, 65, 872, 1439};
  for (int i = 0; i < 60; i++) {
    board::Overlay o; o.timerSec = T[i % 4]; o.aspect = i % 3; o.level = L[i % 5]; o.emergency = (i % 7) == 3; o.clockMin = C[(i / 2) % 5]; o.blink = i % 2;
    unsigned long long h = 1469598103934665603ULL;
    for (int y = 0; y < board::H; y++) for (int x = 0; x < board::W; x++) { uint8_t c[3]; board::pixel(f, x, y, o, c); for (int k = 0; k < 3; k++) { h ^= c[k]; h *= 1099511628211ULL; } }
    printf("%d %llu\n", i, h);
  }
}
