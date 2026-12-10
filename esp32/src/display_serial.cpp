// Default "display": prints a summary to the serial monitor so the rest of the firmware can be tested with no panel attached.
#ifndef USE_HUB75
#include <Arduino.h>
#include "display.h"

class SerialDisplay : public Display {
  uint32_t lastVer_ = 0xFFFFFFFF, lastPrint_ = 0; int lastTimer_ = -2;
 public:
  void begin() override { Serial.printf("[display] serial stub, board is %dx%d LEDs (build env esp32dev_hub75 for real panels)\n", board::W, board::H); }
  void update(const board::Frame& f, uint32_t ver, const board::Overlay& o) override {
    if (ver != lastVer_) {
      lastVer_ = ver; int lit = 0;
      for (int i = 0; i < board::W * board::H; i++) lit += f.idx[i] != 0;
      Serial.printf("[display] new board frame v%u, %d lit LEDs\n", (unsigned)ver, lit);
    }
    if (o.timerSec != lastTimer_ && millis() - lastPrint_ > 900) {
      lastTimer_ = o.timerSec; lastPrint_ = millis();
      Serial.printf("[display] timer %d aspect %u level %d emergency %d clock %02d:%02d\n", o.timerSec, o.aspect, o.level, o.emergency, o.clockMin / 60, o.clockMin % 60);
    }
  }
};
Display* makeDisplay() { return new SerialDisplay(); }
#endif
