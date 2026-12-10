"""Server-side rendering of the route board into a palette bitmap (default 128x64) (what the P10 panels will show).
Why on the server: Kannada needs complex-script shaping (conjuncts, vowel signs) which ESP32 fonts can't do.
Pillow + libraqm shape the text; the ESP32 just copies pixels. The signal timer is NOT in this bitmap: the ESP32 (and the
dashboard) draw it locally in the reserved right-hand column, so it keeps counting even if the network drops.

Frame format sent over MQTT (traffic/board/{id}/frame, retained): 4 bits per pixel, row-major, two pixels per byte
(high nibble first), palette index 0..7, base64 in JSON."""
from __future__ import annotations
import base64, hashlib, io, math, os
from pathlib import Path
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont, features

PALETTE = [(0, 0, 0), (255, 255, 255), (32, 255, 112), (255, 176, 0), (255, 45, 45), (255, 85, 255), (63, 208, 255), (90, 90, 90)]
BLACK, WHITE, GREEN, AMBER, RED, MAGENTA, CYAN, GREY = range(8)
STATUS_COLOUR = {"FREE_FLOW": GREEN, "CAMERA_FAILURE": GREEN, "MODERATE": AMBER, "RUSH_HOUR": AMBER, "HEAVY": RED,
                 "INCIDENT": RED, "ROAD_BLOCK": RED, "EMERGENCY": MAGENTA}
TIMER_W, SS = 36, 4          # timer column width in LEDs; supersampling factor for smooth small text
FONTS = {
    "en": ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
           "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "kn": ["C:/Windows/Fonts/NirmalaB.ttf", "C:/Windows/Fonts/Nirmala.ttf", "C:/Windows/Fonts/Nirmala.ttc", "C:/Windows/Fonts/tunga.ttf",
           "/usr/share/fonts/truetype/noto/NotoSansKannada-Bold.ttf", "/usr/share/fonts/truetype/noto/NotoSansKannada-Regular.ttf",
           "/System/Library/Fonts/Kohinoor Kannada.ttc", "/System/Library/Fonts/Supplemental/Kannada Sangam MN.ttc"],
}


class FontError(RuntimeError):
    pass


def find_font(lang: str, override: str = "") -> str:
    for p in ([override] if override else []) + FONTS[lang]:
        if p and Path(p).exists():
            return p
    raise FontError(f"no {'Kannada' if lang == 'kn' else 'English'} font found. Set settings.font_{lang} in map.json to a .ttf path"
                    + (" (Windows: C:/Windows/Fonts/Nirmala.ttf, Linux: fonts-noto-core)" if lang == "kn" else ""))


FORCE_HB = False      # tests can force the HarfBuzz path


def _have_raqm():
    return features.check("raqm") and not FORCE_HB


def _ink_pillow(text, path, px):
    font = ImageFont.truetype(path, px * SS, layout_engine=ImageFont.Layout.RAQM if _have_raqm() else ImageFont.Layout.BASIC)
    l, t, r, b = font.getbbox(text)
    img = Image.new("L", (r - l + SS, b - t + SS), 0)
    ImageDraw.Draw(img).text((-l, -t), text, font=font, fill=255)
    return img


def _ink_harfbuzz(text, path, px):
    """Shaping without libraqm (typical on Windows): HarfBuzz lays out the glyphs, FreeType draws them."""
    try:
        import uharfbuzz as hb
        import freetype
    except ImportError:
        raise FontError("Kannada shaping needs Pillow with libraqm, or: pip install uharfbuzz freetype-py")
    hbfont = hb.Font(hb.Face(hb.Blob.from_file_path(path)))
    upem = hbfont.face.upem
    hbfont.scale = (upem, upem)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(hbfont, buf, {"kern": True, "liga": True})
    ft = freetype.Face(path)
    ft.set_pixel_sizes(0, px)
    k = px / upem
    asc, desc = ft.size.ascender / 64.0, -ft.size.descender / 64.0
    width = int(sum(p.x_advance for p in buf.glyph_positions) * k) + px
    canvas = Image.new("L", (width + px, int(asc + desc) + px), 0)
    x, base = px // 2, int(asc) + px // 2
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        ft.load_glyph(info.codepoint, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING)
        g = ft.glyph
        bm = g.bitmap
        if bm.width and bm.rows:
            glyph = Image.frombytes("L", (bm.width, bm.rows), bytes(bm.buffer)) if bm.pitch == bm.width else \
                Image.frombytes("L", (bm.width, bm.rows), b"".join(bytes(bm.buffer[i * bm.pitch:i * bm.pitch + bm.width]) for i in range(bm.rows)))
            gx, gy = int(x + pos.x_offset * k + g.bitmap_left), int(base - g.bitmap_top - pos.y_offset * k)
            region = canvas.crop((gx, gy, gx + bm.width, gy + bm.rows))
            canvas.paste(ImageChops.lighter(region, glyph), (gx, gy))
        x += pos.x_advance * k
    return canvas.crop(canvas.getbbox() or (0, 0, 1, 1))


