#!/usr/bin/env python3
"""A tiny, earnest kitchen robot, dusted in flour, proudly holding up a
hilariously lopsided sourdough loaf.

Pure Python 3 standard library. The scene is drawn procedurally at twice
the final size and box-downscaled for anti-aliasing, then written as a
1024x1024 PNG to /output/entry.png (falling back to ./entry.png when
/output is not writable, e.g. when previewing locally).
"""

import math
import os
import random
import struct
import zlib

W = H = 1024
SS = 2                      # supersampling factor
SW, SH = W * SS, H * SS

# ---------------------------------------------------------------- canvas

_BLEND_TABLES = {}


class Canvas:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.px = bytearray(w * h * 3)

    def blend(self, x, y, rgb, a):
        if a >= 1.0:
            i = (y * self.w + x) * 3
            self.px[i], self.px[i + 1], self.px[i + 2] = rgb
        elif a > 0.0:
            i = (y * self.w + x) * 3
            ia = 1.0 - a
            self.px[i] = int(self.px[i] * ia + rgb[0] * a)
            self.px[i + 1] = int(self.px[i + 1] * ia + rgb[1] * a)
            self.px[i + 2] = int(self.px[i + 2] * ia + rgb[2] * a)

    def span(self, y, x0, x1, rgb, a=1.0):
        """Fill a horizontal run on row y (coordinates in final pixels)."""
        yy = int(round(y * SS))
        if yy < 0 or yy >= self.h:
            return
        xa = max(0, int(round(x0 * SS)))
        xb = min(self.w - 1, int(round(x1 * SS)))
        if xb < xa:
            return
        if a >= 1.0:
            row = bytes(rgb) * (xb - xa + 1)
            i = (yy * self.w + xa) * 3
            self.px[i:i + len(row)] = row
        else:
            i = (yy * self.w + xa) * 3
            n = (xb - xa + 1) * 3
            seg = bytearray(self.px[i:i + n])
            key = (rgb, round(a, 3))
            tables = _BLEND_TABLES.get(key)
            if tables is None:
                ia = 1.0 - a
                tables = [bytes(int(v * ia + rgb[c] * a)
                                for v in range(256)) for c in range(3)]
                _BLEND_TABLES[key] = tables
            for c in range(3):
                seg[c::3] = seg[c::3].translate(tables[c])
            self.px[i:i + n] = seg


def lerp(c1, c2, t):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def shade(rgb, f):
    return tuple(max(0, min(255, int(v * f))) for v in rgb)


# ---------------------------------------------------------------- shapes
# All shape coordinates are in final-image (1024) pixels; the canvas is
# SS times larger and shapes scale themselves.

def vgrad(cv, y0, y1, top, bottom):
    for y in range(int(y0 * SS), int(y1 * SS)):
        t = (y / SS - y0) / max(1.0, y1 - y0)
        rgb = lerp(top, bottom, t)
        i = y * cv.w * 3
        cv.px[i:i + cv.w * 3] = bytes(rgb) * cv.w


def ellipse(cv, cx, cy, rx, ry, rgb, a=1.0, top=None, bottom=None):
    """Axis-aligned ellipse, optionally with a vertical gradient."""
    y_lo, y_hi = int((cy - ry) * SS), int((cy + ry) * SS)
    for yy in range(max(0, y_lo), min(cv.h - 1, y_hi) + 1):
        v = (yy / SS - cy) / ry
        if abs(v) >= 1.0:
            continue
        dx = rx * math.sqrt(1.0 - v * v)
        col = lerp(top, bottom, (v + 1) / 2) if top else rgb
        cv.span(yy / SS, cx - dx, cx + dx, col, a)


