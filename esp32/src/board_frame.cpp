#include "board_frame.h"

namespace board {
const uint8_t PALETTE[8][3] = {{0, 0, 0}, {255, 255, 255}, {32, 255, 112}, {255, 176, 0}, {255, 45, 45}, {255, 85, 255}, {63, 208, 255}, {90, 90, 90}};
static const uint8_t ASPECT_RGB[3][3] = {{255, 45, 45}, {255, 176, 0}, {32, 255, 112}};
static const uint8_t LEVEL_RGB[5][3] = {{50, 50, 50}, {32, 255, 112}, {255, 176, 0}, {255, 176, 0}, {255, 45, 45}};
static const uint8_t OFF[3] = {0, 0, 0}, MAGENTA[3] = {255, 85, 255}, WHITE[3] = {255, 255, 255};

// 5x7 glyphs, one byte per row (bit 4 = leftmost). Index 0-9 digits, 10 = '-'
static const uint8_t GLYPH[11][7] = {
    {0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E}, {0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E}, {0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F},
    {0x1E, 0x01, 0x01, 0x0E, 0x01, 0x01, 0x1E}, {0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02}, {0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E},
    {0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E}, {0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08}, {0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E},
    {0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C}, {0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00}};

bool unpack(const uint8_t* packed, size_t n, Frame& f) {
  if (n != (size_t)W * H / 2) return false;
  for (size_t i = 0; i < n; i++) { f.idx[2 * i] = packed[i] >> 4; f.idx[2 * i + 1] = packed[i] & 0x0F; }
  f.valid = true;
  return true;
}

bool sameOverlay(const Overlay& a, const Overlay& b) {
  return a.timerSec == b.timerSec && a.aspect == b.aspect && a.level == b.level && a.emergency == b.emergency && a.clockMin == b.clockMin && a.blink == b.blink;
}

static inline bool glyphOn(int g, int col, int row) { return (GLYPH[g][row] >> (4 - col)) & 1; }

void pixel(const Frame& f, int x, int y, const Overlay& o, uint8_t rgb[3]) {
  const int tx = W - TIMER_W, oy = H > 64 ? (H - 64) / 2 : 0;
  const uint8_t* c = PALETTE[f.valid ? (f.idx[y * W + x] & 7) : 0];
  const uint8_t* asp = ASPECT_RGB[o.aspect > 2 ? 0 : o.aspect];
  if (x >= tx + 2 && x < W - 4 && y >= oy + 2 && y < oy + 6) c = asp;                       // lamp bar
  // countdown: 5x7 digits scaled x3
  int digits[2], n = 0, t = o.timerSec;
  if (t < 0) { digits[0] = digits[1] = 10; n = 2; }
  else { if (t > 99) t = 99; if (t >= 10) digits[n++] = t / 10; digits[n++] = t % 10; }
  const int s = 3, tw = n * 5 * s + (n - 1) * s, x0 = tx + (TIMER_W - tw) / 2, y0 = oy + 9;
  if (x >= x0 && y >= y0 && y < y0 + 7 * s) {
    int rx = x - x0, d = rx / (6 * s), col = (rx % (6 * s)) / s;
    if (d < n && (rx % (6 * s)) < 5 * s && glyphOn(digits[d], col, (y - y0) / s)) c = asp;
  }
  // junction level meter: 4 bars 7 LEDs wide
  if (y >= oy + 37 && y < oy + 43 && x >= tx + 2 && x < tx + 2 + 31 && ((x - tx - 2) % 8) < 7) {
    int k = (x - tx - 2) / 8, lit = o.emergency ? (o.blink ? 4 : 0) : o.level;
    c = k < lit ? (o.emergency ? MAGENTA : LEVEL_RGB[o.level > 4 ? 4 : o.level]) : OFF;
  }
  // clock HH:MM, 5x7 digits, colon in column 12
  const int cy = oy + 50, cx = tx + 5;
  if (y >= cy && y < cy + 7 && x >= cx && x < cx + 25) {
    int d[4] = {10, 10, 10, 10};
    if (o.clockMin >= 0) { int h = (o.clockMin / 60) % 24, m = o.clockMin % 60; d[0] = h / 10; d[1] = h % 10; d[2] = m / 10; d[3] = m % 10; }
    int rx = x - cx, row = y - cy;
    static const int POS[4] = {0, 6, 14, 20};
    for (int i = 0; i < 4; i++) if (rx >= POS[i] && rx < POS[i] + 5 && glyphOn(d[i], rx - POS[i], row)) c = WHITE;
    if (rx == 12 && (row == 2 || row == 4)) c = WHITE;
  }
  rgb[0] = c[0]; rgb[1] = c[1]; rgb[2] = c[2];
}
}  // namespace board
