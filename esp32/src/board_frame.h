// Board frame = server-rendered palette bitmap + an overlay the ESP32 draws itself in the right-hand timer column
// (countdown, lamp bar, junction-level meter, clock), so those keep running even if the network drops.
// Pure C++ so it is testable on a PC. Must match routing/bitmap.py (palette, timer column) and index.html (composeOverlay).
#pragma once
#include <stddef.h>
#include <stdint.h>

#ifndef BOARD_COLS
#define BOARD_COLS 4          // panels across (32 LEDs each)
#endif
#ifndef BOARD_ROWS
#define BOARD_ROWS 4          // panels down (16 LEDs each); 4 -> 128x64, 6 -> 128x96
#endif

namespace board {
constexpr int W = BOARD_COLS * 32, H = BOARD_ROWS * 16, TIMER_W = 36;

struct Frame {
  uint8_t idx[W * H];     // palette index 0..7 per LED
  bool valid = false;
};

struct Overlay {
  int timerSec = -1;      // 0..99, -1 = "--"
  uint8_t aspect = 0;     // main road lamp: 0 red, 1 yellow, 2 green
  int level = 0;          // this junction's traffic: 0 unknown .. 4 heavy
  bool emergency = false; // flashes the meter magenta
  int clockMin = -1;      // minutes since midnight, -1 = "--:--"
  bool blink = false;     // toggles every 500 ms
};

extern const uint8_t PALETTE[8][3];

// packed = 4 bits per pixel, high nibble first, row-major (W*H/2 bytes). Returns false on a wrong size.
bool unpack(const uint8_t* packed, size_t n, Frame& f);

// RGB of LED (x, y): the frame with the overlay drawn over the timer column.
void pixel(const Frame& f, int x, int y, const Overlay& o, uint8_t rgb[3]);
bool sameOverlay(const Overlay& a, const Overlay& b);
}  // namespace board