def _ink(text, path, px, lang):
    if lang == "kn" and not _have_raqm():
        return _ink_harfbuzz(text, path, px * SS)
    return _ink_pillow(text, path, px)


def _mask(text, path, px, max_w, lang="en"):
    """Text -> boolean LED mask, shrinking the font until it fits max_w LEDs."""
    while True:
        img = _ink(text, path, px, lang)
        if img.width / SS <= max_w or px <= 6:
            break
        px -= 1
    small = img.resize((max(1, math.ceil(img.width / SS)), max(1, math.ceil(img.height / SS))), Image.BOX)
    return np.asarray(small) > 100


def _arrow(size, direction):
    s = size * SS
    pts = [(0, -.5), (.5, 0), (.17, 0), (.17, .5), (-.17, .5), (-.17, 0), (-.5, 0)]
    a = {"STRAIGHT": 0, "RIGHT": math.pi / 2, "LEFT": -math.pi / 2, "U_TURN": math.pi}.get(direction, 0)
    c, sn = math.cos(a), math.sin(a)
    poly = [(s / 2 + s * (x * c - y * sn), s / 2 + s * (x * sn + y * c)) for x, y in pts]
    img = Image.new("L", (s, s), 0)
    ImageDraw.Draw(img).polygon(poly, fill=255)
    return np.asarray(img.resize((size, size), Image.BOX)) > 100


def _blit(idx, mask, x, y, colour, line_h=None):
    if line_h:
        y += max(0, (line_h - mask.shape[0]) // 2)
    h, w = mask.shape
    H, W = idx.shape
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if x1 <= x0 or y1 <= y0:
        return
    sub = mask[y0 - y:y1 - y, x0 - x:x1 - x]
    idx[y0:y1, x0:x1][sub] = colour


class BoardRenderer:
    def __init__(self, font_en="", font_kn=""):
        self.font_en, self.font_kn = font_en, font_kn

    def render(self, board: dict) -> dict:
        """Two layouts, chosen by the height available per route:
        full    (>= 44 LEDs/route, e.g. 2 routes on 4x6 panels): name / status / alternate on three lines
        compact (>= 28 LEDs/route, e.g. 2 routes on 4x4 panels): line 1 = arrow + name coloured by status,
                line 2 = the alternate route when there is one, otherwise the status text."""
        W, H, lang = board["grid"]["w"], board["grid"]["h"], board["language"]
        path = find_font(lang, self.font_kn if lang == "kn" else self.font_en)
        alt_word = board["words"]["alt"]
        idx = np.zeros((H, W), np.uint8)
        tx, routes = W - TIMER_W, board["routes"]
        n = max(1, len(routes))
        bh = H / n
        if bh < 28:
            raise ValueError(f"board too small: {bh:.0f} LEDs per route (need >= 28)")
        full = bh >= 44
        k = min(1.0, bh / (48 if full else 32))
        for i, r in enumerate(routes):
            y0 = int(i * bh + k)
            a = max(6, round(11 * k))
            sc = STATUS_COLOUR.get(r["scenario"], WHITE)
            _blit(idx, _arrow(a, r["direction"]), 1, y0 + 1, WHITE if full else sc)
            _blit(idx, _mask(r["name"], path, round(14 * k), tx - a - 6, lang), a + 4, y0, WHITE if full else sc, round(15 * k))
            y1 = y0 + round((16 if full else 16) * k)
            if full:
                _blit(idx, _mask(r["status"], path, round(12 * k), tx - 4, lang), 2, y1, sc, round(13 * k))
            if r.get("alternate"):
                ya = y0 + round(31 * k) if full else y1
                px = round((13 if lang == "kn" else 11) * k) if full else round(13 * k)
                label, x = r["alternate"]["name"], 2
                if alt_word:
                    label = f"{alt_word}: {label}"
                else:                                   # icon instead of a word (Kannada)
                    _blit(idx, _arrow(9, "RIGHT"), 2, ya + 3, CYAN)
                    x = 13
                _blit(idx, _mask(label, path, px, tx - x - 2, lang), x, ya, CYAN, round(14 * k))
            elif not full:
                _blit(idx, _mask(r["status"], path, round(13 * k), tx - 4, lang), 2, y1, sc, round(14 * k))
            if i < n - 1:
                idx[int((i + 1) * bh) - 1, : tx - 2] = GREY
        idx[:, tx - 1] = GREY
        return self._pack(idx)

    @staticmethod
    def _pack(idx):
        H, W = idx.shape
        flat = idx.reshape(-1)
        packed = ((flat[0::2] << 4) | flat[1::2]).astype(np.uint8).tobytes()
        img = Image.fromarray(idx, "P")
        img.putpalette([c for rgb in PALETTE for c in rgb])
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return {"w": W, "h": H, "idx": idx, "png": buf.getvalue(), "hash": hashlib.sha1(packed).hexdigest()[:12],
                "message": {"w": W, "h": H, "fmt": "idx4", "palette": [list(c) for c in PALETTE],
                            "data": base64.b64encode(packed).decode()}}