def blob(cv, cx, cy, rx, ry, rot_deg, shape, colour, a=1.0):
    """A rotated blob: shape(u, v) <= 1 is inside, colour(u, v) -> rgb.

    u, v are normalised coordinates in the blob's own frame.
    """
    rot = math.radians(rot_deg)
    cosr, sinr = math.cos(rot), math.sin(rot)
    ex = math.hypot(rx * cosr, ry * sinr) * 1.3
    ey = math.hypot(rx * sinr, ry * cosr) * 1.3
    x_lo = max(0, int((cx - ex) * SS))
    x_hi = min(cv.w - 1, int((cx + ex) * SS))
    y_lo = max(0, int((cy - ey) * SS))
    y_hi = min(cv.h - 1, int((cy + ey) * SS))
    for yy in range(y_lo, y_hi + 1):
        dy = yy / SS - cy
        for xx in range(x_lo, x_hi + 1):
            dx = xx / SS - cx
            u = (dx * cosr + dy * sinr) / rx
            v = (-dx * sinr + dy * cosr) / ry
            if shape(u, v) <= 1.0:
                cv.blend(xx, yy, colour(u, v), a)


def rrect(cv, x0, y0, x1, y1, r, rgb, a=1.0, top=None, bottom=None):
    """Rounded rectangle, optionally with a vertical gradient."""
    for yy in range(max(0, int(y0 * SS)), min(cv.h - 1, int(y1 * SS)) + 1):
        y = yy / SS
        inset = 0.0
        if y < y0 + r:
            inset = r - math.sqrt(max(0.0, r * r - (y0 + r - y) ** 2))
        elif y > y1 - r:
            inset = r - math.sqrt(max(0.0, r * r - (y - (y1 - r)) ** 2))
        col = lerp(top, bottom, (y - y0) / (y1 - y0)) if top else rgb
        cv.span(y, x0 + inset, x1 - inset, col, a)


def polygon(cv, pts, rgb, a=1.0):
    ys = [p[1] for p in pts]
    for yy in range(max(0, int(min(ys) * SS)), min(cv.h - 1, int(max(ys) * SS)) + 1):
        y = yy / SS
        nodes = []
        for i in range(len(pts)):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % len(pts)]
            if (y1 <= y < y2) or (y2 <= y < y1):
                nodes.append(x1 + (y - y1) / (y2 - y1) * (x2 - x1))
        nodes.sort()
        for i in range(0, len(nodes) - 1, 2):
            cv.span(y, nodes[i], nodes[i + 1], rgb, a)


def thick_line(cv, p1, p2, width, rgb, a=1.0):
    """A capsule from p1 to p2."""
    r = width / 2
    x_lo = max(0, int((min(p1[0], p2[0]) - r) * SS))
    x_hi = min(cv.w - 1, int((max(p1[0], p2[0]) + r) * SS))
    y_lo = max(0, int((min(p1[1], p2[1]) - r) * SS))
    y_hi = min(cv.h - 1, int((max(p1[1], p2[1]) + r) * SS))
    vx, vy = p2[0] - p1[0], p2[1] - p1[1]
    vv = vx * vx + vy * vy or 1.0
    for yy in range(y_lo, y_hi + 1):
        y = yy / SS
        for xx in range(x_lo, x_hi + 1):
            x = xx / SS
            t = max(0.0, min(1.0, ((x - p1[0]) * vx + (y - p1[1]) * vy) / vv))
            d = math.hypot(x - (p1[0] + t * vx), y - (p1[1] + t * vy))
            if d <= r:
                cv.blend(xx, yy, rgb, a)


def arc(cv, cx, cy, rx, ry, start_deg, end_deg, width, rgb, a=1.0, rot_deg=0):
    """An elliptical arc stroke, drawn as a chain of small discs."""
    steps = max(24, int(abs(end_deg - start_deg) * 1.5))
    rot = math.radians(rot_deg)
    for i in range(steps + 1):
        t = math.radians(start_deg + (end_deg - start_deg) * i / steps)
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        x = cx + ex * math.cos(rot) - ey * math.sin(rot)
        y = cy + ex * math.sin(rot) + ey * math.cos(rot)
        ellipse(cv, x, y, width / 2, width / 2, rgb, a)


