#!/usr/bin/env python3
"""Cutest Cat Photo Contest — a tiny cream kitten peeking out from under a
soft knitted blanket in a sunny window spot.

Drawn entirely in code: a 2x-supersampled scanline rasterizer (circles,
ellipses, triangles, polygons, thick lines) renders the picture, which is
then downsampled to 1024x1024 and hand-encoded as a PNG with zlib.

Python 3.13, standard library only. No network, no randomness, no clock:
two runs write byte-identical files.
"""

import binascii
import os
import struct
import sys
import zlib

# ---------------------------------------------------------------------------
# Canvas: 2x supersampling, RGB bytearray, coordinates in 1024-space.
# ---------------------------------------------------------------------------

SS = 2            # supersample factor
W = 1024 * SS     # render width
H = 1024 * SS     # render height
OUT_W = 1024
OUT_H = 1024
MAX_BYTES = 1_048_576

canvas = bytearray(W * H * 3)


def _clip(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def _row_span(y, x0, x1, r, g, b):
    """Fill one supersampled row from x0 to x1 (exclusive) with a colour."""
    if y < 0 or y >= H:
        return
    x0 = _clip(x0, 0, W)
    x1 = _clip(x1, 0, W)
    if x1 <= x0:
        return
    base = (y * W + x0) * 3
    span = (x1 - x0) * 3
    canvas[base:base + span] = bytes((r, g, b)) * (x1 - x0)


def _row_blend(y, x0, x1, r, g, b, alpha):
    """Alpha-blend one supersampled row with a colour (alpha 0..1)."""
    if y < 0 or y >= H or alpha <= 0.0:
        return
    x0 = _clip(x0, 0, W)
    x1 = _clip(x1, 0, W)
    if x1 <= x0:
        return
    inv = 1.0 - alpha
    for x in range(x0, x1):
        i = (y * W + x) * 3
        canvas[i] = int(canvas[i] * inv + r * alpha + 0.5)
        canvas[i + 1] = int(canvas[i + 1] * inv + g * alpha + 0.5)
        canvas[i + 2] = int(canvas[i + 2] * inv + b * alpha + 0.5)


def disc(cx, cy, rad, color, alpha=1.0):
    """Filled circle, centre/radius in 1024-space."""
    cx, cy, rad = cx * SS, cy * SS, rad * SS
    r, g, b = color
    y0 = max(0, int(cy - rad))
    y1 = min(H - 1, int(cy + rad))
    for y in range(y0, y1 + 1):
        dy = (y + 0.5 - cy) / rad
        dx = (max(0.0, 1.0 - dy * dy)) ** 0.5 * rad
        if alpha >= 1.0:
            _row_span(y, int(cx - dx), int(cx + dx) + 1, r, g, b)
        else:
            _row_blend(y, int(cx - dx), int(cx + dx) + 1, r, g, b, alpha)


def ellipse(cx, cy, rx, ry, color, alpha=1.0):
    """Filled ellipse, centre/radii in 1024-space."""
    cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
    r, g, b = color
    y0 = max(0, int(cy - ry))
    y1 = min(H - 1, int(cy + ry))
    for y in range(y0, y1 + 1):
        dy = (y + 0.5 - cy) / ry
        dx = (max(0.0, 1.0 - dy * dy)) ** 0.5 * rx
        if alpha >= 1.0:
            _row_span(y, int(cx - dx), int(cx + dx) + 1, r, g, b)
        else:
            _row_blend(y, int(cx - dx), int(cx + dx) + 1, r, g, b, alpha)


def rect(x0, y0, x1, y1, color, alpha=1.0):
    """Filled axis-aligned rectangle in 1024-space."""
    x0, y0, x1, y1 = x0 * SS, y0 * SS, x1 * SS, y1 * SS
    r, g, b = color
    for y in range(max(0, int(y0)), min(H, int(y1))):
        if alpha >= 1.0:
            _row_span(y, int(x0), int(x1), r, g, b)
        else:
            _row_blend(y, int(x0), int(x1), r, g, b, alpha)


def polygon(points, color, alpha=1.0):
    """Filled polygon (list of (x, y) in 1024-space) via scanline fill."""
    pts = [(x * SS, y * SS) for x, y in points]
    r, g, b = color
    ys = [p[1] for p in pts]
    y0 = max(0, int(min(ys)))
    y1 = min(H - 1, int(max(ys)))
    n = len(pts)
    for y in range(y0, y1 + 1):
        yc = y + 0.5
        xs = []
        for i in range(n):
            x1, y1p = pts[i]
            x2, y2p = pts[(i + 1) % n]
            if (y1p <= yc < y2p) or (y2p <= yc < y1p):
                xs.append(x1 + (yc - y1p) * (x2 - x1) / (y2p - y1p))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            if alpha >= 1.0:
                _row_span(y, int(xs[i]), int(xs[i + 1]) + 1, r, g, b)
            else:
                _row_blend(y, int(xs[i]), int(xs[i + 1]) + 1, r, g, b, alpha)


def thick_line(x0, y0, x1, y1, width, color):
    """A line drawn as a chain of small discs (width in 1024-space)."""
    steps = max(2, int(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 * SS / 2) + 1)
    for i in range(steps + 1):
        t = i / steps
        disc(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, width / 2.0, color)


def heart(cx, cy, size, color, alpha=1.0):
    """Small heart: two discs plus a downward triangle."""
    disc(cx - size * 0.32, cy - size * 0.18, size * 0.36, color, alpha)
    disc(cx + size * 0.32, cy - size * 0.18, size * 0.36, color, alpha)
    polygon([(cx - size * 0.62, cy - size * 0.05),
             (cx + size * 0.62, cy - size * 0.05),
             (cx, cy + size * 0.72)], color, alpha)


# ---------------------------------------------------------------------------
# Palette — warm morning light, cream kitten, terracotta-rose blanket.
# ---------------------------------------------------------------------------

SKY_TOP = (255, 236, 205)
SKY_BOT = (255, 205, 168)
GLOW = (255, 244, 214)
SILL = (198, 155, 109)
SILL_DARK = (172, 128, 84)
BLANKET = (216, 138, 122)
BLANKET_LIGHT = (232, 163, 143)
BLANKET_DARK = (190, 108, 96)
STITCH = (176, 96, 84)
CREAM = (255, 243, 224)
CREAM_SHADE = (243, 220, 190)
EAR_PINK = (244, 178, 182)
NOSE_PINK = (232, 140, 160)
IRIS = (122, 158, 104)
PUPIL = (38, 32, 28)
OUTLINE = (94, 66, 48)
BLUSH = (248, 176, 172)
BUTTERFLY = (242, 165, 65)
BUTTERFLY_DARK = (214, 128, 38)


def background():
    """Warm vertical gradient, a soft glow behind the kitten, sun rays."""
    for y in range(H):
        t = y / (H - 1)
        r = int(SKY_TOP[0] + (SKY_BOT[0] - SKY_TOP[0]) * t)
        g = int(SKY_TOP[1] + (SKY_BOT[1] - SKY_TOP[1]) * t)
        b = int(SKY_TOP[2] + (SKY_BOT[2] - SKY_TOP[2]) * t)
        _row_span(y, 0, W, r, g, b)
    # Warm glow centred on the kitten's face.
    for rad, a in ((430, 0.16), (330, 0.16), (230, 0.16)):
        disc(512, 470, rad, GLOW, a)
    # Two soft diagonal sun rays from the top-left.
    polygon([(-40, -40), (330, -40), (120, 1024), (-40, 1024)],
            (255, 250, 225), 0.10)
    polygon([(120, -40), (300, -40), (560, 1024), (330, 1024)],
            (255, 250, 225), 0.07)


def windowsill():
    """Wooden sill along the bottom, with a soft shadow under the blanket."""
    rect(0, 905, 1024, 1024, SILL)
    rect(0, 905, 1024, 914, SILL_DARK)
    rect(0, 958, 1024, 963, SILL_DARK)
    ellipse(512, 930, 620, 46, (150, 105, 66), 0.35)


def blanket():
    """Chunky-knit blanket mound the kitten peeks out from under."""
    # Lighter fold rim along the top edge.
    ellipse(512, 1128, 700, 500, BLANKET_LIGHT)
    ellipse(512, 1150, 700, 500, BLANKET)
    # Knit stitches: rows of little chevrons, kept well inside the mound.
    for row, y in enumerate(range(780, 1000, 44)):
        x_start = 90 if row % 2 == 0 else 112
        for x in range(x_start, 950, 44):
            # Skip stitches that would fall outside the mound's curve.
            dy = (y - 1150) / 500.0
            if dy * dy > 0.92:
                continue
            half = (max(0.0, 1.0 - dy * dy)) ** 0.5 * 700
            if abs(x - 512) > half - 40:
                continue
            thick_line(x - 11, y - 9, x, y + 7, 7, STITCH)
            thick_line(x, y + 7, x + 11, y - 9, 7, STITCH)
    # Fold shadow where the kitten's chin rests on the blanket edge.
    ellipse(512, 668, 300, 26, BLANKET_DARK, 0.45)


def kitten():
    """Cream kitten: ears, face, big green eyes, pink nose, whiskers, paw."""
    # Head first, then the ears on top so their tips show above the face.
    ellipse(512, 500, 252, 228, CREAM)
    # Ears in a slightly darker tan so they read against the cream face,
    # with pink inner ears.
    polygon([(378, 242), (498, 332), (390, 438)], (238, 200, 160))
    polygon([(398, 288), (468, 338), (402, 412)], EAR_PINK)
    polygon([(646, 242), (526, 332), (634, 438)], (238, 200, 160))
    polygon([(626, 288), (556, 338), (622, 412)], EAR_PINK)
    # Forehead tuft and stripes.
    polygon([(486, 292), (512, 258), (538, 292)], CREAM)
    thick_line(470, 300, 462, 344, 9, (238, 205, 168))
    thick_line(512, 292, 512, 340, 9, (238, 205, 168))
    thick_line(554, 300, 562, 344, 9, (238, 205, 168))
    # Blush.
    ellipse(372, 578, 42, 26, BLUSH, 0.5)
    ellipse(652, 578, 42, 26, BLUSH, 0.5)
    # Eyes: big, round, green, with highlights.
    for ex in (420, 604):
        disc(ex, 478, 56, OUTLINE)
        disc(ex, 478, 50, IRIS)
        disc(ex, 480, 24, PUPIL)
        disc(ex - 16, 460, 13, (255, 255, 255))
        disc(ex + 14, 492, 6, (255, 255, 255))
    # Nose and mouth.
    polygon([(492, 566), (532, 566), (512, 588)], NOSE_PINK)
    thick_line(512, 588, 512, 606, 6, OUTLINE)
    thick_line(512, 606, 492, 620, 6, OUTLINE)
    thick_line(512, 606, 532, 620, 6, OUTLINE)
    # Whiskers.
    for sx in (-1, 1):
        thick_line(512 + sx * 150, 560, 512 + sx * 330, 530, 4, OUTLINE)
        thick_line(512 + sx * 150, 580, 512 + sx * 330, 580, 4, OUTLINE)
        thick_line(512 + sx * 150, 600, 512 + sx * 320, 632, 4, OUTLINE)
    # One little paw draped over the blanket edge.
    ellipse(716, 700, 74, 44, CREAM)
    thick_line(700, 724, 694, 700, 5, CREAM_SHADE)
    thick_line(722, 726, 720, 702, 5, CREAM_SHADE)


def butterfly():
    """A small orange butterfly fluttering by the blanket's edge."""
    bx, by = 830, 300
    polygon([(bx, by), (bx - 52, by - 34), (bx - 58, by + 8)], BUTTERFLY)
    polygon([(bx, by), (bx - 46, by + 30), (bx - 14, by + 26)], BUTTERFLY_DARK)
    polygon([(bx, by), (bx + 52, by - 34), (bx + 58, by + 8)], BUTTERFLY)
    polygon([(bx, by), (bx + 46, by + 30), (bx + 14, by + 26)], BUTTERFLY_DARK)
    thick_line(bx, by - 16, bx, by + 18, 7, (90, 60, 40))
    thick_line(bx - 2, by - 16, bx - 16, by - 36, 4, (90, 60, 40))
    thick_line(bx + 2, by - 16, bx + 16, by - 36, 4, (90, 60, 40))


def finishing_touches():
    """Two tiny hearts and a few sparkles — nothing that crowds the cat."""
    heart(158, 176, 26, (244, 150, 158), 0.75)
    heart(892, 150, 20, (244, 150, 158), 0.6)
    for sx, sy, sr in ((250, 240, 7), (790, 210, 6), (880, 420, 7),
                       (140, 420, 6), (330, 120, 5)):
        disc(sx, sy, sr, (255, 248, 220), 0.8)


def render():
    background()
    windowsill()
    blanket()
    kitten()
    butterfly()
    finishing_touches()


# ---------------------------------------------------------------------------
# Downsample 2x -> 1024x1024 and hand-encode the PNG.
# ---------------------------------------------------------------------------

def downsample():
    out = bytearray(OUT_W * OUT_H * 3)
    for y in range(OUT_H):
        sy = y * SS
        for x in range(OUT_W):
            sx = x * SS
            o = (y * OUT_W + x) * 3
            for c in range(3):
                i = (sy * W + sx) * 3 + c
                total = (canvas[i] + canvas[i + 3] +
                         canvas[i + W * 3] + canvas[i + W * 3 + 3])
                out[o + c] = (total + 2) // 4
    return bytes(out)


def png_bytes(rgb):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", OUT_W, OUT_H, 8, 2, 0, 0, 0)
    raw = bytearray()
    stride = OUT_W * 3
    for y in range(OUT_H):
        raw.append(0)  # filter: none
        raw += rgb[y * stride:(y + 1) * stride]
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def output_path():
    """Prefer /output, then $OUTPUT_DIR, then ./output (as the prior entry)."""
    for base in ("/output", os.environ.get("OUTPUT_DIR", ""), "./output"):
        if not base:
            continue
        try:
            os.makedirs(base, exist_ok=True)
            probe = os.path.join(base, ".write-test")
            with open(probe, "wb") as fh:
                fh.write(b"")
            os.remove(probe)
            return os.path.join(base, "entry.png")
        except OSError:
            continue
    return os.path.join(os.getcwd(), "entry.png")


def verify_output(path, data):
    """Self-check the written file: PNG signature, IHDR size, byte cap."""
    if len(data) > MAX_BYTES:
        raise SystemExit(f"entry too large: {len(data)} > {MAX_BYTES} bytes")
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("entry is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    if (width, height) != (OUT_W, OUT_H):
        raise SystemExit(f"entry is {width}x{height}, expected "
                         f"{OUT_W}x{OUT_H}")
    on_disk = os.path.getsize(path)
    if on_disk != len(data):
        raise SystemExit(f"disk size {on_disk} != buffer size {len(data)}")
    print(f"verified {path}: PNG {width}x{height}, {on_disk} bytes")


def main():
    render()
    data = png_bytes(downsample())
    path = output_path()
    with open(path, "wb") as fh:
        fh.write(data)
    print(f"wrote {path} ({len(data)} bytes, {OUT_W}x{OUT_H})")
    verify_output(path, data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
