// Runs the dashboard's composeOverlay() from index.html under node and prints the same checksums as esp32/test/dump_pixels.cpp
// usage: node overlay_dump.js <boardHeightPx> [boardWidthPx]   (width defaults to 128, for backward compatibility)
const fs = require("fs"), path = require("path");
const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf-8");
const code = html.slice(html.indexOf("/* overlay:begin */"), html.indexOf("/* overlay:end */"));
eval(code + "; globalThis.composeOverlay = composeOverlay;");
const H = +process.argv[2], W = +(process.argv[3] || 128);
const PAL = [[0,0,0],[255,255,255],[32,255,112],[255,176,0],[255,45,45],[255,85,255],[63,208,255],[90,90,90]];
const T = [-1, 7, 23, 99], L = [0, 1, 2, 3, 4], C = [-1, 0, 65, 872, 1439];
for (let i = 0; i < 60; i++) {
  const buf = new Uint8ClampedArray(W * H * 3);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) { const c = PAL[(x * 3 + y * 5) % 8], k = (y * W + x) * 3; buf[k] = c[0]; buf[k + 1] = c[1]; buf[k + 2] = c[2]; }
  composeOverlay(buf, W, H, { timerSec: T[i % 4], aspect: i % 3, level: L[i % 5], emergency: (i % 7) === 3, clockMin: C[Math.floor(i / 2) % 5], blink: (i % 2) === 1 });
  let h = 1469598103934665603n;
  for (const b of buf) { h ^= BigInt(b); h = (h * 1099511628211n) & 0xFFFFFFFFFFFFFFFFn; }
  console.log(i, h.toString());
}