def star(cv, cx, cy, r, rgb, a=0.9):
    """A four-point sparkle."""
    pts = []
    for i in range(8):
        ang = math.pi / 2 * (i / 2) - math.pi / 2
        rad = r if i % 2 == 0 else r * 0.22
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    polygon(cv, pts, rgb, a)


# ---------------------------------------------------------------- palette

CREAM = (255, 244, 224)
ENAMEL = (250, 243, 230)
ENAMEL_SH = (232, 214, 188)
TEAL = (38, 128, 128)
TEAL_DK = (24, 92, 96)
TEAL_LT = (84, 170, 162)
SCREEN = (26, 52, 60)
CORAL = (244, 120, 92)
PINK = (250, 150, 140)
GOLD = (252, 196, 84)
WHITE = (255, 253, 248)
FLOUR = (255, 250, 238)


# ---------------------------------------------------------------- scene

def background(cv):
    vgrad(cv, 0, 1024, (250, 228, 196), (238, 196, 152))
    # soft warm glow behind the hero
    for i in range(14, 0, -1):
        ellipse(cv, 512, 470, 120 + i * 34, 110 + i * 32,
                (255, 240, 210), a=0.055)
    # arched window, left
    rrect(cv, 56, 120, 236, 470, 88, (214, 170, 128))
    rrect(cv, 72, 136, 220, 454, 76, None, top=(255, 238, 198),
          bottom=(250, 206, 150))
    ellipse(cv, 146, 230, 44, 44, (255, 222, 140), a=0.85)
    cv.span(292, 72, 220, (214, 170, 128))
    for yy in range(292 * SS, 300 * SS):
        cv.span(yy / SS, 72, 220, (214, 170, 128))
    thick_line(cv, (146, 140), (146, 454), 9, (214, 170, 128))
    # little shelf with jars, right
    rrect(cv, 806, 448, 972, 466, 6, (176, 124, 84))
    for jx, jw, jh, col in ((824, 44, 74, (196, 110, 84)),
                            (880, 38, 58, (120, 160, 140)),
                            (928, 34, 66, (222, 170, 92))):
        rrect(cv, jx, 448 - jh, jx + jw, 448, 10, None,
              top=shade(col, 1.12), bottom=shade(col, 0.88))
        rrect(cv, jx + 4, 448 - jh - 12, jx + jw - 4, 448 - jh + 4, 5,
              (150, 104, 70))
    # counter
    rrect(cv, -20, 918, 1044, 1044, 10, None,
          top=(196, 140, 92), bottom=(158, 104, 64))
    rrect(cv, -20, 918, 1044, 938, 8, (216, 164, 112))
    for gy in (962, 994):
        thick_line(cv, (0, gy), (1024, gy - 6), 3, (146, 96, 58), a=0.45)
    # scattered flour on the counter
    rng = random.Random(7)
    for _ in range(46):
        ellipse(cv, rng.uniform(60, 964), rng.uniform(928, 1006),
                rng.uniform(4, 20), rng.uniform(2, 6), FLOUR,
                a=rng.uniform(0.25, 0.6))


def flour_sack(cv):
    # a small sack of flour at the left of the counter, for scale
    ellipse(cv, 150, 946, 92, 16, (120, 80, 50), a=0.35)
    blob(cv, 150, 884, 74, 62, -4,
         lambda u, v: u * u + v * v,
         lambda u, v: lerp((246, 232, 204), (214, 190, 152), (v + 1) / 2))
    ellipse(cv, 150, 830, 52, 20, (252, 244, 224))
    ellipse(cv, 150, 824, 40, 14, FLOUR)
    arc(cv, 150, 884, 40, 34, 15, 165, 7, (196, 150, 96), a=0.8)
    ellipse(cv, 150, 878, 13, 16, (222, 170, 92))
    thick_line(cv, (150, 862), (150, 894), 4, (196, 150, 96))
    for sx, sy in ((104, 916), (196, 922), (150, 932)):
        ellipse(cv, sx, sy, 26, 8, FLOUR, a=0.75)


