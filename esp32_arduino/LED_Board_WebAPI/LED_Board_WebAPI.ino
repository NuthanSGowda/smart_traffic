/*
  LED_Board_WebAPI.ino
  --------------------
  ESP32 + 12 x HUB12/P10 panels
  Logical display: 96 x 64

  Keeps the logical -> physical mapping from the original sketch and adds:
    - ESP32 Wi-Fi Access Point (connect directly from a phone/laptop)
    - Optional Wi-Fi station connection
    - Browser dashboard hosted by the ESP32
    - JSON API for remote control
    - Custom scenes made from many objects
    - Built-in demo modes from the original sketch
    - Brightness / clear / status endpoints

  IMPORTANT:
    The original DMD32Hub12 driver used here is a monochrome ON/OFF
    drawing API. "color" fields are accepted by the JSON API so a
    future RGB driver can use the same payload, but this sketch does
    not create RGB output on a monochrome DMD object.

  Required libraries:
    - DMD32Hub12 (same library as your original sketch)
    - ArduinoJson 6.x or 7.x
    - ESP32 Arduino core (WiFi.h + WebServer.h)

  Default connection:
    Wi-Fi SSID: LED-BOARD
    Password:  12345678
    Dashboard: http://192.168.4.1/
*/

/*
------------------------------------------------------------------------------------------------
SMART TRAFFIC INTEGRATION NOTE (added; nothing above this note was changed)
------------------------------------------------------------------------------------------------
Everything above is your file, unmodified. The only things added anywhere in this sketch are:
  - a new "countdown" object type for the JSON scene API (a number that ticks down locally between
    updates, e.g. for a signal countdown, without needing a fresh HTTP request every second)
  - the plumbing that feature needs (a received-at timestamp, a periodic-redraw check), and one line
    in each of handleDisplay()/handleDrawing() to record when a scene was received
  - one entry added to handleCapabilities()'s object-type list
Nothing was removed, renamed, or reordered. Every insertion is marked "ADDED:" in a comment.

Your Python "main.py" traffic server can drive this board over the EXISTING /api/display endpoint -
no new endpoint was needed. See hardware/devices.py (HttpDevice) in the main project: it renders the
same board content the MQTT path uses, turns it into a bitmap_hex object plus one "countdown" object
for the timer, and POSTs that here. Set controller.protocol to "http" and controller.http_host /
http_port to this board's IP (this sketch's AP IP is 192.168.4.1 by default; enable ENABLE_STA below
and fill in STA_SSID/STA_PASSWORD if you want the board on your normal network instead - that setting
was already here, just left at its original default).

Also worth knowing, learned the hard way on this exact hardware (P10/HUB12, DMD32Hub12):
  - dmd.scanDisplayBySPI() must run every loop() iteration, every time, with nothing blocking it for
    long - your loop() already does this correctly.
  - Draw by clearing once (dmd.clearScreen(true)) then writing only the ON pixels - your code already
    does this everywhere (renderCustomScene, every demo, etc.), which is exactly right; an earlier,
    unrelated sketch of ours that instead wrote every pixel on/off individually produced a visibly
    torn/distorted image on this same hardware. Nothing needed changing here for either issue.
------------------------------------------------------------------------------------------------
*/

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <ArduinoJson.h>
#include <DMD32Hub12.h>
#include "fonts/SystemFont5x7.h"

// =====================================================
// DISPLAY CONFIG
// =====================================================

#define PANELS_WIDE     3
#define PANELS_HIGH     4
#define DISPLAY_WIDTH   96
#define DISPLAY_HEIGHT  64

DMD dmd(PANELS_WIDE, PANELS_HIGH);
WebServer server(80);

// =====================================================
// WIFI CONFIG
// =====================================================

// Direct-connect AP. This is enabled by default.
const char* AP_SSID = "LED-BOARD";
const char* AP_PASSWORD = "12345678";

// Optional router connection.
// Set ENABLE_STA to true and fill in your router credentials.
const bool ENABLE_STA = true;
const char* STA_SSID = "No Device Found";
const char* STA_PASSWORD = "1234567890(-_-)(|)";

IPAddress apIP(192, 168, 4, 1);

// =====================================================
// SCENE STATE
// =====================================================

// ArduinoJson 6 and 7 both support DynamicJsonDocument.
// 16 KB is enough for a useful scene with many objects.
DynamicJsonDocument sceneDoc(16384);

bool sceneDirty = true;
int activeMode = -1;            // -1 = custom JSON scene
uint8_t brightnessLevel = 180;

unsigned long lastSceneFrame = 0;
unsigned long lastDemoFrame = 0;
unsigned long sceneReceivedMs = 0;   // ADDED: when the current scene was received, for "countdown" objects
bool sceneHasCountdown = false;       // ADDED: recomputed in renderCustomScene() below
bool blinkState = true;

// =====================================================
// HELPER: HTTP JSON RESPONSE
// =====================================================

void addCors();

void sendJson(int code, JsonDocument& doc)
{
  addCors();
  String out;
  serializeJson(doc, out);
  server.send(code, "application/json", out);
}

void sendMessage(int code, bool ok, const char* message)
{
  DynamicJsonDocument doc(512);
  doc["ok"] = ok;
  doc["message"] = message;
  sendJson(code, doc);
}

// =====================================================
// LOGICAL PIXEL -> PHYSICAL PIXEL
//
// SAME MAPPING AS YOUR ORIGINAL SKETCH.
// DO NOT CHANGE IT.
// =====================================================

void logicalPixel(int x, int y, bool pixelOn)
{
  if (x < 0 || x >= DISPLAY_WIDTH ||
      y < 0 || y >= DISPLAY_HEIGHT)
  {
    return;
  }

  int logicalRow = y / 16;
  int logicalCol = x / 32;

  int localX = x % 32;
  int localY = y % 16;

  int serialPanel;

  if (logicalRow == 0)
  {
    serialPanel = 11 - logicalCol;
    localX = 31 - localX;
    localY = 15 - localY;
  }
  else if (logicalRow == 1)
  {
    serialPanel = 6 + logicalCol;
  }
  else if (logicalRow == 2)
  {
    serialPanel = 5 - logicalCol;
    localX = 31 - localX;
    localY = 15 - localY;
  }
  else
  {
    serialPanel = logicalCol;
  }

  int serialColumn = serialPanel % PANELS_WIDE;
  int serialRow = serialPanel / PANELS_WIDE;

  int physicalX = serialColumn * 32 + localX;
  int physicalY = serialRow * 16 + localY;

  dmd.writePixel(
    physicalX,
    physicalY,
    GRAPHICS_NORMAL,
    pixelOn
  );
}

// =====================================================
// BASIC DRAWING
// =====================================================

int clampThickness(int thickness)
{
  if (thickness < 1)
    return 1;
  if (thickness > 8)
    return 8;
  return thickness;
}

void drawLogicalPointThick(int x, int y, int thickness = 1)
{
  thickness = clampThickness(thickness);

  int start = -(thickness / 2);
  int end = start + thickness - 1;

  for (int yy = start; yy <= end; yy++)
  {
    for (int xx = start; xx <= end; xx++)
      logicalPixel(x + xx, y + yy, true);
  }
}

void drawLogicalLine(int x0, int y0, int x1, int y1, int thickness = 1)
{
  thickness = clampThickness(thickness);

  int dx = abs(x1 - x0);
  int sx = (x0 < x1) ? 1 : -1;

  int dy = -abs(y1 - y0);
  int sy = (y0 < y1) ? 1 : -1;

  int err = dx + dy;

  while (true)
  {
    drawLogicalPointThick(x0, y0, thickness);

    if (x0 == x1 && y0 == y1)
      break;

    int e2 = 2 * err;

    if (e2 >= dy)
    {
      err += dy;
      x0 += sx;
    }

    if (e2 <= dx)
    {
      err += dx;
      y0 += sy;
    }
  }
}

void drawLogicalRect(int x, int y, int width, int height, int thickness = 1)
{
  if (width <= 0 || height <= 0)
    return;

  thickness = clampThickness(thickness);

  drawLogicalLine(x, y, x + width - 1, y, thickness);
  drawLogicalLine(x, y + height - 1, x + width - 1, y + height - 1, thickness);
  drawLogicalLine(x, y, x, y + height - 1, thickness);
  drawLogicalLine(x + width - 1, y, x + width - 1, y + height - 1, thickness);
}

void fillLogicalRect(int x, int y, int width, int height)
{
  if (width <= 0 || height <= 0)
    return;

  for (int yy = y; yy < y + height; yy++)
  {
    for (int xx = x; xx < x + width; xx++)
    {
      logicalPixel(xx, yy, true);
    }
  }
}

void drawCircleThin(int cx, int cy, int radius)
{
  if (radius <= 0)
  {
    logicalPixel(cx, cy, true);
    return;
  }

  int x = radius;
  int y = 0;
  int decisionOver2 = 1 - x;

  while (y <= x)
  {
    logicalPixel(cx + x, cy + y, true);
    logicalPixel(cx + y, cy + x, true);
    logicalPixel(cx - y, cy + x, true);
    logicalPixel(cx - x, cy + y, true);
    logicalPixel(cx - x, cy - y, true);
    logicalPixel(cx - y, cy - x, true);
    logicalPixel(cx + y, cy - x, true);
    logicalPixel(cx + x, cy - y, true);

    y++;

    if (decisionOver2 <= 0)
    {
      decisionOver2 += 2 * y + 1;
    }
    else
    {
      x--;
      decisionOver2 += 2 * (y - x) + 1;
    }
  }
}

