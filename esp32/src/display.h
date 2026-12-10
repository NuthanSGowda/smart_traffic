#pragma once
#include "board_frame.h"

class Display {
 public:
  virtual ~Display() {}
  virtual void begin() = 0;
  // Called every loop() iteration, with no delay before/after it. Override only if the panel needs continuous
  // manual scanning (e.g. bit-banged HUB12); HUB75 (DMA-driven) and the serial stub do not need this.
  virtual void pump() {}
  // Called often; implementations redraw only when the frame version or the overlay changed.
  virtual void update(const board::Frame& f, uint32_t frameVersion, const board::Overlay& o) = 0;
};

Display* makeDisplay();   // display_serial.cpp (default) or display_hub75.cpp (-DUSE_HUB75)