def oven(cv):
    # a squat oven at the right, its window glowing: where the loaf baked
    ellipse(cv, 884, 946, 108, 16, (120, 80, 50), a=0.35)
    rrect(cv, 792, 742, 976, 940, 26, None,
          top=(96, 140, 140), bottom=(64, 106, 108))
    rrect(cv, 792, 742, 976, 782, 20, (52, 88, 92))
    for kx in (838, 884, 930):
        ellipse(cv, kx, 762, 13, 13, (240, 226, 200))
        ellipse(cv, kx, 762, 5, 5, CORAL)
    rrect(cv, 822, 806, 946, 916, 20, (44, 58, 64))
    rrect(cv, 834, 818, 934, 904, 14, None,
          top=(255, 178, 84), bottom=(238, 116, 52))
    ellipse(cv, 884, 884, 34, 15, (255, 214, 130), a=0.8)
    thick_line(cv, (822, 794), (946, 794), 10, (240, 226, 200))


def loaf_shape(u, v):
    """Lopsided: the right side has ballooned up and out, the left side
    stayed modest, and the base is fairly flat where hands hold it."""
    bulge = 1.0 + 0.58 * max(0.0, u) ** 1.5 - 0.16 * max(0.0, -u)
    vv = v / bulge if v < 0 else v / 0.82
    vv -= 0.34 * max(0.0, -u) ** 2      # the left tip droops down
    uu = u / (1.0 + 0.14 * max(0.0, u))  # and the right side swells out
    return uu * uu + vv * vv + 0.16 * u * v


def loaf_colour(u, v):
    top = (244, 178, 92)
    mid = (222, 138, 62)
    dark = (176, 96, 40)
    t = (v + 1) / 2
    col = lerp(top, mid, min(1.0, t * 1.5)) if t < 0.66 else \
        lerp(mid, dark, (t - 0.66) / 0.34)
    # warm light from the upper left
    glow = max(0.0, 0.5 - 0.45 * u - 0.55 * v)
    col = lerp(col, (255, 214, 140), glow * 0.55)
    return col


def draw_loaf(cv):
    cx, cy, rx, ry, rot = 518, 296, 330, 202, -9
    # soft shadow the loaf casts on the robot below
    ellipse(cv, 512, 548, 250, 40, (150, 100, 60), a=0.28)
    blob(cv, cx, cy, rx, ry, rot, loaf_shape, loaf_colour)
    # darker crust rim along the bottom edge
    arc(cv, cx, cy + 6, rx * 0.97, ry * 0.80, 34, 148, 20,
        (160, 84, 34), a=0.42, rot_deg=rot)
    # flour dusting across the top
    rng = random.Random(11)
    for _ in range(90):
        u = rng.uniform(-0.85, 0.95)
        top_v = -math.sqrt(max(0.0, 1 - u * u)) * \
            (1.0 + 0.42 * max(0.0, u) ** 1.5)
        v = top_v + rng.uniform(0.02, 0.30)
        ang = math.radians(rot)
        x = cx + (u * rx) * math.cos(ang) - (v * ry) * math.sin(ang)
        y = cy + (u * rx) * math.sin(ang) + (v * ry) * math.cos(ang)
        ellipse(cv, x, y, rng.uniform(5, 17), rng.uniform(3, 8),
                FLOUR, a=rng.uniform(0.18, 0.5))
    # three proud score slashes on the ballooned side
    for i, (sx, sy, sr) in enumerate(((612, 168, 96), (700, 222, 88),
                                      (548, 236, 78))):
        arc(cv, sx, sy, sr, sr * 0.62, 205, 320, 30,
            (196, 116, 48), a=0.85, rot_deg=-30)
        arc(cv, sx, sy - 4, sr, sr * 0.62, 208, 317, 20,
            (252, 226, 178), a=0.95, rot_deg=-30)
    # one small slash on the modest side
    arc(cv, 338, 238, 62, 40, 200, 322, 24, (196, 116, 48), a=0.8,
        rot_deg=-26)
    arc(cv, 338, 234, 62, 40, 204, 318, 15, (252, 226, 178), a=0.95,
        rot_deg=-26)
    # steam wisps curling off the top
    for base_x, phase, hgt in ((430, 0.0, 120), (620, 1.7, 150),
                               (770, 3.4, 105)):
        for i in range(26):
            t = i / 25
            x = base_x + 26 * math.sin(phase + t * 4.2) * (0.4 + t)
            y = 118 - t * hgt
            r = 7 + 17 * t
            ellipse(cv, x, y, r, r * 0.8, WHITE, a=0.16 * (1 - t) + 0.03)
    # sparkles of triumph
    for sx, sy, sr in ((150, 150, 30), (884, 128, 36), (936, 330, 24),
                       (104, 360, 22), (806, 452, 20)):
        star(cv, sx, sy, sr, GOLD, a=0.9)