void drawCircle(int cx, int cy, int radius, int thickness = 1)
{
  thickness = clampThickness(thickness);

  if (radius <= 0)
  {
    drawLogicalPointThick(cx, cy, thickness);
    return;
  }

  for (int i = 0; i < thickness; i++)
  {
    int r = radius - i;

    if (r > 0)
      drawCircleThin(cx, cy, r);
  }
}

void fillCircle(int cx, int cy, int radius)
{
  if (radius <= 0)
  {
    logicalPixel(cx, cy, true);
    return;
  }

  for (int y = -radius; y <= radius; y++)
  {
    for (int x = -radius; x <= radius; x++)
    {
      if (x * x + y * y <= radius * radius)
      {
        logicalPixel(cx + x, cy + y, true);
      }
    }
  }
}

void drawTriangle(int x1, int y1, int x2, int y2, int x3, int y3, int thickness = 1)
{
  drawLogicalLine(x1, y1, x2, y2, thickness);
  drawLogicalLine(x2, y2, x3, y3, thickness);
  drawLogicalLine(x3, y3, x1, y1, thickness);
}

// =====================================================
// FONT / TEXT
// =====================================================

void drawLogicalCharScaled(int x, int y, char c, int scale, int thickness = 1)
{
  if (c < 32 || c > 127)
    return;

  if (scale < 1)
    scale = 1;
  if (scale > 4)
    scale = 4;

  thickness = clampThickness(thickness);

  const int FONT_DATA_START = 6;
  const int CHAR_WIDTH = 5;
  const int CHAR_HEIGHT = 7;

  int characterIndex = (c - 32) * CHAR_WIDTH;

  for (int column = 0; column < CHAR_WIDTH; column++)
  {
    uint8_t columnData =
      pgm_read_byte(
        &SystemFont5x7[
          FONT_DATA_START +
          characterIndex +
          column
        ]
      );

    for (int row = 0; row < CHAR_HEIGHT; row++)
    {
      if (columnData & (1 << row))
      {
        drawLogicalPointThick(
          x + column * scale,
          y + row * scale,
          max(1, thickness)
        );

        if (scale > 1)
        {
          fillLogicalRect(
            x + column * scale,
            y + row * scale,
            scale,
            scale
          );
        }
      }
    }
  }
}

int textWidth(const char* text, int scale = 1)
{
  if (text == nullptr)
    return 0;

  return strlen(text) * 6 * scale;
}

void drawLogicalText(int x, int y, const char* text, int scale = 1, int thickness = 1)
{
  if (text == nullptr)
    return;

  int cursorX = x;

  while (*text)
  {
    drawLogicalCharScaled(cursorX, y, *text, scale, thickness);
    cursorX += 6 * scale;
    text++;
  }
}

void drawTextAligned(
  int x,
  int y,
  const char* text,
  int scale,
  const char* align,
  int thickness = 1
)
{
  int w = textWidth(text, scale);

  if (strcmp(align, "center") == 0)
    x -= w / 2;
  else if (strcmp(align, "right") == 0)
    x -= w;

  drawLogicalText(x, y, text, scale, thickness);
}

// =====================================================
// WIDGETS
// =====================================================

void drawRightArrow(int x, int y, int length = 18, int thickness = 1)
{
  if (length < 6)
    length = 6;

  drawLogicalLine(x, y, x + length, y, thickness);
  drawLogicalLine(x + length, y, x + length - 6, y - 6, thickness);
  drawLogicalLine(x + length, y, x + length - 6, y + 6, thickness);
}

void drawLeftArrow(int x, int y, int length = 18, int thickness = 1)
{
  if (length < 6)
    length = 6;

  drawLogicalLine(x + length, y, x, y, thickness);
  drawLogicalLine(x, y, x + 6, y - 6, thickness);
  drawLogicalLine(x, y, x + 6, y + 6, thickness);
}

void drawUpArrow(int x, int y, int length = 18, int thickness = 1)
{
  if (length < 6)
    length = 6;

  drawLogicalLine(x, y + length, x, y, thickness);
  drawLogicalLine(x, y, x - 6, y + 6, thickness);
  drawLogicalLine(x, y, x + 6, y + 6, thickness);
}

void drawDownArrow(int x, int y, int length = 18, int thickness = 1)
{
  if (length < 6)
    length = 6;

  drawLogicalLine(x, y, x, y + length, thickness);
  drawLogicalLine(x, y + length, x - 6, y + length - 6, thickness);
  drawLogicalLine(x, y + length, x + 6, y + length - 6, thickness);
}

void drawTrafficSignal(int x, int y, int active, int thickness = 1)
{
  drawLogicalRect(x, y, 14, 40, thickness);

  for (int i = 0; i < 3; i++)
  {
    if (i == active)
      fillLogicalRect(x + 4, y + 3 + i * 12, 6, 8);
    else
      drawLogicalRect(x + 4, y + 3 + i * 12, 6, 8, thickness);
  }
}

void drawCar(int x, int y, int thickness = 1)
{
  drawLogicalRect(x, y, 20, 8, thickness);

  drawLogicalLine(x + 4, y, x + 7, y - 4, thickness);
  drawLogicalLine(x + 7, y - 4, x + 13, y - 4, thickness);
  drawLogicalLine(x + 13, y - 4, x + 16, y, thickness);

  drawLogicalPointThick(x + 4, y + 8, thickness);
  drawLogicalPointThick(x + 15, y + 8, thickness);
}

void drawProgressBar(int x, int y, int width, int height, int percent, int thickness = 1)
{
  if (percent < 0)
    percent = 0;
  if (percent > 100)
    percent = 100;

  drawLogicalRect(x, y, width, height, thickness);

  int insideW = max(1, width - 4);
  int insideH = max(1, height - 4);
  int filled = (insideW * percent) / 100;

  if (filled > 0)
    fillLogicalRect(x + 2, y + 2, filled, insideH);
}

void drawGauge(int cx, int cy, int radius, int percent, int thickness = 1)
{
  if (percent < 0) percent = 0;
  if (percent > 100) percent = 100;

  drawCircle(cx, cy, radius, thickness);
  drawCircle(cx, cy, radius - 4, thickness);

  int markerX = cx;
  int markerY = cy - radius + 2;

  // 9 discrete directions give a useful low-resolution gauge needle.
  switch (percent / 13)
  {
    case 0: markerX = cx - radius; markerY = cy; break;
    case 1: markerX = cx - radius + 3; markerY = cy - radius / 2; break;
    case 2: markerX = cx - radius / 2; markerY = cy - radius + 3; break;
    case 3: markerX = cx; markerY = cy - radius + 2; break;
    case 4: markerX = cx + radius / 2; markerY = cy - radius + 3; break;
    case 5: markerX = cx + radius - 3; markerY = cy - radius / 2; break;
    case 6: markerX = cx + radius; markerY = cy; break;
    case 7: markerX = cx + radius - 3; markerY = cy + radius / 2; break;
    default: markerX = cx; markerY = cy + radius - 3; break;
  }

  drawLogicalLine(cx, cy, markerX, markerY, thickness);
}

void drawBitmapRows(int x, int y, int width, JsonArray rows)
{
  if (width <= 0 || rows.isNull())
    return;

  int maxRows = min((int)rows.size(), DISPLAY_HEIGHT);

  for (int yy = 0; yy < maxRows; yy++)
  {
    uint32_t bits = rows[yy] | 0;

    for (int xx = 0; xx < width && xx < 32; xx++)
    {
      if (bits & (1UL << (width - 1 - xx)))
      {
        logicalPixel(x + xx, y + yy, true);
      }
    }
  }
}


