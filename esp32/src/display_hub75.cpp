// Full-colour HUB75 P10 panels, BOARD_COLS x BOARD_ROWS panels of 32x16 (default 4 x 4 = 128x64 LEDs), via mrfaptastic's ESP32 HUB75 DMA library.
//
// >>> NOT COMPILED OR RUN BY THE AUTHOR <<<   Outdoor P10 panels are usually 1/4-scan with unusual pixel mapping. Start from the
// library's own P10 / "quarter scan" example with ONE panel, get that working, then chain the rest and copy its settings here.
// Also check memory: a long chain of panels is a lot of DMA buffer for one ESP32; reduce colour depth in HUB75_I2S_CFG if begin() fails.
#ifdef USE_HUB75
#include <Arduino.h>
#include <ESP32-VirtualMatrixPanel-I2S-DMA.h>
#include "display.h"

static constexpr int PANEL_W = 32, PANEL_H = 16, COLS = BOARD_COLS, ROWS = BOARD_ROWS;

class Hub75Display : public Display {
  MatrixPanel_I2S_DMA* dma_ = nullptr;
  VirtualMatrixPanel* vp_ = nullptr;
  uint32_t lastVer_ = 0xFFFFFFFF; board::Overlay last_; bool first_ = true;
 public:
  void begin() override {
    HUB75_I2S_CFG cfg(PANEL_W, PANEL_H, COLS * ROWS);      // pin mapping: see library README / your wiring
    dma_ = new MatrixPanel_I2S_DMA(cfg);
    if (!dma_->begin()) Serial.println("[display] HUB75 DMA init failed (memory?)");
    dma_->setBrightness8(150);
    vp_ = new VirtualMatrixPanel(*dma_, ROWS, COLS, PANEL_W, PANEL_H, CHAIN_TOP_LEFT_DOWN);
    vp_->setPhysicalPanelScanRate(FOUR_SCAN_16PX_HIGH);     // P10 outdoor 1/4 scan; verify against the library example
  }
  void update(const board::Frame& f, uint32_t ver, const board::Overlay& o) override {
    if (!vp_ || (!first_ && ver == lastVer_ && board::sameOverlay(o, last_))) return;
    first_ = false; lastVer_ = ver; last_ = o;
    uint8_t c[3];
    for (int y = 0; y < board::H; y++)
      for (int x = 0; x < board::W; x++) { board::pixel(f, x, y, o, c); vp_->drawPixelRGB888(x, y, c[0], c[1], c[2]); }
  }
};
Display* makeDisplay() { return new Hub75Display(); }
#endif
