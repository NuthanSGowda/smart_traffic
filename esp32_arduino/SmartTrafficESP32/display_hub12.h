#pragma once
#include "board_frame.h"

// Single-colour (yellow) HUB12 P10 panels, driven through the DMD32Hub12 library. See display_hub12.cpp.
void displayBegin();
void displayPump();     // call every loop() iteration, with nothing blocking it - this is the row-scan multiplexing
void displayUpdate(const board::Frame& f, uint32_t frameVersion, const board::Overlay& o);