int hexNibble(char c)
{
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

// Compact 96-bit bitmap format:
// each row is a 24-hex-character string (4 bits per character).
// This is ideal for the web drawing canvas because 64 rows are
// only about 1.5 KB plus JSON overhead.
void drawBitmapHex(int x, int y, JsonArray rows)
{
  if (rows.isNull())
    return;

  int maxRows = min((int)rows.size(), DISPLAY_HEIGHT);

  for (int yy = 0; yy < maxRows; yy++)
  {
    const char* row = rows[yy] | "";
    int rowLen = strlen(row);

    for (int nibbleIndex = 0; nibbleIndex < rowLen; nibbleIndex++)
    {
      int nibble = hexNibble(row[nibbleIndex]);
      if (nibble < 0)
        continue;

      for (int bit = 0; bit < 4; bit++)
      {
        int xx = nibbleIndex * 4 + bit;
        if (xx >= DISPLAY_WIDTH)
          break;

        if (nibble & (1 << (3 - bit)))
          logicalPixel(x + xx, y + yy, true);
      }
    }
  }
}

// =====================================================
// JSON OBJECT RENDERER
// =====================================================

void drawObject(JsonObject obj)
{
  const char* type = obj["type"] | "";

  int x = obj["x"] | 0;
  int y = obj["y"] | 0;
  int thickness = clampThickness(obj["thickness"] | 1);

  // Optional per-object display state. Current hardware is monochrome.
  // The fields are intentionally accepted for future RGB hardware.
  const char* color = obj["color"] | "on";
  (void)color;

  if (strcmp(type, "pixel") == 0)
  {
    drawLogicalPointThick(x, y, thickness);
    return;
  }

  if (strcmp(type, "pixels") == 0)
  {
    JsonArray points = obj["points"].as<JsonArray>();
    for (JsonVariant v : points)
    {
      if (!v.is<JsonArray>())
        continue;

      JsonArray p = v.as<JsonArray>();
      int px = p[0] | 0;
      int py = p[1] | 0;
      drawLogicalPointThick(px, py, thickness);
    }
    return;
  }

  if (strcmp(type, "hline") == 0)
  {
    drawLogicalLine(x, y, obj["x2"] | (DISPLAY_WIDTH - 1), y, thickness);
    return;
  }

  if (strcmp(type, "vline") == 0)
  {
    drawLogicalLine(x, y, x, obj["y2"] | (DISPLAY_HEIGHT - 1), thickness);
    return;
  }

  if (strcmp(type, "line") == 0)
  {
    drawLogicalLine(
      x,
      y,
      obj["x2"] | x,
      obj["y2"] | y,
      thickness
    );
    return;
  }

  if (strcmp(type, "rect") == 0)
  {
    int w = obj["w"] | 1;
    int h = obj["h"] | 1;

    if (obj["fill"] | false)
      fillLogicalRect(x, y, w, h);
    else
      drawLogicalRect(x, y, w, h, thickness);

    return;
  }

  if (strcmp(type, "circle") == 0)
  {
    int r = obj["r"] | 1;

    if (obj["fill"] | false)
      fillCircle(x, y, r);
    else
      drawCircle(x, y, r, thickness);

    return;
  }

  if (strcmp(type, "triangle") == 0)
  {
    drawTriangle(
      x, y,
      obj["x2"] | x,
      obj["y2"] | y,
      obj["x3"] | x,
      obj["y3"] | y,
      thickness
    );
    return;
  }

  if (strcmp(type, "label") == 0)
  {
    int w = obj["w"] | 30;
    int h = obj["h"] | 12;
    const char* text = obj["text"] | "";
    int scale = obj["scale"] | 1;

    drawLogicalRect(x, y, w, h, thickness);
    drawTextAligned(x + w / 2, y + 2, text, scale, "center", thickness);
    return;
  }

  if (strcmp(type, "text") == 0)
  {
    const char* text = obj["text"] | "";
    int scale = obj["scale"] | 1;
    const char* align = obj["align"] | "left";

    drawTextAligned(x, y, text, scale, align, thickness);
    return;
  }

  // ADDED: "countdown" - like "text", but the number counts down by itself from obj["value"], based on
  // elapsed real time since the scene was received (sceneReceivedMs). Lets a signal timer keep ticking
  // on the board without a fresh HTTP request every second.
  if (strcmp(type, "countdown") == 0)
  {
    long value = obj["value"] | 0;
    unsigned long elapsedS = (millis() - sceneReceivedMs) / 1000;
    long shown = value - (long)elapsedS;
    if (shown < 0) shown = 0;

    char buf[12];
    snprintf(buf, sizeof(buf), "%ld", shown);

    int scale = obj["scale"] | 1;
    const char* align = obj["align"] | "left";

    drawTextAligned(x, y, buf, scale, align, thickness);
    return;
  }

  if (strcmp(type, "arrow") == 0)
  {
    const char* dir = obj["dir"] | "right";
    int len = obj["length"] | 18;

    if (strcmp(dir, "left") == 0)
      drawLeftArrow(x, y, len, thickness);
    else if (strcmp(dir, "up") == 0)
      drawUpArrow(x, y, len, thickness);
    else if (strcmp(dir, "down") == 0)
      drawDownArrow(x, y, len, thickness);
    else
      drawRightArrow(x, y, len, thickness);

    return;
  }

  if (strcmp(type, "traffic_signal") == 0)
  {
    drawTrafficSignal(x, y, obj["active"] | 0, thickness);
    return;
  }

  if (strcmp(type, "car") == 0)
  {
    drawCar(x, y, thickness);
    return;
  }

  if (strcmp(type, "progress") == 0)
  {
    drawProgressBar(
      x,
      y,
      obj["w"] | 40,
      obj["h"] | 10,
      obj["value"] | 0,
      thickness
    );
    return;
  }

  if (strcmp(type, "gauge") == 0)
  {
    drawGauge(
      x,
      y,
      obj["r"] | 15,
      obj["value"] | 0,
      thickness
    );
    return;
  }

  if (strcmp(type, "crosshair") == 0)
  {
    drawLogicalLine(x - 8, y, x + 8, y, thickness);
    drawLogicalLine(x, y - 8, x, y + 8, thickness);
    drawCircle(x, y, 10, thickness);
    return;
  }

  if (strcmp(type, "grid") == 0)
  {
    int cell = obj["cell"] | 8;

    if (cell < 1)
      cell = 1;

    for (int gx = 0; gx < DISPLAY_WIDTH; gx += cell)
      drawLogicalLine(gx, 0, gx, DISPLAY_HEIGHT - 1, thickness);

    for (int gy = 0; gy < DISPLAY_HEIGHT; gy += cell)
      drawLogicalLine(0, gy, DISPLAY_WIDTH - 1, gy, thickness);

    return;
  }

  if (strcmp(type, "border") == 0)
  {
    drawLogicalRect(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, thickness);
    return;
  }

  if (strcmp(type, "bitmap") == 0)
  {
    int w = obj["w"] | 0;
    JsonArray rows = obj["rows"].as<JsonArray>();
    drawBitmapRows(x, y, w, rows);
    return;
  }

  if (strcmp(type, "bitmap_hex") == 0)
  {
    JsonArray rows = obj["rows"].as<JsonArray>();
    drawBitmapHex(x, y, rows);
    return;
  }
}

// =====================================================
// CUSTOM SCENE
// =====================================================

void renderCustomScene(bool force = false)
{
  unsigned long now = millis();

  const char* effect = sceneDoc["effect"] | "none";
  int period = sceneDoc["periodMs"] | 500;

  // ADDED: does the current scene contain a "countdown" object? Only re-scanned when a scene has just
  // been accepted (sceneDirty / force) - loop() calls this function on every iteration, so scanning
  // the object list unconditionally here would add cost to every pass for large scenes.
  if (force || sceneDirty)
  {
    sceneHasCountdown = false;
    if (sceneDoc["objects"].is<JsonArray>())
    {
      for (JsonObject obj : sceneDoc["objects"].as<JsonArray>())
      {
        const char* t = obj["type"] | "";
        if (strcmp(t, "countdown") == 0) { sceneHasCountdown = true; break; }
      }
    }
  }

  bool animate = strcmp(effect, "none") != 0;
  animate = animate || sceneHasCountdown;   // ADDED: keep redrawing so "countdown" objects visibly tick

  if (!force && !animate && !sceneDirty)
    return;

  if (animate && now - lastSceneFrame < (unsigned long)max(20, period))
    return;

  lastSceneFrame = now;

  dmd.setBrightness(sceneDoc["brightness"] | brightnessLevel);
  dmd.clearScreen(true);

  if (strcmp(effect, "blink") == 0)
  {
    blinkState = !blinkState;

    if (!blinkState)
    {
      sceneDirty = false;
      return;
    }
  }

  JsonArray objects = sceneDoc["objects"].as<JsonArray>();

  // Optional scene translation, useful for scrolling.
  int shiftX = 0;
  if (strcmp(effect, "scrollLeft") == 0)
  {
    int speed = sceneDoc["speed"] | 1;
    shiftX = -((int)(now / (unsigned long)max(1, period)) * max(1, speed)) %
             (DISPLAY_WIDTH + (sceneDoc["wrap"] | DISPLAY_WIDTH));
  }

  for (JsonVariant v : objects)
  {
    if (!v.is<JsonObject>())
      continue;

    JsonObject obj = v.as<JsonObject>();

    if (shiftX != 0)
    {
      // Only change x for object types that are positioned by x.
      // Copying is intentionally avoided to keep RAM use lower.
      int oldX = obj["x"] | 0;
      obj["x"] = oldX + shiftX;
      drawObject(obj);
      obj["x"] = oldX;
    }
    else
    {
      drawObject(obj);
    }
  }

  sceneDirty = false;
}

// =====================================================
// ORIGINAL DEMOS
// =====================================================

void drawPanelNumbers()
{
  dmd.clearScreen(true);

  drawLogicalText(2,  4, "1");
  drawLogicalText(34, 4, "2");
  drawLogicalText(66, 4, "3");

  drawLogicalText(2,  20, "4");
  drawLogicalText(34, 20, "5");
  drawLogicalText(66, 20, "6");

  drawLogicalText(2,  36, "7");
  drawLogicalText(34, 36, "8");
  drawLogicalText(66, 36, "9");

  drawLogicalText(1,  52, "10");
  drawLogicalText(33, 52, "11");
  drawLogicalText(65, 52, "12");
}

void drawGrid()
{
  drawLogicalRect(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT);

  drawLogicalLine(31, 0, 31, 63);
  drawLogicalLine(63, 0, 63, 63);

  drawLogicalLine(0, 15, 95, 15);
  drawLogicalLine(0, 31, 95, 31);
  drawLogicalLine(0, 47, 95, 47);
}

void drawCheckerboard()
{
  for (int y = 0; y < DISPLAY_HEIGHT; y++)
  {
    for (int x = 0; x < DISPLAY_WIDTH; x++)
    {
      if (((x / 4) + (y / 4)) % 2 == 0)
        logicalPixel(x, y, true);
    }
  }
}

void testGrid()
{
  dmd.clearScreen(true);
  drawGrid();
}

void testText()
{
  dmd.clearScreen(true);

  drawLogicalText(2, 2, "SMART");
  drawLogicalText(2, 18, "TRAFFIC");
  drawLogicalText(2, 34, "SYSTEM");
  drawLogicalText(2, 50, "ONLINE");
}

void testTraffic()
{
  dmd.clearScreen(true);

  drawLogicalRect(0, 0, 96, 64);

  drawLogicalText(4, 2, "HIGH TRAFFIC");
  drawLogicalText(4, 18, "NH44 AHEAD");
  drawLogicalText(4, 34, "USE ALT");
  drawLogicalText(4, 50, "ROUTE");
}

void testArrows()
{
  dmd.clearScreen(true);

  drawLogicalText(4, 3, "ROUTE");
  drawLeftArrow(10, 25);
  drawRightArrow(60, 25);
  drawLogicalText(30, 50, "GO");
}

void testTrafficSignal()
{
  dmd.clearScreen(true);

  drawLogicalText(30, 2, "SIGNAL");
  drawTrafficSignal(41, 15, 0);
}

void testChecker()
{
  dmd.clearScreen(true);
  drawCheckerboard();
}

void testGeometry()
{
  dmd.clearScreen(true);

  drawLogicalRect(10, 10, 76, 44);
  drawLogicalLine(10, 10, 86, 54);
  drawLogicalLine(86, 10, 10, 54);
}

void animateCar()
{
  static int carX = -22;

  if (millis() - lastDemoFrame < 70)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);

  drawLogicalText(30, 3, "ROAD");
  drawLogicalLine(0, 45, 95, 45);
  drawCar(carX, 36);

  carX++;

  if (carX > DISPLAY_WIDTH)
    carX = -22;
}