def arms(cv):
    # straining little arms, elbows out, reaching up under the loaf
    for side in (-1, 1):
        shoulder = (512 + side * 118, 806)
        elbow = (512 + side * 236, 668)
        wrist = (512 + side * 238, 500)
        thick_line(cv, shoulder, elbow, 56, TEAL_DK)
        thick_line(cv, shoulder, elbow, 44, TEAL)
        thick_line(cv, elbow, wrist, 50, TEAL_DK)
        thick_line(cv, elbow, wrist, 38, TEAL_LT)
        ellipse(cv, elbow[0], elbow[1], 30, 30, TEAL)
        # strain lines by the elbows
        for k in range(3):
            ex = elbow[0] + side * (44 + k * 6)
            thick_line(cv, (ex, elbow[1] - 26 + k * 24),
                       (ex + side * 26, elbow[1] - 34 + k * 24),
                       6, (170, 120, 80), a=0.65)


def hands(cv):
    # oven-mitt hands gripping the loaf's underside, drawn over the crust
    for side, hx, hy in ((-1, 272, 478), (1, 752, 452)):
        blob(cv, hx, hy, 52, 44, side * -18,
             lambda u, v: u * u + v * v,
             lambda u, v: lerp((250, 140, 104), (226, 102, 74),
                               (v + 1) / 2))
        # thumb
        ellipse(cv, hx - side * 44, hy - 22, 20, 26, (244, 126, 92))
        # mitt stitching
        arc(cv, hx, hy, 38, 30, 20, 160, 5, (255, 226, 200), a=0.8,
            rot_deg=side * -18)
        # floury fingertips
        for fx in (-30, -8, 16, 36):
            ellipse(cv, hx + fx, hy - 38 + abs(fx) * 0.3, 9, 6,
                    FLOUR, a=0.5)


def chef_hat(cv):
    # squished and tilted, peeking out from under the loaf
    blob(cv, 392, 516, 92, 56, -26,
         lambda u, v: u * u + v * v + 0.18 * math.sin(u * 5),
         lambda u, v: lerp(WHITE, (224, 210, 190), (v + 1) / 2))
    blob(cv, 356, 486, 56, 42, -26,
         lambda u, v: u * u + v * v,
         lambda u, v: lerp(WHITE, (230, 218, 200), (v + 1) / 2))
    blob(cv, 428, 492, 48, 38, -26,
         lambda u, v: u * u + v * v,
         lambda u, v: lerp(WHITE, (230, 218, 200), (v + 1) / 2))
    thick_line(cv, (322, 522), (452, 560), 30, (242, 232, 216))
    thick_line(cv, (322, 522), (452, 560), 8, (212, 194, 168), a=0.8)


