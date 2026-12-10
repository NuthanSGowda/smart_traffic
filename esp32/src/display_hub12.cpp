// Single-colour (yellow) HUB12 P10 panels, 3 columns x 4 rows (96x64 LEDs), via the DMD32Hub12 library.
// This is the driver for the 12-panel board wired as in your working test sketch. `logicalPixel()` below is your
// panel-chaining map (physical wiring order, per-panel 180-degree rotation) copied over UNCHANGED from that sketch
// (do not edit it unless the physical wiring changes) - everything else just feeds it pixels from the server's frame.
//
// >>> NOT COMPILED OR RUN BY THE AUTHOR <<< (no DMD32Hub12 toolchain available here). It mirrors your working sketch's
// calls (dmd.setBrightness, dmd.clearScreen, dmd.writePixel, dmd.scanDisplayBySPI) exactly, but re-check after building.
//
// DMD32Hub12 (DMD32Hub12.h/.cpp, fonts/SystemFont5x7.h) is not a public PlatformIO library: copy the working copy from
// your test sketch's lib/ folder into esp32/lib/DMD32Hub12/ (see esp32/lib/DMD32Hub12/README.md).
//
// scanDisplayBySPI() must run CONSTANTLY to keep the rows multiplexed - unlike HUB75 there is no DMA doing this in the
// background. main.cpp calls Display::pump() every loop() iteration with no delay for exactly this reason.
#ifdef USE_HUB12
#include <Arduino.h>
#include <DMD32Hub12.h>
#include "display.h"

#define PANELS_WIDE BOARD_COLS
#define PANELS_HIGH BOARD_ROWS

DMD dmd(PANELS_WIDE, PANELS_HIGH);

// ============================================================================================
// LOGICAL PIXEL -> PHYSICAL PIXEL
//
// THIS IS YOUR WORKING MAPPING. DO NOT CHANGE IT.
//
// Physical:            Data chain:
//   P1   P2   P3          P1 -> P2 -> P3
//   P4   P5   P6                       |  v
//   P7   P8   P9          P6 <- P5 <- P4
//   P10  P11  P12                      |  v
//                          P7 -> P8 -> P9
//                                      |  v
//                         P12 <- P11 <- P10
// Virtual: 96 x 64
// ============================================================================================
static void logicalPixel(int x, int y, bool pixelOn) {
  if (x < 0 || x >= board::W || y < 0 || y >= board::H) return;

  int logicalRow = y / 16;
  int logicalCol = x / 32;
  int localX = x % 32;
  int localY = y % 16;
  int serialPanel;

  if (logicalRow == 0) {              // row 1: logical 1 2 3 -> serial 11 10 9, rotated 180
    serialPanel = 11 - logicalCol;
    localX = 31 - localX;
    localY = 15 - localY;
  } else if (logicalRow == 1) {       // row 2: logical 4 5 6 -> serial 6 7 8, normal
    serialPanel = 6 + logicalCol;
  } else if (logicalRow == 2) {       // row 3: logical 7 8 9 -> serial 5 4 3, rotated 180
    serialPanel = 5 - logicalCol;
    localX = 31 - localX;
    localY = 15 - localY;
  } else {                             // row 4: logical 10 11 12 -> serial 0 1 2, normal
    serialPanel = logicalCol;
  }

  int serialColumn = serialPanel % PANELS_WIDE;
  int serialRow = serialPanel / PANELS_WIDE;
  int physicalX = serialColumn * 32 + localX;
  int physicalY = serialRow * 16 + localY;
  dmd.writePixel(physicalX, physicalY, GRAPHICS_NORMAL, pixelOn);
}

class Hub12Display : public Display {
  uint32_t lastVer_ = 0xFFFFFFFF;
  board::Overlay last_;
  bool first_ = true;

 public:
  void begin() override {
    dmd.setBrightness(180);
    dmd.clearScreen(true);
    Serial.printf("[display] HUB12 single-colour panel, %dx%d LEDs (%d x %d panels)\n", board::W, board::H, PANELS_WIDE, PANELS_HIGH);
  }

  // Must be called every loop() iteration with no delay: this is the row-scan multiplexing, not a content update.
  void pump() override { dmd.scanDisplayBySPI(); }

  void update(const board::Frame& f, uint32_t ver, const board::Overlay& o) override {
    if (!first_ && ver == lastVer_ && board::sameOverlay(o, last_)) return;
    first_ = false; lastVer_ = ver; last_ = o;
    // Bulk-clear once, then set ONLY the lit pixels - matching how your test sketch actually draws (clearScreen,
    // then a few hundred "on" pixels via lines/rects). Writing all 6144 pixels individually every update, most
    // of them explicit "off" writes, is a much heavier and untested access pattern and produced a torn image.
    dmd.clearScreen(true);
    uint8_t c[3];
    for (int y = 0; y < board::H; y++)
      for (int x = 0; x < board::W; x++) {
        board::pixel(f, x, y, o, c);
        if (c[0] || c[1] || c[2]) logicalPixel(x, y, true);   // single colour: any non-black pixel is "on" (colour/hue is lost)
      }
  }
};
Display* makeDisplay() { return new Hub12Display(); }
#endif
