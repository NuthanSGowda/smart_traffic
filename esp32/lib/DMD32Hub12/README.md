# DMD32Hub12 goes here

`display_hub12.cpp` (in `../src/`) drives the panel through this library exactly the way your working test sketch did:
`dmd.setBrightness(180)`, `dmd.clearScreen(true)`, `dmd.writePixel(x, y, GRAPHICS_NORMAL, on)`, `dmd.scanDisplayBySPI()`.

It is not on the PlatformIO/Arduino library registry, so PlatformIO cannot fetch it automatically. Copy the library
files your test sketch used into this folder, so the layout looks like:

```
esp32/lib/DMD32Hub12/
    DMD32Hub12.h
    DMD32Hub12.cpp
    fonts/
        SystemFont5x7.h
```

(exact file names may differ slightly — copy whatever your sketch's `lib/DMD32Hub12/` or `libraries/DMD32Hub12/`
folder contains). PlatformIO automatically compiles anything placed under `esp32/lib/<name>/` and makes its headers
available to `#include`, the same way your test sketch's `lib/` folder did in Arduino IDE / PlatformIO.

The panel-chaining logic itself (`logicalPixel()`, the physical panel mapping for your 3x4 wiring) is **not** in this
library — it now lives directly in `display_hub12.cpp`, copied unchanged from your working sketch.