def robot(cv):
    # legs: one planted, one slipping sideways in the flour
    thick_line(cv, (468, 884), (458, 934), 40, TEAL_DK)
    thick_line(cv, (556, 884), (622, 922), 40, TEAL_DK)
    # feet
    blob(cv, 448, 944, 52, 22, 0, lambda u, v: u * u + v * v,
         lambda u, v: lerp((250, 140, 104), (222, 100, 72), (v + 1) / 2))
    blob(cv, 648, 934, 52, 22, -16, lambda u, v: u * u + v * v,
         lambda u, v: lerp((250, 140, 104), (222, 100, 72), (v + 1) / 2))
    # skid marks in the flour by the slipping foot
    for k in range(3):
        thick_line(cv, (560 + k * 8, 950 + k * 9), (636 + k * 8, 942 + k * 9),
                   4, FLOUR, a=0.5)
    ellipse(cv, 700, 918, 30, 12, FLOUR, a=0.7)
    ellipse(cv, 716, 902, 18, 9, FLOUR, a=0.55)

    # body: a round little enamel belly
    blob(cv, 512, 822, 138, 104, 0,
         lambda u, v: u * u + v * v,
         lambda u, v: lerp(ENAMEL, ENAMEL_SH, (v + 1) / 2))
    # apron
    polygon(cv, [(448, 752), (576, 752), (600, 892), (424, 892)], TEAL)
    polygon(cv, [(448, 752), (576, 752), (584, 812), (440, 812)], TEAL_LT)
    thick_line(cv, (448, 752), (424, 892), 7, TEAL_DK, a=0.6)
    thick_line(cv, (576, 752), (600, 892), 7, TEAL_DK, a=0.6)
    # apron straps over the shoulders
    thick_line(cv, (462, 756), (486, 716), 16, TEAL)
    thick_line(cv, (562, 756), (538, 716), 16, TEAL)
    # pocket with a tiny wheat sprig
    rrect(cv, 472, 830, 552, 884, 12, TEAL_DK)
    rrect(cv, 478, 836, 546, 878, 9, TEAL)
    thick_line(cv, (512, 872), (512, 842), 4, GOLD)
    for k in range(3):
        ellipse(cv, 502, 866 - k * 9, 8, 5, GOLD)
        ellipse(cv, 522, 866 - k * 9, 8, 5, GOLD)
    # glowing heart light on the apron bib
    ellipse(cv, 512, 788, 21, 21, (255, 214, 130), a=0.55)
    ellipse(cv, 504, 782, 9, 9, CORAL)
    ellipse(cv, 520, 782, 9, 9, CORAL)
    polygon(cv, [(496, 786), (528, 786), (512, 806)], CORAL)

    # neck and head
    rrect(cv, 486, 700, 538, 742, 10, (168, 150, 140))
    # ear knobs
    for side in (-1, 1):
        ellipse(cv, 512 + side * 158, 636, 26, 34, TEAL_DK)
        ellipse(cv, 512 + side * 162, 636, 16, 24, CORAL)
        ellipse(cv, 512 + side * 166, 628, 6, 9, (255, 196, 160))
    # head dome
    blob(cv, 512, 632, 156, 128, 0,
         lambda u, v: u * u + v * v,
         lambda u, v: lerp((255, 248, 236), ENAMEL_SH, (v + 1) / 2))
    # face screen
    rrect(cv, 392, 540, 632, 716, 62, None,
          top=(38, 74, 84), bottom=SCREEN)
    rrect(cv, 404, 550, 620, 706, 54, (255, 255, 255), a=0.05)
    # screen shine
    polygon(cv, [(424, 548), (492, 548), (436, 700), (404, 700)],
            WHITE, a=0.07)

    # big earnest eyes, gazing up at the loaf
    for side in (-1, 1):
        ex = 512 + side * 58
        ellipse(cv, ex, 616, 34, 44, WHITE)
        ellipse(cv, ex + side * 3, 600, 19, 25, (30, 40, 48))
        ellipse(cv, ex - 6, 590, 7, 9, WHITE)
        ellipse(cv, ex + 8, 612, 4, 5, WHITE, a=0.9)
        # raised, proud eyebrows
        arc(cv, ex, 566, 34, 20, 195, 345, 9, (255, 226, 180))
    # rosy cheek lights
    for side in (-1, 1):
        ellipse(cv, 512 + side * 102, 664, 24, 15, PINK, a=0.75)
        ellipse(cv, 512 + side * 102, 664, 13, 8, (255, 178, 164), a=0.8)
    # open, delighted smile with a little tongue
    blob(cv, 512, 676, 42, 30, 0,
         lambda u, v: u * u + v * v if v > -0.25 else 2.0,
         lambda u, v: (120, 44, 44))
    ellipse(cv, 512, 692, 24, 13, (248, 130, 128))
    arc(cv, 512, 670, 44, 32, 15, 165, 7, (255, 240, 214))
    # a flour smudge across one cheek and the dome
    ellipse(cv, 600, 690, 30, 13, FLOUR, a=0.5)
    ellipse(cv, 428, 548, 42, 16, FLOUR, a=0.55)
    ellipse(cv, 470, 528, 26, 11, FLOUR, a=0.45)