void animateArrow()
{
  static int arrowX = 0;

  if (millis() - lastDemoFrame < 45)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);

  drawLogicalText(28, 3, "ROUTE");
  drawRightArrow(arrowX, 32);

  arrowX += 2;

  if (arrowX > 76)
    arrowX = 0;
}

void animateBounce()
{
  static int x = 0;
  static int dx = 1;

  const char* message = "TRAFFIC";

  if (millis() - lastDemoFrame < 50)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);
  drawLogicalText(x, 28, message);

  x += dx;

  int width = textWidth(message);

  if (x <= 0 || x + width >= DISPLAY_WIDTH)
    dx = -dx;
}

void animateWarning()
{
  static bool visible = false;

  if (millis() - lastDemoFrame < 450)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);

  if (visible)
  {
    drawLogicalRect(0, 0, 96, 64);
    drawLogicalText(22, 4, "WARNING");
    drawLogicalText(30, 20, "HIGH");
    drawLogicalText(22, 36, "TRAFFIC");
  }

  visible = !visible;
}

void animateProgress()
{
  static int progress = 0;

  if (millis() - lastDemoFrame < 50)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);

  drawLogicalText(28, 5, "LOADING");
  drawLogicalRect(8, 25, 80, 14);

  int filled = map(progress, 0, 100, 0, 76);

  fillLogicalRect(10, 27, filled, 10);
  drawLogicalText(40, 47, String(progress).c_str());

  progress++;

  if (progress > 100)
    progress = 0;
}

void animateScroll()
{
  static int scrollX = DISPLAY_WIDTH + 5;

  const char* message = "SMART TRAFFIC MANAGEMENT SYSTEM";

  if (millis() - lastDemoFrame < 55)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);
  drawLogicalText(scrollX, 28, message);

  scrollX--;

  int width = textWidth(message);

  if (scrollX < -width)
    scrollX = DISPLAY_WIDTH;
}

void animateRadar()
{
  static int angle = 0;

  if (millis() - lastDemoFrame < 40)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);

  int cx = 48;
  int cy = 32;

  drawLogicalRect(20, 12, 56, 40);
  drawLogicalRect(30, 18, 36, 28);
  drawLogicalRect(40, 24, 16, 16);

  int x2 = cx;
  int y2 = cy;

  switch (angle / 45)
  {
    case 0: x2 = 88; y2 = 32; break;
    case 1: x2 = 80; y2 = 12; break;
    case 2: x2 = 48; y2 = 4; break;
    case 3: x2 = 16; y2 = 12; break;
    case 4: x2 = 8; y2 = 32; break;
    case 5: x2 = 16; y2 = 52; break;
    case 6: x2 = 48; y2 = 60; break;
    default: x2 = 80; y2 = 52; break;
  }

  drawLogicalLine(cx, cy, x2, y2);

  angle += 5;

  if (angle >= 360)
    angle = 0;
}

void animateWipe()
{
  static int wipeX = 0;

  if (millis() - lastDemoFrame < 30)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);
  drawLogicalText(20, 28, "TRAFFIC");

  for (int y = 0; y < DISPLAY_HEIGHT; y++)
  {
    for (int x = wipeX; x < DISPLAY_WIDTH; x++)
      logicalPixel(x, y, false);
  }

  wipeX += 3;

  if (wipeX > DISPLAY_WIDTH)
    wipeX = 0;
}

void animateTrafficSimulation()
{
  static int phase = 0;

  if (millis() - lastDemoFrame < 120)
    return;

  lastDemoFrame = millis();

  dmd.clearScreen(true);

  drawLogicalRect(0, 0, 96, 64);
  drawLogicalText(4, 2, "TRAFFIC");
  drawLogicalLine(4, 48, 91, 48);

  int car1 = (phase * 2) % 110 - 20;
  int car2 = (phase * 3 + 35) % 115 - 20;
  int car3 = (phase * 1 + 70) % 115 - 20;

  drawCar(car1, 38);
  drawCar(car2, 38);
  drawCar(car3, 38);

  phase++;

  if (phase > 1000)
    phase = 0;
}

void animateBrightness()
{
  static int brightness = 30;
  static int direction = 1;

  if (millis() - lastDemoFrame < 50)
    return;

  lastDemoFrame = millis();

  dmd.setBrightness(brightness);
  dmd.clearScreen(true);

  drawLogicalText(25, 28, "BRIGHT");

  brightness += direction;

  if (brightness >= 255)
  {
    brightness = 255;
    direction = -1;
  }

  if (brightness <= 20)
  {
    brightness = 20;
    direction = 1;
  }
}

void runDemo(int mode)
{
  switch (mode)
  {
    case 0: drawPanelNumbers(); delay(1); break;
    case 1: testGrid(); break;
    case 2: testText(); break;
    case 3: testTraffic(); break;
    case 4: testArrows(); break;
    case 5: testTrafficSignal(); break;
    case 6: testChecker(); break;
    case 7: testGeometry(); break;
    case 8: animateCar(); break;
    case 9: animateArrow(); break;
    case 10: animateBounce(); break;
    case 11: animateWarning(); break;
    case 12: animateProgress(); break;
    case 13: animateScroll(); break;
    case 14: animateRadar(); break;
    case 15: animateWipe(); break;
    case 16: animateTrafficSimulation(); break;
    case 17: animateBrightness(); break;
    default: break;
  }
}

// =====================================================
// WIFI / API
// =====================================================

void startWiFi()
{
  WiFi.mode(ENABLE_STA ? WIFI_AP_STA : WIFI_AP);

  if (WiFi.softAP(AP_SSID, AP_PASSWORD))
  {
    Serial.println("AP started");
    Serial.print("AP SSID: ");
    Serial.println(AP_SSID);
    Serial.print("AP IP: ");
    Serial.println(WiFi.softAPIP());
  }
  else
  {
    Serial.println("AP start FAILED");
  }

  if (ENABLE_STA)
  {
    WiFi.begin(STA_SSID, STA_PASSWORD);

    Serial.print("Connecting to router");

    unsigned long start = millis();
    while (WiFi.status() != WL_CONNECTED &&
           millis() - start < 15000)
    {
      delay(250);
      Serial.print(".");
    }

    Serial.println();

    if (WiFi.status() == WL_CONNECTED)
    {
      Serial.print("STA IP: ");
      Serial.println(WiFi.localIP());
    }
    else
    {
      Serial.println("STA connection failed; AP still available.");
    }
  }
}

// =====================================================
// WEB PAGE
// =====================================================