def flour_dust(cv):
    rng = random.Random(23)
    # dusting over the robot
    for _ in range(130):
        ang = rng.uniform(0, math.tau)
        rad = math.sqrt(rng.uniform(0, 1))
        x = 512 + 150 * rad * math.cos(ang)
        y = 730 + 215 * rad * math.sin(ang)
        if 400 < x < 624 and 548 < y < 708:
            continue  # keep the face screen readable
        ellipse(cv, x, y, rng.uniform(2, 7), rng.uniform(2, 5),
                FLOUR, a=rng.uniform(0.25, 0.7))
    # puffs drifting around the loaf and feet
    for px, py, pr in ((196, 520, 34), (828, 540, 30), (150, 660, 24),
                       (880, 680, 26), (356, 952, 30), (676, 962, 26)):
        for i in range(7):
            ellipse(cv, px + rng.uniform(-pr, pr),
                    py + rng.uniform(-pr * 0.4, pr * 0.4),
                    rng.uniform(12, 30), rng.uniform(8, 18),
                    FLOUR, a=rng.uniform(0.10, 0.26))


def vignette(cv):
    for i in range(10):
        inset = i * 9
        a = 0.028
        col = (146, 92, 52)
        for yy in range(int(inset * SS), int((inset + 9) * SS)):
            cv.span(yy / SS, 0, 1024, col, a)
            cv.span(1024 - yy / SS, 0, 1024, col, a)
        for xx in range(int(inset * SS), int((inset + 9) * SS)):
            for yy in range(cv.h):
                cv.blend(xx, yy, col, a)
                cv.blend(cv.w - 1 - xx, yy, col, a)


def draw():
    cv = Canvas(SW, SH)
    background(cv)
    flour_sack(cv)
    oven(cv)
    # ground shadow under the robot
    ellipse(cv, 512, 952, 210, 26, (120, 80, 50), a=0.38)
    arms(cv)
    draw_loaf(cv)
    robot(cv)
    chef_hat(cv)   # over the head dome, so its band stays visible
    hands(cv)
    flour_dust(cv)
    vignette(cv)
    return cv


# ---------------------------------------------------------------- output

def downscale(cv):
    out = bytearray(W * H * 3)
    src = cv.px
    for y in range(H):
        for x in range(W):
            i = (y * W + x) * 3
            j = ((y * SS) * SW + x * SS) * 3
            for c in range(3):
                out[i + c] = (src[j + c] + src[j + 3 + c] +
                              src[j + SW * 3 + c] +
                              src[j + SW * 3 + 3 + c] + 2) // 4
    return out


def write_png(path, pixels):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += pixels[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
           chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)
    os.chmod(path, 0o644)
    return len(png)


def main():
    pixels = downscale(draw())
    try:
        os.makedirs("/output", exist_ok=True)
        path = "/output/entry.png"
        size = write_png(path, pixels)
    except OSError:
        path = os.path.join(os.getcwd(), "entry.png")
        size = write_png(path, pixels)
    print(f"wrote {path} ({size} bytes, {W}x{H})")


if __name__ == "__main__":
    main()