const char INDEX_HTML[] PROGMEM = R"HTML(
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ESP32 LED Board Control</title>
<style>
  *{box-sizing:border-box}
  :root{
    --bg:#090c10;--panel:#11161d;--panel2:#0d1218;--line:#2b3440;
    --text:#ecf1f5;--muted:#8e99a6;--accent:#2d8f5c;--warn:#8e383d;
  }
  body{margin:0;font-family:system-ui,Arial,sans-serif;background:var(--bg);color:var(--text)}
  header{padding:16px 18px;background:var(--panel);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:10}
  h1{margin:0 0 4px;font-size:21px}
  h2,h3{margin:0 0 10px}
  h3{font-size:16px}
  .sub{font-size:12px;color:var(--muted)}
  main{max-width:1200px;margin:auto;padding:16px;display:grid;gap:16px}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px}
  .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
  .two{display:grid;grid-template-columns:1.1fr .9fr;gap:16px}
  @media(max-width:900px){.two{grid-template-columns:1fr}}
  label{font-size:12px;color:var(--muted);display:block;margin-bottom:4px}
  input,select,textarea,button{font:inherit}
  input,select,textarea{width:100%;background:#090d12;color:var(--text);border:1px solid #394451;border-radius:8px;padding:8px}
  textarea{min-height:260px;resize:vertical;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px}
  button{border:1px solid #3b4653;background:#1a222c;color:var(--text);padding:8px 11px;border-radius:8px;cursor:pointer}
  button:hover{background:#222d39}
  button.primary{background:#1e6f45;border-color:#2b9660}
  button.warn{background:#6b2e30;border-color:#9c4649}
  button.active{outline:2px solid #6aa4ff;background:#27384c}
  .status{font-size:12px;padding:8px 10px;border-radius:8px;background:#090d12;border:1px solid var(--line)}
  .small{font-size:11px;color:var(--muted)}
  .pill{padding:4px 8px;border:1px solid var(--line);border-radius:999px;font-size:11px}
  #log{white-space:pre-wrap;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:11px;max-height:180px;overflow:auto;background:#090d12;padding:10px;border-radius:8px}
  .canvasWrap{overflow:auto;background:#05070a;border:1px solid var(--line);border-radius:10px;padding:10px}
  #drawCanvas{display:block;width:min(100%,768px);height:auto;image-rendering:pixelated;touch-action:none;cursor:crosshair;margin:auto}
  .toolbox{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px;margin-bottom:10px}
  .value{min-width:36px;text-align:center}
  code{background:#0a0e13;border:1px solid #27313d;padding:2px 5px;border-radius:5px}
</style>
</head>
<body>
<header>
  <h1>96 × 64 LED Board Control</h1>
  <div class="sub">ESP32 web dashboard · JSON API · custom pixel drawing · tools/widgets</div>
</header>

<main>
  <section class="card">
    <div class="row" style="justify-content:space-between">
      <div class="status" id="status">Connecting…</div>
      <div class="row">
        <span class="pill">AP: 192.168.4.1</span>
        <span class="pill">POST /api/display</span>
        <span class="pill">GET /api/capabilities</span>
      </div>
    </div>
  </section>

  <section class="card">
    <h3>Quick actions</h3>
    <div class="row">
      <button onclick="clearBoard()">Clear</button>
      <button onclick="showExample()">Example traffic board</button>
      <button onclick="showPanelMap()">Panel map</button>
      <button onclick="showDemo(3)">Demo: Traffic</button>
      <button onclick="showDemo(16)">Demo: Traffic animation</button>
      <button onclick="showDemo(14)">Demo: Radar</button>
      <button onclick="fetchCapabilities()">API capabilities</button>
    </div>
  </section>

  <section class="card">
    <h3>Custom drawing</h3>
    <div class="small" style="margin-bottom:10px">
      Draw directly on the real 96×64 logical coordinate space. Use thickness for strokes,
      undo/redo, erase, mirror/invert, and optionally import an image.
    </div>

    <div class="toolbox">
      <button data-tool="pencil" onclick="setTool('pencil')">Pencil</button>
      <button data-tool="eraser" onclick="setTool('eraser')">Eraser</button>
      <button data-tool="line" onclick="setTool('line')">Line</button>
      <button data-tool="rect" onclick="setTool('rect')">Rectangle</button>
      <button data-tool="fillrect" onclick="setTool('fillrect')">Filled rect</button>
      <button data-tool="circle" onclick="setTool('circle')">Circle</button>
      <button data-tool="fillcircle" onclick="setTool('fillcircle')">Filled circle</button>
      <button data-tool="fill" onclick="setTool('fill')">Flood fill</button>
    </div>

    <div class="grid" style="margin-bottom:10px">
      <div>
        <label>Thickness</label>
        <input id="drawThickness" type="range" min="1" max="8" value="1"
               oninput="drawThicknessValue.textContent=this.value">
        <div class="row"><span class="small">1</span><span class="pill value" id="drawThicknessValue">1</span><span class="small">8</span></div>
      </div>
      <div>
        <label>Grid</label>
        <select id="gridMode" onchange="renderCanvas()">
          <option value="on">Visible</option>
          <option value="off">Hidden</option>
        </select>
      </div>
      <div>
        <label>Drawing behavior</label>
        <select id="drawCombine">
          <option value="replace">Replace board</option>
          <option value="add">Add drawing to current JSON scene</option>
        </select>
      </div>
      <div>
        <label>Image import</label>
        <input id="imageFile" type="file" accept="image/*" onchange="importImageFile(event)">
      </div>
    </div>

    <div class="row" style="margin-bottom:10px">
      <button onclick="undoDraw()">Undo</button>
      <button onclick="redoDraw()">Redo</button>
      <button onclick="clearDrawing()">Clear drawing</button>
      <button onclick="transformDrawing('invert')">Invert</button>
      <button onclick="transformDrawing('mirrorX')">Mirror X</button>
      <button onclick="transformDrawing('mirrorY')">Mirror Y</button>
      <button onclick="downloadDrawing()">Download drawing JSON</button>
    </div>

    <div class="canvasWrap">
      <canvas id="drawCanvas" width="768" height="512"></canvas>
    </div>

    <div class="row" style="margin-top:10px">
      <button class="primary" onclick="sendDrawing()">Send drawing to board</button>
      <button onclick="addDrawingToJson()">Add drawing to JSON editor</button>
      <span class="pill" id="coordInfo">x: -, y: -</span>
    </div>
  </section>

  <section class="card">
    <h3>Add text</h3>
    <div class="grid">
      <div><label>X</label><input id="tx" type="number" value="2"></div>
      <div><label>Y</label><input id="ty" type="number" value="2"></div>
      <div><label>Scale</label><input id="ts" type="number" min="1" max="4" value="1"></div>
      <div><label>Thickness</label><input id="tth" type="number" min="1" max="8" value="1"></div>
      <div>
        <label>Alignment</label>
        <select id="ta">
          <option value="left">left</option>
          <option value="center">center</option>
          <option value="right">right</option>
        </select>
      </div>
    </div>
    <div style="margin-top:10px">
      <label>Text</label>
      <input id="tt" value="SMART TRAFFIC">
    </div>
    <div class="row" style="margin-top:10px">
      <button class="primary" onclick="sendOneText()">Send text (replace)</button>
      <button onclick="addText()">Add to current JSON</button>
      <button onclick="addTextCenter()">Center on board</button>
    </div>
  </section>

  <section class="card">
    <h3>Widgets and drawing primitives</h3>
    <div class="grid">
      <div><label>Thickness</label><input id="widgetThickness" type="number" min="1" max="8" value="1"></div>
      <div><label>Line X1</label><input id="lx1" type="number" value="5"></div>
      <div><label>Line Y1</label><input id="ly1" type="number" value="10"></div>
      <div><label>Line X2</label><input id="lx2" type="number" value="90"></div>
      <div><label>Line Y2</label><input id="ly2" type="number" value="50"></div>
    </div>
    <div class="row" style="margin-top:10px">
      <button onclick="addLine()">Add line</button>
      <button onclick="addHLine()">Add horizontal line</button>
      <button onclick="addVLine()">Add vertical line</button>
      <button onclick="addArrow()">Add arrow</button>
      <button onclick="addSignal()">Add traffic signal</button>
      <button onclick="addCar()">Add car</button>
      <button onclick="addProgress()">Add progress bar</button>
      <button onclick="addGauge()">Add gauge</button>
      <button onclick="addCrosshair()">Add crosshair</button>
      <button onclick="addLabel()">Add label box</button>
      <button onclick="addBorder()">Add border</button>
      <button onclick="addGrid()">Add grid</button>
    </div>
  </section>

  <section class="card">
    <h3>Animation / scene effects</h3>
    <div class="grid">
      <div>
        <label>Effect</label>
        <select id="effect">
          <option value="none">None</option>
          <option value="blink">Blink</option>
          <option value="scrollLeft">Scroll left</option>
        </select>
      </div>
      <div><label>Period (ms)</label><input id="periodMs" type="number" min="20" value="500"></div>
      <div><label>Scroll speed</label><input id="scrollSpeed" type="number" min="1" value="1"></div>
      <div><label>Wrap width</label><input id="wrapWidth" type="number" min="96" value="96"></div>
    </div>
    <p class="small">These fields are sent as scene-level values together with your object list.</p>
  </section>

  <section class="card">
    <h3>JSON scene</h3>
    <div class="small" style="margin-bottom:8px">
      Objects render in array order. Coordinates are 0..95 horizontally and 0..63 vertically.
      Most geometric objects accept <code>"thickness":1..8</code>.
    </div>
    <textarea id="json"></textarea>
    <div class="row" style="margin-top:10px">
      <button class="primary" onclick="sendJson()">Send JSON to board</button>
      <button onclick="formatJson()">Format</button>
      <button onclick="loadState()">Reload board scene</button>
      <button onclick="downloadScene()">Download scene</button>
      <label style="display:inline-flex;align-items:center;gap:6px;margin:0 0 0 4px">
        <input id="applyEffect" type="checkbox" checked style="width:auto">
        use effect controls
      </label>
      <button class="warn" onclick="clearBoard()">Clear board</button>
    </div>
  </section>

  <section class="card">
    <h3>Brightness</h3>
    <div class="row">
      <input id="brightness" type="range" min="0" max="255" value="180"
             oninput="brightnessValue.textContent=this.value">
      <span class="pill" id="brightnessValue">180</span>
      <button onclick="setBrightness()">Apply</button>
    </div>
  </section>

  <section class="card">
    <h3>Useful API examples</h3>
    <textarea id="apiExample" readonly>{
  "clear": true,
  "brightness": 180,
  "objects": [
    {"type":"text","x":3,"y":2,"text":"TRAFFIC","thickness":1},
    {"type":"line","x":4,"y":15,"x2":90,"y2":15,"thickness":2},
    {"type":"rect","x":5,"y":20,"w":40,"h":18,"thickness":2},
    {"type":"circle","x":72,"y":28,"r":12,"thickness":3},
    {"type":"arrow","x":10,"y":52,"dir":"right","length":25,"thickness":2}
  ]
}</textarea>
  </section>

  <section class="card">
    <h3>Response / status</h3>
    <div id="log">Ready.</div>
  </section>
</main>

<script>
const W=96,H=64;
const canvas=document.getElementById('drawCanvas');
const ctx=canvas.getContext('2d');
let board=new Uint8Array(W*H);
let history=[], historyIndex=-1;
let tool='pencil';
let drawing=false;
let startCell=null;
let previewSnapshot=null;

function idx(x,y){return y*W+x}
function inside(x,y){return x>=0&&x<W&&y>=0&&y<H}
function setCell(x,y,on=true){
  if(!inside(x,y))return;
  board[idx(x,y)]=on?1:0;
}
function getCell(x,y){return inside(x,y)?board[idx(x,y)]===1:false}

function pushHistory(){
  history=history.slice(0,historyIndex+1);
  history.push(board.slice());
  if(history.length>60)history.shift();
  historyIndex=history.length-1;
}
function undoDraw(){
  if(historyIndex<=0)return;
  historyIndex--;
  board=history[historyIndex].slice();
  renderCanvas();
}
function redoDraw(){
  if(historyIndex>=history.length-1)return;
  historyIndex++;
  board=history[historyIndex].slice();
  renderCanvas();
}
function clearDrawing(){
  board.fill(0);
  pushHistory();
  renderCanvas();
}
function transformDrawing(mode){
  const out=new Uint8Array(W*H);
  for(let y=0;y<H;y++)for(let x=0;x<W;x++){
    let nx=x,ny=y;
    if(mode==='mirrorX')nx=W-1-x;
    if(mode==='mirrorY')ny=H-1-y;
    out[idx(nx,ny)]=board[idx(x,y)];
  }
  if(mode==='invert'){
    for(let i=0;i<board.length;i++)out[i]=board[i]?0:1;
  }
  board=out;
  pushHistory();
  renderCanvas();
}
function setTool(t){
  tool=t;
  document.querySelectorAll('[data-tool]').forEach(b=>b.classList.toggle('active',b.dataset.tool===tool));
}
function cellFromEvent(e){
  const r=canvas.getBoundingClientRect();
  let x=Math.floor((e.clientX-r.left)/r.width*W);
  let y=Math.floor((e.clientY-r.top)/r.height*H);
  x=Math.max(0,Math.min(W-1,x));
  y=Math.max(0,Math.min(H-1,y));
  return {x,y};
}
function thickPoint(x,y,on=true,t=1){
  t=Math.max(1,Math.min(8,t|0));
  const a=Math.floor((t-1)/2),b=Math.ceil((t-1)/2);
  for(let yy=y-a;yy<=y+b;yy++)for(let xx=x-a;xx<=x+b;xx++)setCell(xx,yy,on);
}
function lineCells(x0,y0,x1,y1,fn){
  let dx=Math.abs(x1-x0),sx=x0<x1?1:-1;
  let dy=-Math.abs(y1-y0),sy=y0<y1?1:-1;
  let err=dx+dy;
  while(true){
    fn(x0,y0);
    if(x0===x1&&y0===y1)break;
    let e2=2*err;
    if(e2>=dy){err+=dy;x0+=sx}
    if(e2<=dx){err+=dx;y0+=sy}
  }
}
function applyLine(x0,y0,x1,y1,on=true){
  const t=Number(document.getElementById('drawThickness').value)||1;
  lineCells(x0,y0,x1,y1,(x,y)=>thickPoint(x,y,on,t));
}
function rectCells(x0,y0,x1,y1,fill=false){
  const t=Number(document.getElementById('drawThickness').value)||1;
  const xa=Math.min(x0,x1),xb=Math.max(x0,x1),ya=Math.min(y0,y1),yb=Math.max(y0,y1);
  if(fill){
    for(let y=ya;y<=yb;y++)for(let x=xa;x<=xb;x++)setCell(x,y,true);
  }else{
    applyLine(xa,ya,xb,ya,true);applyLine(xa,yb,xb,yb,true);
    applyLine(xa,ya,xa,yb,true);applyLine(xb,ya,xb,yb,true);
  }
}
function circleCells(cx,cy,x2,y2,fill=false){
  const r=Math.max(1,Math.round(Math.hypot(x2-cx,y2-cy)));
  const t=Number(document.getElementById('drawThickness').value)||1;
  if(fill){
    for(let y=-r;y<=r;y++)for(let x=-r;x<=r;x++){
      if(x*x+y*y<=r*r)setCell(cx+x,cy+y,true);
    }
  }else{
    // Midpoint-circle points with thickness.
    let x=r,y=0,err=1-r;
    while(x>=y){
      [[x,y],[y,x],[-y,x],[-x,y],[-x,-y],[-y,-x],[y,-x],[x,-y]]
      .forEach(([dx,dy])=>thickPoint(cx+dx,cy+dy,true,t));
      y++;
      if(err<0)err+=2*y+1;
      else{x--;err+=2*(y-x)+1}
    }
  }
}
function floodFill(x,y){
  const target=getCell(x,y);
  if(target)return;
  const q=[[x,y]],seen=new Uint8Array(W*H);
  while(q.length){
    const [cx,cy]=q.pop();
    if(!inside(cx,cy)||seen[idx(cx,cy)]||getCell(cx,cy)!==target)continue;
    seen[idx(cx,cy)]=1;setCell(cx,cy,true);
    q.push([cx+1,cy],[cx-1,cy],[cx,cy+1],[cx,cy-1]);
  }
}
function drawToolAt(x,y){
  if(tool==='pencil')thickPoint(x,y,true,Number(drawThickness.value)||1);
  else if(tool==='eraser')thickPoint(x,y,false,Number(drawThickness.value)||1);
}
function renderCanvas(tempBoard=null){
  const data=tempBoard||board;
  const cw=canvas.width/W,ch=canvas.height/H;
  ctx.clearRect(0,0,canvas.width,canvas.height);
  ctx.fillStyle='#030507';ctx.fillRect(0,0,canvas.width,canvas.height);
  ctx.fillStyle='#00ff66';
  for(let y=0;y<H;y++)for(let x=0;x<W;x++){
    if(data[idx(x,y)])ctx.fillRect(x*cw,y*ch,cw,ch);
  }
  if(document.getElementById('gridMode').value==='on'){
    ctx.strokeStyle='rgba(120,140,160,.20)';
    ctx.lineWidth=1;
    for(let x=0;x<=W;x++){ctx.beginPath();ctx.moveTo(x*cw+.5,0);ctx.lineTo(x*cw+.5,canvas.height);ctx.stroke()}
    for(let y=0;y<=H;y++){ctx.beginPath();ctx.moveTo(0,y*ch+.5);ctx.lineTo(canvas.width,y*ch+.5);ctx.stroke()}
  }
}
function canvasDown(e){
  e.preventDefault();
  const p=cellFromEvent(e);
  drawing=true;startCell=p;previewSnapshot=board.slice();
  if(tool==='fill'){floodFill(p.x,p.y);renderCanvas()}
  else {drawToolAt(p.x,p.y);renderCanvas()}
}
function canvasMove(e){
  if(!drawing)return;
  e.preventDefault();
  const p=cellFromEvent(e);
  document.getElementById('coordInfo').textContent=`x: ${p.x}, y: ${p.y}`;
  if(tool==='pencil'||tool==='eraser'){
    drawToolAt(p.x,p.y);renderCanvas();
  }else{
    board=previewSnapshot.slice();
    if(tool==='line')applyLine(startCell.x,startCell.y,p.x,p.y,true);
    if(tool==='rect')rectCells(startCell.x,startCell.y,p.x,p.y,false);
    if(tool==='fillrect')rectCells(startCell.x,startCell.y,p.x,p.y,true);
    if(tool==='circle')circleCells(startCell.x,startCell.y,p.x,p.y,false);
    if(tool==='fillcircle')circleCells(startCell.x,startCell.y,p.x,p.y,true);
    renderCanvas();
  }
}
function canvasUp(e){
  if(!drawing)return;
  drawing=false;
  if(tool!=='fill' && previewSnapshot)board=board.slice();
  pushHistory();
  previewSnapshot=null;
  renderCanvas();
}
canvas.addEventListener('pointerdown',canvasDown);
canvas.addEventListener('pointermove',canvasMove);
window.addEventListener('pointerup',canvasUp);
canvas.addEventListener('pointerleave',()=>{});
canvas.addEventListener('pointermove',e=>{
  const p=cellFromEvent(e);
  document.getElementById('coordInfo').textContent=`x: ${p.x}, y: ${p.y}`;
});

function boardToHexRows(){
  const rows=[];
  for(let y=0;y<H;y++){
    let out='';
    for(let n=0;n<24;n++){
      let v=0;
      for(let b=0;b<4;b++){
        const x=n*4+b;
        if(board[idx(x,y)])v|=(1<<(3-b));
      }
      out += v.toString(16);
    }
    rows.push(out);
  }
  return rows;
}
function drawingObject(){
  return {type:'bitmap_hex',x:0,y:0,rows:boardToHexRows()};
}
function currentSceneFromEditor(){
  try{
    return JSON.parse(document.getElementById('json').value||'{"clear":true,"objects":[]}');
  }catch(e){return {clear:true,objects:[]}}
}
function addDrawingToJson(){
  const sc=currentSceneFromEditor();
  if(!Array.isArray(sc.objects))sc.objects=[];
  sc.objects.push(drawingObject());
  document.getElementById('json').value=JSON.stringify(sc,null,2);
  document.getElementById('log').textContent='Drawing added to JSON editor.';
}
function sendDrawing(){
  let sc;
  const mode=document.getElementById('drawCombine').value;
  if(mode==='add'){
    sc=currentSceneFromEditor();
    if(!Array.isArray(sc.objects))sc.objects=[];
    sc.objects.push(drawingObject());
  }else{
    sc={clear:true,brightness:Number(brightness.value),objects:[drawingObject()]};
  }
  setScene(sc);
  return postJson('/api/display',sc);
}
function downloadDrawing(){
  const sc={clear:true,brightness:Number(brightness.value),objects:[drawingObject()]};
  downloadText(JSON.stringify(sc,null,2),'led-drawing.json','application/json');
}
async function importImageFile(event){
  const file=event.target.files&&event.target.files[0];
  if(!file)return;
  const img=new Image();
  img.onload=()=>{
    const off=document.createElement('canvas');off.width=W;off.height=H;
    const oc=off.getContext('2d');
    oc.fillStyle='#fff';oc.fillRect(0,0,W,H);
    const scale=Math.min(W/img.width,H/img.height);
    const dw=Math.max(1,Math.round(img.width*scale)),dh=Math.max(1,Math.round(img.height*scale));
    const dx=Math.floor((W-dw)/2),dy=Math.floor((H-dh)/2);
    oc.drawImage(img,dx,dy,dw,dh);
    const d=oc.getImageData(0,0,W,H).data;
    for(let y=0;y<H;y++)for(let x=0;x<W;x++){
      const i=(y*W+x)*4;
      const lum=.299*d[i]+.587*d[i+1]+.114*d[i+2];
      board[idx(x,y)]=lum<160?1:0;
    }
    pushHistory();renderCanvas();
    document.getElementById('log').textContent='Image converted to 1-bit 96×64 drawing.';
  };
  img.src=URL.createObjectURL(file);
}

function setScene(obj){
  scene=obj;
  document.getElementById('json').value=JSON.stringify(scene,null,2);
}
let scene={clear:true,brightness:180,objects:[]};

function addObject(obj){
  scene=currentSceneFromEditor();
  if(!Array.isArray(scene.objects))scene.objects=[];
  scene.objects.push(obj);
  applyEffectControls(scene);
  document.getElementById('json').value=JSON.stringify(scene,null,2);
}
function applyEffectControls(obj){
  if(!document.getElementById('applyEffect').checked)return;
  obj.effect=document.getElementById('effect').value;
  obj.periodMs=Math.max(20,Number(document.getElementById('periodMs').value)||500);
  obj.speed=Math.max(1,Number(document.getElementById('scrollSpeed').value)||1);
  obj.wrap=Math.max(96,Number(document.getElementById('wrapWidth').value)||96);
}
async function api(url,options={}){
  const r=await fetch(url,options);
  const t=await r.text();
  document.getElementById('log').textContent=t;
  return t;
}
function postJson(url,obj){
  return api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)});
}
async function loadState(){
  const t=await api('/api/state');
  try{scene=JSON.parse(t);document.getElementById('json').value=JSON.stringify(scene,null,2)}catch(e){}
}
async function refresh(){
  try{
    const t=await fetch('/api/state').then(r=>r.text());
    const st=JSON.parse(t);
    document.getElementById('status').textContent=
      `Board ${st.width}×${st.height} · AP ${st.ap_ip} · brightness ${st.brightness} · mode ${st.mode}`;
    document.getElementById('json').value=JSON.stringify(st,null,2);
    scene=st;
  }catch(e){
    document.getElementById('status').textContent='Connection error';
  }
}
function formatJson(){
  try{
    const obj=JSON.parse(document.getElementById('json').value);
    document.getElementById('json').value=JSON.stringify(obj,null,2);
  }catch(e){document.getElementById('log').textContent='Invalid JSON: '+e}
}
function sendJson(){
  try{
    const obj=JSON.parse(document.getElementById('json').value);
    applyEffectControls(obj);
    document.getElementById('json').value=JSON.stringify(obj,null,2);
    return postJson('/api/display',obj);
  }catch(e){document.getElementById('log').textContent='Invalid JSON: '+e}
}
function clearBoard(){
  setScene({clear:true,objects:[]});
  return postJson('/api/clear',{});
}
function setBrightness(){
  return postJson('/api/brightness',{brightness:Number(brightness.value)});
}
function sendOneText(){
  const obj={clear:true,brightness:Number(brightness.value),objects:[{
    type:'text',x:Number(tx.value),y:Number(ty.value),scale:Number(ts.value),
    thickness:Number(tth.value),align:ta.value,text:tt.value
  }]};
  setScene(obj);return postJson('/api/display',obj);
}
function addText(){
  addObject({type:'text',x:Number(tx.value),y:Number(ty.value),scale:Number(ts.value),
             thickness:Number(tth.value),align:ta.value,text:tt.value});
}
function addTextCenter(){
  tx.value=48;ta.value='center';ty.value=2;
  addText();
}
function addLine(){
  addObject({type:'line',x:Number(lx1.value),y:Number(ly1.value),x2:Number(lx2.value),y2:Number(ly2.value),
             thickness:Number(widgetThickness.value)});
}
function addHLine(){
  addObject({type:'hline',x:0,y:32,x2:95,thickness:Number(widgetThickness.value)});
}
function addVLine(){
  addObject({type:'vline',x:48,y:0,y2:63,thickness:Number(widgetThickness.value)});
}
function addArrow(){
  addObject({type:'arrow',x:10,y:32,dir:'right',length:22,thickness:Number(widgetThickness.value)});
}
function addSignal(){
  addObject({type:'traffic_signal',x:40,y:12,active:0,thickness:Number(widgetThickness.value)});
}
function addCar(){
  addObject({type:'car',x:20,y:40,thickness:Number(widgetThickness.value)});
}
function addProgress(){
  addObject({type:'progress',x:12,y:48,w:72,h:10,value:65,thickness:Number(widgetThickness.value)});
}
function addGauge(){
  addObject({type:'gauge',x:48,y:31,r:18,value:70,thickness:Number(widgetThickness.value)});
}
function addCrosshair(){
  addObject({type:'crosshair',x:48,y:32,thickness:Number(widgetThickness.value)});
}
function addLabel(){
  addObject({type:'label',x:5,y:5,w:40,h:14,text:'CLEAR',scale:1,thickness:Number(widgetThickness.value)});
}
function addBorder(){
  addObject({type:'border',thickness:Number(widgetThickness.value)});
}
function addGrid(){
  addObject({type:'grid',cell:8,thickness:Number(widgetThickness.value)});
}
function showDemo(mode){return postJson('/api/mode',{mode:mode})}
function showPanelMap(){
  const objects=[];
  for(let row=0;row<4;row++)for(let col=0;col<3;col++)
    objects.push({type:'text',x:col*32+2,y:row*16+4,text:String(row*3+col+1)});
  setScene({clear:true,brightness:Number(brightness.value),objects});
  return postJson('/api/display',scene);
}
function showExample(){
  const objects=[
    {type:'border',thickness:1},
    {type:'text',x:3,y:2,text:'TRAFFIC',thickness:1},
    {type:'arrow',x:4,y:13,dir:'right',length:18,thickness:2},
    {type:'text',x:27,y:11,text:'CLEAR',thickness:1},
    {type:'rect',x:60,y:2,w:32,h:5,fill:true},
    {type:'traffic_signal',x:70,y:12,active:1,thickness:1},
    {type:'arrow',x:4,y:34,dir:'right',length:14,thickness:2},
    {type:'text',x:23,y:31,text:'SLOW',thickness:1},
    {type:'progress',x:61,y:34,w:31,h:10,value:72,thickness:1},
    {type:'text',x:3,y:50,text:'CLEAR',thickness:1},
    {type:'text',x:66,y:50,text:'18:18',thickness:1}
  ];
  const obj={clear:true,brightness:Number(brightness.value),objects};
  setScene(obj);return postJson('/api/display',obj);
}
function fetchCapabilities(){return api('/api/capabilities')}
function downloadText(text,name,type){
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([text],{type}));
  a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
function downloadScene(){
  try{const obj=JSON.parse(document.getElementById('json').value);downloadText(JSON.stringify(obj,null,2),'led-scene.json','application/json')}
  catch(e){document.getElementById('log').textContent='Invalid JSON: '+e}
}

setTool('pencil');
board.fill(0);
pushHistory();
renderCanvas();
refresh();
</script>
</body>
</html>
)HTML";

// =====================================================
// HTTP ROUTES
// =====================================================

void addCors()
{
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.sendHeader("Access-Control-Allow-Methods", "GET,POST,OPTIONS");
  server.sendHeader("Access-Control-Allow-Headers", "Content-Type");
}


void handleCapabilities()
{
  DynamicJsonDocument caps(4096);

  caps["ok"] = true;
  caps["width"] = DISPLAY_WIDTH;
  caps["height"] = DISPLAY_HEIGHT;
  caps["coordinate_origin"] = "top-left";
  caps["thickness_min"] = 1;
  caps["thickness_max"] = 8;
  caps["bitmap_hex"] = "64 rows x up to 24 hex chars (96 bits per row)";
  caps["drawing_endpoint"] = "/api/drawing";

  JsonArray types = caps.createNestedArray("objects");
  const char* supported[] = {
    "pixel","pixels","line","hline","vline","rect","circle","triangle",
    "text","label","arrow","traffic_signal","car","progress","gauge",
    "crosshair","grid","border","bitmap","bitmap_hex","countdown"   /* ADDED */
  };

  for (const char* item : supported)
    types.add(item);

  JsonArray effects = caps.createNestedArray("effects");
  effects.add("none");
  effects.add("blink");
  effects.add("scrollLeft");

  sendJson(200, caps);
}

void handleRoot()
{
  addCors();
  server.send_P(200, "text/html", INDEX_HTML);
}

void handleState()
{
  DynamicJsonDocument state(16384);

  state["mode"] = activeMode;
  state["brightness"] = brightnessLevel;
  state["width"] = DISPLAY_WIDTH;
  state["height"] = DISPLAY_HEIGHT;
  state["ap_ip"] = WiFi.softAPIP().toString();

  if (WiFi.status() == WL_CONNECTED)
    state["sta_ip"] = WiFi.localIP().toString();
  else
    state["sta_ip"] = "";

  state["objects"] = sceneDoc["objects"];
  state["effect"] = sceneDoc["effect"] | "none";
  state["periodMs"] = sceneDoc["periodMs"] | 500;
  state["speed"] = sceneDoc["speed"] | 1;
  state["wrap"] = sceneDoc["wrap"] | DISPLAY_WIDTH;

  sendJson(200, state);
}

void handleDrawing()
{
  String body = server.arg("plain");

  if (body.length() == 0)
  {
    sendMessage(400, false, "Expected JSON with rows");
    return;
  }

  DynamicJsonDocument incoming(8192);
  DeserializationError err = deserializeJson(incoming, body);

  if (err)
  {
    DynamicJsonDocument response(512);
    response["ok"] = false;
    response["message"] = "Invalid JSON";
    response["error"] = err.c_str();
    sendJson(400, response);
    return;
  }

  JsonArray rows = incoming["rows"].as<JsonArray>();

  if (rows.isNull() || rows.size() != DISPLAY_HEIGHT)
  {
    sendMessage(400, false, "rows must contain exactly 64 hex strings");
    return;
  }

  sceneDoc.clear();
  sceneDoc["clear"] = incoming["clear"] | true;
  sceneDoc["brightness"] = incoming["brightness"] | brightnessLevel;
  JsonArray objects = sceneDoc.createNestedArray("objects");

  JsonObject bitmap = objects.createNestedObject();
  bitmap["type"] = "bitmap_hex";
  bitmap["x"] = incoming["x"] | 0;
  bitmap["y"] = incoming["y"] | 0;
  bitmap["thickness"] = 1;
  bitmap["rows"] = rows;

  brightnessLevel = sceneDoc["brightness"] | brightnessLevel;
  if (brightnessLevel > 255)
    brightnessLevel = 255;

  dmd.setBrightness(brightnessLevel);
  activeMode = -1;
  sceneDirty = true;
  lastSceneFrame = 0;
  blinkState = true;
  sceneReceivedMs = millis();   // ADDED: countdown objects measure elapsed time from here

  renderCustomScene(true);

  DynamicJsonDocument response(512);
  response["ok"] = true;
  response["message"] = "Bitmap drawing accepted";
  response["width"] = DISPLAY_WIDTH;
  response["height"] = DISPLAY_HEIGHT;
  sendJson(200, response);
}

void handleDisplay()
{
  String body = server.arg("plain");

  if (body.length() == 0)
  {
    sendMessage(400, false, "Empty JSON body");
    return;
  }

  if (body.length() > 15000)
  {
    sendMessage(413, false, "JSON payload too large");
    return;
  }

  DynamicJsonDocument incoming(16384);

  DeserializationError err = deserializeJson(incoming, body);

  if (err)
  {
    DynamicJsonDocument response(512);
    response["ok"] = false;
    response["message"] = "Invalid JSON";
    response["error"] = err.c_str();
    sendJson(400, response);
    return;
  }

  if (!incoming.is<JsonObject>())
  {
    sendMessage(400, false, "Root JSON must be an object");
    return;
  }

  sceneDoc.clear();
  sceneDoc.set(incoming);

  if (!sceneDoc["objects"].is<JsonArray>())
    sceneDoc.createNestedArray("objects");

  brightnessLevel = sceneDoc["brightness"] | brightnessLevel;
  if (brightnessLevel > 255)
    brightnessLevel = 255;

  dmd.setBrightness(brightnessLevel);

  activeMode = -1;
  sceneDirty = true;
  lastSceneFrame = 0;
  blinkState = true;
  sceneReceivedMs = millis();   // ADDED: countdown objects measure elapsed time from here

  // Draw immediately so the API request gives an instant result.
  renderCustomScene(true);

  DynamicJsonDocument response(512);
  response["ok"] = true;
  response["message"] = "Scene accepted";
  response["width"] = DISPLAY_WIDTH;
  response["height"] = DISPLAY_HEIGHT;
  response["objects"] = sceneDoc["objects"].size();
  sendJson(200, response);
}

void handleClear()
{
  dmd.clearScreen(true);

  sceneDoc.clear();
  sceneDoc["clear"] = true;
  sceneDoc["brightness"] = brightnessLevel;
  sceneDoc.createNestedArray("objects");

  activeMode = -1;
  sceneDirty = false;

  sendMessage(200, true, "Display cleared");
}

void handleBrightness()
{
  if (!server.hasArg("plain"))
  {
    sendMessage(400, false, "Expected JSON body: {\"brightness\":180}");
    return;
  }

  DynamicJsonDocument req(256);
  DeserializationError err = deserializeJson(req, server.arg("plain"));

  if (err)
  {
    sendMessage(400, false, "Invalid JSON");
    return;
  }

  int value = req["brightness"] | brightnessLevel;

  if (value < 0) value = 0;
  if (value > 255) value = 255;

  brightnessLevel = (uint8_t)value;
  dmd.setBrightness(brightnessLevel);

  DynamicJsonDocument response(256);
  response["ok"] = true;
  response["brightness"] = brightnessLevel;
  sendJson(200, response);
}

void handleMode()
{
  if (!server.hasArg("plain"))
  {
    sendMessage(400, false, "Expected JSON body: {\"mode\":3}");
    return;
  }

  DynamicJsonDocument req(256);
  DeserializationError err = deserializeJson(req, server.arg("plain"));

  if (err)
  {
    sendMessage(400, false, "Invalid JSON");
    return;
  }

  int mode = req["mode"] | -1;

  if (mode < 0 || mode > 17)
  {
    sendMessage(400, false, "Mode must be 0..17");
    return;
  }

  activeMode = mode;
  lastDemoFrame = 0;
  dmd.clearScreen(true);

  DynamicJsonDocument response(256);
  response["ok"] = true;
  response["mode"] = mode;
  sendJson(200, response);
}

void handleOptions()
{
  addCors();
  server.send(204);
}

void handleNotFound()
{
  if (server.uri().startsWith("/api/"))
  {
    sendMessage(404, false, "API endpoint not found");
    return;
  }

  server.send(404, "text/plain", "Not found");
}

void startServer()
{
  server.on("/", HTTP_GET, handleRoot);
  server.on("/api/state", HTTP_GET, handleState);
  server.on("/api/capabilities", HTTP_GET, handleCapabilities);
  server.on("/api/display", HTTP_POST, handleDisplay);
  server.on("/api/drawing", HTTP_POST, handleDrawing);
  server.on("/api/clear", HTTP_POST, handleClear);
  server.on("/api/brightness", HTTP_POST, handleBrightness);
  server.on("/api/mode", HTTP_POST, handleMode);
  server.on("/api/capabilities", HTTP_OPTIONS, handleOptions);
  server.on("/api/display", HTTP_OPTIONS, handleOptions);
  server.on("/api/drawing", HTTP_OPTIONS, handleOptions);
  server.on("/api/clear", HTTP_OPTIONS, handleOptions);
  server.on("/api/brightness", HTTP_OPTIONS, handleOptions);
  server.on("/api/mode", HTTP_OPTIONS, handleOptions);
  server.onNotFound(handleNotFound);

  server.begin();

  Serial.println("HTTP server started");
}

// =====================================================
// SETUP
// =====================================================

void setup()
{
  Serial.begin(115200);
  delay(1000);

  Serial.println();
  Serial.println("==========================================");
  Serial.println("  12 PANEL P10 WEB/API CONTROLLER");
  Serial.println("  Resolution: 96 x 64");
  Serial.println("==========================================");

  brightnessLevel = 180;
  dmd.setBrightness(brightnessLevel);
  dmd.clearScreen(true);

  sceneDoc.clear();
  sceneDoc["clear"] = true;
  sceneDoc["brightness"] = brightnessLevel;
  sceneDoc.createNestedArray("objects");

  startWiFi();
  startServer();

  Serial.println();
  Serial.println("Dashboard:");
  Serial.println("http://192.168.4.1/");
  Serial.println();
  Serial.println("API:");
  Serial.println("POST /api/display");
  Serial.println("POST /api/drawing");
  Serial.println("POST /api/clear");
  Serial.println("POST /api/brightness");
  Serial.println("POST /api/mode");
  Serial.println("GET  /api/state");
  Serial.println("GET  /api/capabilities");
  Serial.println();
}

// =====================================================
// LOOP
// =====================================================

void loop()
{
  // IMPORTANT: display scanning must remain continuous.
  dmd.scanDisplayBySPI();

  // Handle browser/API traffic.
  server.handleClient();

  // Custom scene or original demo.
  if (activeMode == -1)
  {
    renderCustomScene(false);
  }
  else
  {
    runDemo(activeMode);
  }

  delay(1);
}
