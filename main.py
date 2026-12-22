#!/usr/bin/env python3
# Corgi astronaut slurping ramen in zero gravity.
# Pure-stdlib deterministic renderer: shapes are rasterised at 2x and
# box-downsampled to a 1024x1024 PNG written by hand (zlib + struct).
import math
import os
import struct
import sys
import zlib

SS = 2
W = 1024 * SS
H = 1024 * SS
BUF = bytearray(W * H * 3)


def clamp(v):
    return 0 if v < 0 else 255 if v > 255 else int(v)


def put(x, y, col, alpha=1.0):
    if 0 <= x < W and 0 <= y < H:
        i = (y * W + x) * 3
        if alpha >= 1.0:
            BUF[i] = col[0]; BUF[i + 1] = col[1]; BUF[i + 2] = col[2]
        else:
            b = 1.0 - alpha
            BUF[i] = clamp(BUF[i] * b + col[0] * alpha)
            BUF[i + 1] = clamp(BUF[i + 1] * b + col[1] * alpha)
            BUF[i + 2] = clamp(BUF[i + 2] * b + col[2] * alpha)


def lerp_col(a, b, t):
    return (clamp(a[0] + (b[0] - a[0]) * t),
            clamp(a[1] + (b[1] - a[1]) * t),
            clamp(a[2] + (b[2] - a[2]) * t))


CLIP = None  # (cx, cy, r) in supersampled coords, or None


def span(xa, xb, y, col, alpha=1.0):
    if y < 0 or y >= H:
        return
    xa = max(0, int(xa)); xb = min(W - 1, int(xb))
    if CLIP is not None:
        ccx, ccy, cr = CLIP
        dy = y - ccy
        if abs(dy) > cr:
            return
        dx = math.sqrt(cr * cr - dy * dy)
        xa = max(xa, int(ccx - dx)); xb = min(xb, int(ccx + dx))
    if xb < xa:
        return
    i = (y * W + xa) * 3
    j = (y * W + xb + 1) * 3
    if alpha >= 1.0:
        BUF[i:j] = bytes(col) * (xb - xa + 1)
    else:
        b = 1.0 - alpha
        cr_, cg, cb = col[0] * alpha, col[1] * alpha, col[2] * alpha
        for k in range(i, j, 3):
            BUF[k] = clamp(BUF[k] * b + cr_)
            BUF[k + 1] = clamp(BUF[k + 1] * b + cg)
            BUF[k + 2] = clamp(BUF[k + 2] * b + cb)


def _ellipse_span(cx, cy, rx, ry, rot, y):
    # x-interval of a rotated ellipse on scanline y, or None
    cr = math.cos(rot); sr = math.sin(rot)
    dy = y - cy
    # ((dx*cr+dy*sr)/rx)^2 + ((-dx*sr+dy*cr)/ry)^2 = 1  -> quadratic in dx
    A = (cr / rx) ** 2 + (sr / ry) ** 2
    B = 2 * dy * (cr * sr / (rx * rx) - sr * cr / (ry * ry))
    C = (dy * sr / rx) ** 2 + (dy * cr / ry) ** 2 - 1
    disc = B * B - 4 * A * C
    if disc < 0:
        return None
    sq = math.sqrt(disc)
    return (cx + (-B - sq) / (2 * A), cx + (-B + sq) / (2 * A))


def ellipse(cx, cy, rx, ry, col, alpha=1.0, rot=0.0, col2=None):
    cx *= SS; cy *= SS; rx *= SS; ry *= SS
    ext = math.sqrt(rx * rx + ry * ry)
    y0 = max(0, int(cy - ext)); y1 = min(H - 1, int(cy + ext))
    for y in range(y0, y1 + 1):
        iv = _ellipse_span(cx, cy, rx, ry, rot, y)
        if iv is None:
            continue
        c = col
        if col2 is not None:
            c = lerp_col(col, col2, 0.5 + 0.5 * (y - cy) / max(1.0, ext))
        span(iv[0], iv[1], y, c, alpha)


def ring(cx, cy, rx, ry, thick, col, alpha=1.0, rot=0.0, a0=None, a1=None):
    cx *= SS; cy *= SS; rx *= SS; ry *= SS; t = thick * SS / 2
    ext = math.sqrt(rx * rx + ry * ry) + t
    y0 = max(0, int(cy - ext)); y1 = min(H - 1, int(cy + ext))
    irx = max(1.0, rx - t); iry = max(1.0, ry - t)
    for y in range(y0, y1 + 1):
        outer = _ellipse_span(cx, cy, rx + t, ry + t, rot, y)
        if outer is None:
            continue
        inner = _ellipse_span(cx, cy, irx, iry, rot, y)
        if inner is None:
            span(outer[0], outer[1], y, col, alpha)
        else:
            span(outer[0], inner[0], y, col, alpha)
            span(inner[1], outer[1], y, col, alpha)


def polygon(pts, col, alpha=1.0, col2=None):
    P = [(x * SS, y * SS) for x, y in pts]
    ys = [p[1] for p in P]
    y0 = max(0, int(min(ys))); y1 = min(H - 1, int(max(ys)))
    top = min(ys); height = max(1.0, max(ys) - top)
    n = len(P)
    for y in range(y0, y1 + 1):
        xs = []
        for i in range(n):
            x_a, y_a = P[i]
            x_b, y_b = P[(i + 1) % n]
            if (y_a <= y < y_b) or (y_b <= y < y_a):
                xs.append(x_a + (y - y_a) * (x_b - x_a) / (y_b - y_a))
        xs.sort()
        c = col if col2 is None else lerp_col(col, col2, (y - top) / height)
        for i in range(0, len(xs) - 1, 2):
            span(xs[i], xs[i + 1], y, c, alpha)


def capsule(x1, y1, x2, y2, r, col, alpha=1.0):
    vx = x2 - x1; vy = y2 - y1
    L = math.hypot(vx, vy) or 1.0
    nx = -vy / L * r; ny = vx / L * r
    polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
             (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)], col, alpha)
    ellipse(x1, y1, r, r, col, alpha)
    ellipse(x2, y2, r, r, col, alpha)


def polyline(pts, r, col, alpha=1.0):
    for i in range(len(pts) - 1):
        capsule(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], r, col, alpha)


def bezier(p0, p1, p2, p3, steps=40):
    pts = []
    for i in range(steps + 1):
        t = i / steps; u = 1 - t
        pts.append((u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                    u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]))
    return pts


def rrect(x, y, w, h, r, col, alpha=1.0, col2=None):
    polygon([(x + r, y), (x + w - r, y), (x + w, y + r), (x + w, y + h - r),
             (x + w - r, y + h), (x + r, y + h), (x, y + h - r), (x, y + r)],
            col, alpha, col2)
    for cx, cy in ((x + r, y + r), (x + w - r, y + r), (x + r, y + h - r), (x + w - r, y + h - r)):
        ellipse(cx, cy, r, r, col, alpha)


def outline_ellipse(cx, cy, rx, ry, col, thick=5, rot=0.0, alpha=1.0):
    ring(cx, cy, rx, ry, thick, col, alpha, rot)


INK = (43, 32, 54)


# ---------------------------------------------------------------- scene
def background():
    top = (16, 22, 58); mid = (35, 42, 92); bot = (74, 52, 110)
    for y in range(H):
        t = y / H
        c = lerp_col(top, mid, t * 2) if t < 0.5 else lerp_col(mid, bot, t * 2 - 1)
        row = bytes(c) * W
        BUF[y * W * 3:(y + 1) * W * 3] = row
    # nebula washes
    ellipse(180, 150, 300, 130, (70, 90, 180), 0.20, -0.4)
    ellipse(880, 860, 320, 150, (150, 70, 160), 0.16, 0.3)
    ellipse(120, 880, 260, 120, (40, 130, 170), 0.14, 0.2)
    # deterministic stars
    seed = 987654321
    for _ in range(340):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        x = seed % 1024
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        y = seed % 1024
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        r = 1.0 + (seed % 3) * 0.8
        warm = seed % 5 == 0
        ellipse(x, y, r, r, (255, 232, 180) if warm else (225, 238, 255), 0.9)
        if seed % 17 == 0:
            capsule(x - 7, y, x + 7, y, 1.1, (200, 225, 255), 0.55)
            capsule(x, y - 7, x, y + 7, 1.1, (200, 225, 255), 0.55)


def window_and_earth():
    cx, cy, R = 712, 352, 318
    # station wall plate behind window
    ellipse(cx, cy, R + 46, R + 46, (88, 98, 128))
    ellipse(cx, cy, R + 46, R + 46, (120, 132, 165), 0.55)
    ring(cx, cy, R + 34, R + 34, 16, (58, 66, 92))
    ring(cx, cy, R + 18, R + 18, 20, (176, 188, 214))
    ring(cx, cy, R + 6, R + 6, 10, (96, 108, 140))
    # space inside window (everything in here clipped to the glass)
    global CLIP
    CLIP = (cx * SS, cy * SS, R * SS)
    ellipse(cx, cy, R, R, (10, 18, 48), 1.0, 0, (30, 44, 96))
    seed = 424242
    for _ in range(130):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        ang = (seed % 628) / 100.0
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        rad = (seed % 1000) / 1000.0 * (R - 14)
        x = cx + math.cos(ang) * rad; y = cy + math.sin(ang) * rad
        ellipse(x, y, 1.6, 1.6, (230, 242, 255), 0.95)
    # Earth: big blue limb filling lower window
    ex, ey, er = cx + 30, cy + 430, 470
    ellipse(ex, ey, er, er, (38, 110, 205), 1.0, 0, (16, 62, 150))
    # continents (clipped visually by staying inside window arc area)
    for (x, y, rx, ry, rot) in [(560, 470, 95, 42, -0.4), (700, 520, 120, 52, 0.25),
                                 (850, 455, 80, 38, 0.5), (640, 585, 90, 40, -0.2),
                                 (820, 575, 70, 34, 0.1), (500, 555, 55, 28, 0.4)]:
        ellipse(x, y, rx, ry, (64, 178, 105), 0.95, rot)
        ellipse(x - rx * 0.25, y - ry * 0.3, rx * 0.55, ry * 0.55, (96, 205, 125), 0.9, rot)
    # cloud swirls
    for (x, y, rx, ry, rot) in [(590, 438, 78, 14, -0.25), (770, 492, 96, 16, 0.18),
                                 (660, 552, 84, 14, -0.1), (880, 532, 62, 12, 0.35),
                                 (530, 508, 50, 11, 0.2), (720, 428, 60, 12, 0.1)]:
        ellipse(x, y, rx, ry, (245, 250, 255), 0.55, rot)
    # atmosphere glow along the limb (arc of the Earth circle)
    arc = [(ex + math.cos(a) * (er + 3), ey + math.sin(a) * (er + 3))
           for a in [math.radians(d) for d in range(-158, -21, 1)]]
    polyline(arc, 6, (86, 158, 222))
    arc = [(ex + math.cos(a) * (er - 7), ey + math.sin(a) * (er - 7))
           for a in [math.radians(d) for d in range(-156, -23, 1)]]
    polyline(arc, 3.5, (165, 218, 248))
    # moon
    ellipse(505, 150, 34, 34, (232, 236, 245))
    ellipse(493, 140, 8, 8, (196, 202, 216))
    ellipse(516, 162, 6, 6, (196, 202, 216))
    ellipse(508, 132, 5, 5, (205, 211, 224))
    CLIP = None
    # re-draw rim + rivets + glass shine
    ring(cx, cy, R + 14, R + 14, 26, (150, 163, 192))
    ring(cx, cy, R + 26, R + 26, 8, (84, 94, 124))
    ring(cx, cy, R + 2, R + 2, 7, (70, 80, 110))
    for i in range(16):
        a = i * math.pi / 8
        x = cx + math.cos(a) * (R + 15); y = cy + math.sin(a) * (R + 15)
        ellipse(x, y, 7, 7, (96, 108, 140))
        ellipse(x - 2, y - 2, 2.6, 2.6, (215, 226, 246))


def station_details():
    # floor / wall panels bottom-left
    polygon([(0, 1024), (0, 830), (430, 760), (700, 1024)], (52, 60, 92))
    polygon([(0, 1024), (0, 880), (400, 815), (620, 1024)], (66, 76, 110))
    for x in range(30, 560, 92):
        capsule(x, 1024, x + 150, 800, 3, (40, 48, 78), 0.8)
    # control panel left with blinking lights
    rrect(36, 560, 150, 210, 18, (70, 82, 118))
    rrect(52, 578, 118, 74, 10, (22, 60, 84))
    polyline([(62, 630), (92, 600), (118, 622), (142, 592), (162, 612)], 4, (90, 240, 200))
    for i, c in enumerate([(255, 96, 96), (255, 205, 80), (110, 235, 150),
                           (110, 190, 255), (255, 150, 220), (255, 205, 80)]):
        ellipse(72 + (i % 3) * 40, 688 + (i // 3) * 42, 11, 11, c)
        ellipse(68 + (i % 3) * 40, 684 + (i // 3) * 42, 4, 4, (255, 255, 255), 0.85)
    # pipe along top-left
    polyline([(0, 66), (300, 66), (392, 130)], 17, (110, 122, 156))
    polyline([(0, 58), (298, 58), (384, 118)], 6, (190, 202, 230), 0.8)
    for x in (70, 180, 290):
        capsule(x, 44, x, 88, 7, (80, 92, 126))
    # warning stripe sticker
    rrect(42, 452, 128, 34, 8, (250, 196, 64))
    for i in range(5):
        polygon([(52 + i * 26, 486), (68 + i * 26, 452), (82 + i * 26, 452), (66 + i * 26, 486)], INK)


ORANGE = (238, 140, 52)
ORANGE_D = (205, 104, 34)
CREAM = (255, 244, 224)
SUIT = (244, 247, 252)
SUIT_SH = (196, 208, 230)
NOODLE = (252, 205, 92)
NOODLE_D = (232, 168, 54)


def corgi():
    # ---- backpack (behind body, left) ----
    rrect(168, 470, 118, 230, 34, (214, 224, 240), 1.0, (160, 176, 205))
    rrect(188, 492, 78, 60, 14, (120, 190, 235))
    ellipse(227, 522, 20, 20, (235, 250, 255), 0.9)
    for i, c in enumerate([(255, 96, 96), (255, 205, 80), (110, 235, 150)]):
        ellipse(202 + i * 26, 596, 9, 9, c)
    capsule(250, 470, 300, 392, 7, (150, 163, 192))          # antenna
    ellipse(304, 386, 13, 13, (255, 96, 96))
    ellipse(300, 382, 4.5, 4.5, (255, 255, 255))
    # air hose backpack -> chest
    polyline(bezier((282, 560), (330, 620), (330, 690), (392, 716)), 13, (150, 163, 192))
    polyline(bezier((282, 560), (330, 620), (330, 690), (392, 716)), 5, (215, 226, 246))

    # ---- kicking legs (short corgi legs in suit) ----
    capsule(360, 790, 292, 884, 40, SUIT)                     # left leg
    capsule(360, 790, 292, 884, 40, SUIT_SH, 0.35)
    ellipse(278, 902, 52, 34, (240, 110, 70), 1.0, -0.5)      # boot
    ellipse(262, 916, 40, 20, (200, 80, 52), 1.0, -0.5)
    capsule(492, 806, 566, 878, 40, SUIT)                     # right leg
    ellipse(592, 892, 54, 34, (240, 110, 70), 1.0, 0.45)
    ellipse(606, 906, 40, 20, (200, 80, 52), 1.0, 0.45)
    capsule(296, 822, 344, 862, 13, (240, 110, 70))           # boot cuffs
    capsule(512, 828, 560, 866, 13, (240, 110, 70))

    # ---- tail nub poking from suit ----
    ellipse(272, 742, 44, 38, ORANGE, 1.0, -0.4)
    ellipse(258, 730, 26, 22, CREAM, 1.0, -0.4)

    # ---- body: round suit torso, tilted, floating ----
    ellipse(428, 668, 168, 178, SUIT, 1.0, -0.10, SUIT_SH)
    ellipse(428, 692, 118, 128, (255, 255, 255), 0.95, -0.10)  # belly panel
    ring(428, 692, 118, 128, 5, (205, 216, 238), 1.0, -0.10)
    # belt
    polyline(bezier((292, 742), (380, 792), (486, 792), (564, 728)), 17, (240, 110, 70))
    rrect(404, 758, 52, 36, 9, (250, 205, 80))
    rrect(418, 768, 24, 16, 5, (214, 160, 40))
    # chest control pack
    rrect(458, 624, 112, 88, 18, (214, 224, 240), 1.0, (168, 184, 212))
    rrect(472, 638, 84, 32, 8, (24, 64, 92))
    polyline([(480, 660), (498, 646), (514, 657), (530, 644), (546, 655)], 4, (90, 240, 200))
    for i, c in enumerate([(255, 96, 96), (255, 205, 80), (110, 235, 150), (110, 190, 255)]):
        ellipse(484 + i * 22, 690, 8, 8, c)
    # paw patch on chest left
    ellipse(348, 646, 30, 30, (64, 110, 205))
    ring(348, 646, 30, 30, 4, (255, 255, 255))
    ellipse(348, 654, 11, 9, (255, 255, 255))
    for dx, dy in ((-14, 638), (-5, 632), (5, 632), (14, 638)):
        ellipse(348 + dx, dy, 5, 6.5, (255, 255, 255))
    # suit seams
    polyline(bezier((310, 580), (340, 680), (340, 770), (372, 828)), 4, (205, 216, 238))
    polyline(bezier((548, 566), (566, 660), (556, 752), (516, 820)), 4, (205, 216, 238))

    # ---- left arm waving / balancing ----
    capsule(300, 600, 196, 520, 38, SUIT)
    capsule(214, 528, 252, 566, 14, (240, 110, 70))
    ellipse(178, 500, 40, 36, ORANGE, 1.0, -0.5)              # paw
    for dx, dy in ((-24, -26), (0, -34), (24, -24)):
        ellipse(178 + dx, 500 + dy, 13, 17, ORANGE, 1.0, dx * 0.02)
        ellipse(178 + dx, 492 + dy, 6, 8, (255, 196, 170))
    ellipse(178, 508, 17, 13, (255, 196, 170))                # paw pad

    # ---- right arm raised holding chopsticks toward mouth ----
    capsule(548, 606, 648, 520, 38, SUIT)
    capsule(598, 566, 636, 528, 14, (240, 110, 70))
    ellipse(664, 502, 38, 34, ORANGE, 1.0, 0.4)
    for dx, dy in ((-20, -24), (4, -30), (24, -16)):
        ellipse(664 + dx, 502 + dy, 12, 16, ORANGE, 1.0, dx * 0.02)


def head():
    hx, hy = 438, 408
    # ears: tall corgi ears
    polygon([(hx - 118, hy - 66), (hx - 168, hy - 238), (hx - 52, hy - 150)], ORANGE_D)
    polygon([(hx - 112, hy - 92), (hx - 142, hy - 204), (hx - 66, hy - 138)], (255, 178, 168))
    polygon([(hx + 104, hy - 78), (hx + 168, hy - 232), (hx + 40, hy - 156)], ORANGE_D)
    polygon([(hx + 98, hy - 102), (hx + 140, hy - 200), (hx + 58, hy - 144)], (255, 178, 168))
    # skull
    ellipse(hx, hy, 148, 132, ORANGE, 1.0, 0, ORANGE_D)
    # white blaze + muzzle
    ellipse(hx + 6, hy + 58, 104, 84, CREAM)
    polygon([(hx - 34, hy - 118), (hx + 40, hy - 118), (hx + 26, hy + 6), (hx - 20, hy + 6)], CREAM)
    ellipse(hx + 4, hy - 96, 40, 34, CREAM)
    # cheek fluff
    ellipse(hx - 128, hy + 52, 44, 56, ORANGE, 1.0, 0.4)
    ellipse(hx + 134, hy + 46, 42, 54, ORANGE, 1.0, -0.4)
    ellipse(hx - 118, hy + 78, 30, 34, CREAM, 1.0, 0.4)
    ellipse(hx + 124, hy + 72, 28, 32, CREAM, 1.0, -0.4)
    # brow dots
    ellipse(hx - 62, hy - 58, 17, 11, CREAM, 0.95, -0.25)
    ellipse(hx + 72, hy - 58, 17, 11, CREAM, 0.95, 0.25)
    # eyes: big, shiny, looking right toward noodles
    for ex in (hx - 60, hx + 70):
        ellipse(ex, hy - 18, 21, 27, (38, 26, 30))
        ellipse(ex + 8, hy - 28, 8, 10, (255, 255, 255))
        ellipse(ex - 6, hy - 4, 4.5, 5.5, (255, 255, 255), 0.9)
    # happy raised brows
    polyline(bezier((hx - 88, hy - 52), (hx - 64, hy - 70), (hx - 40, hy - 68), (hx - 30, hy - 54)), 6, ORANGE_D)
    polyline(bezier((hx + 42, hy - 54), (hx + 62, hy - 72), (hx + 88, hy - 70), (hx + 98, hy - 54)), 6, ORANGE_D)
    # nose
    ellipse(hx + 8, hy + 42, 27, 19, (52, 34, 40))
    ellipse(hx - 2, hy + 34, 9, 6, (255, 255, 255), 0.75, -0.4)
    # open slurping mouth (noodle goes in here)
    ellipse(hx + 34, hy + 92, 40, 34, (122, 44, 52))
    ellipse(hx + 34, hy + 108, 28, 17, (246, 120, 138))       # tongue
    ellipse(hx + 12, hy + 70, 15, 10, (255, 255, 255))         # tooth
    polyline(bezier((hx - 52, hy + 66), (hx - 30, hy + 96), (hx - 2, hy + 104), (hx + 8, hy + 96)), 6, (150, 84, 44))
    # blush
    ellipse(hx - 96, hy + 44, 24, 13, (255, 150, 140), 0.65, -0.2)
    ellipse(hx + 112, hy + 40, 22, 12, (255, 150, 140), 0.65, 0.2)
    # helmet glass dome + collar
    ring(hx + 4, hy - 6, 196, 196, 7, (175, 225, 255), 0.85)
    ellipse(hx + 4, hy - 6, 196, 196, (170, 220, 255), 0.10)
    polyline(bezier((hx - 150, hy - 110), (hx - 96, hy - 188), (hx + 10, hy - 204), (hx + 96, hy - 168)), 6, (255, 255, 255), 0.35)
    polyline(bezier((hx - 168, hy - 40), (hx - 140, hy - 118), (hx - 84, hy - 168), (hx - 20, hy - 186)), 4, (255, 255, 255), 0.35)
    ellipse(hx + 158, hy + 96, 16, 30, (255, 255, 255), 0.28, -0.5)
    # collar ring under helmet
    polyline(bezier((hx - 150, hy + 150), (hx - 60, hy + 196), (hx + 80, hy + 196), (hx + 158, hy + 142)), 26, (214, 224, 240))
    polyline(bezier((hx - 150, hy + 142), (hx - 60, hy + 186), (hx + 80, hy + 186), (hx + 158, hy + 134)), 7, (255, 255, 255), 0.8)
    ellipse(hx + 4, hy + 192, 17, 17, (250, 205, 80))
    ellipse(hx + 4, hy + 192, 9, 9, (240, 110, 70))


def ramen():
    # floating cup, lower right of corgi, tilted in zero-g
    cx, cy = 742, 724
    # cup shadow-side body (trapezoid) + rim + broth
    polygon([(cx - 118, cy - 66), (cx + 118, cy - 92), (cx + 82, cy + 118), (cx - 78, cy + 128)],
            (246, 248, 252), 1.0, (196, 208, 230))
    polygon([(cx + 30, cy - 84), (cx + 118, cy - 92), (cx + 82, cy + 118), (cx + 22, cy + 122)],
            (205, 216, 238), 0.75)
    # red stripe + label
    polygon([(cx - 106, cy - 6), (cx + 108, cy - 32), (cx + 100, cy + 26), (cx - 98, cy + 48)],
            (232, 72, 72))
    ellipse(cx - 6, cy + 72, 44, 30, (250, 205, 80))
    ellipse(cx - 6, cy + 72, 34, 22, (255, 244, 224))
    # tiny paw on label
    ellipse(cx - 6, cy + 78, 11, 8, (232, 72, 72))
    for dx, dy in ((-14, 62), (-5, 57), (5, 57), (14, 62)):
        ellipse(cx - 6 + dx, dy + cy, 5, 6, (232, 72, 72))
    # rim + broth surface
    ellipse(cx, cy - 80, 122, 34, (255, 255, 255))
    ellipse(cx, cy - 80, 108, 27, (244, 164, 62))
    ellipse(cx - 20, cy - 84, 74, 18, (252, 190, 92))
    # toppings: egg half, narutomaki, greens, chili
    ellipse(cx - 62, cy - 86, 30, 15, (255, 252, 244))
    ellipse(cx - 62, cy - 88, 15, 9, (250, 170, 40))
    ellipse(cx + 58, cy - 90, 24, 13, (255, 240, 246))
    ring(cx + 58, cy - 90, 11, 6, 4, (246, 120, 168))
    for dx, dy in ((-16, -74), (16, -70), (38, -78), (-38, -68)):
        ellipse(cx + dx, cy + dy, 9, 5, (84, 190, 96), 1.0, dx * 0.03)
    for dx, dy in ((2, -92), (-88, -76), (84, -80)):
        ellipse(cx + dx, cy + dy, 6, 4, (220, 60, 50), 1.0, 0.4)
    # noodle mound in cup
    for i in range(5):
        y = cy - 92 + i * 7
        pts = [(cx - 88 + j * 22, y + (5 if j % 2 else -3)) for j in range(9)]
        polyline(pts, 5.5, NOODLE if i % 2 else NOODLE_D)

    # lifted noodle bundle: wavy strands cup -> chopsticks -> mouth
    mouth = (472, 500)
    for k in range(7):
        off = (k - 3) * 13
        pts = []
        for j in range(25):
            t = j / 24
            x = (cx - 30 + off) * (1 - t) + (812 + off * 0.4) * t + math.sin(t * 9 + k * 1.7) * 16 * math.sin(t * math.pi)
            y = (cy - 96) * (1 - t) + 596 * t - math.sin(t * math.pi) * 46
            pts.append((x, y))
        polyline(pts, 5, NOODLE if k % 2 else NOODLE_D)
    for k in range(6):
        off = (k - 2.5) * 11
        pts = bezier((806 + off * 0.5, 596), (700 + off, 470),
                     (560 + off * 1.6, 452), (mouth[0] + off * 0.5, mouth[1]), 40)
        polyline(pts, 5, NOODLE_D if k % 2 else NOODLE)
    # chopsticks on top of the noodles, paw gripping them
    capsule(656, 494, 810, 616, 8, (146, 92, 52))
    capsule(680, 476, 832, 592, 8, (178, 118, 66))
    capsule(656, 494, 714, 542, 8.5, (232, 72, 72))
    capsule(680, 476, 736, 518, 8.5, (232, 72, 72))
    ellipse(666, 500, 37, 33, ORANGE, 1.0, 0.4)
    for dx, dy in ((-20, -24), (4, -30), (24, -16)):
        ellipse(666 + dx, 500 + dy, 12, 16, ORANGE, 1.0, dx * 0.02)
        ellipse(666 + dx, 492 + dy, 6, 8, (255, 196, 170))
    ellipse(662, 508, 15, 12, (255, 196, 170))

    # one runaway strand escaping upward with a droplet
    pts = bezier((700, 640), (760, 470), (660, 330), (742, 218), 44)
    polyline(pts, 5.5, NOODLE)
    ellipse(742, 208, 13, 17, (244, 164, 62))
    ellipse(737, 200, 4.5, 6, (255, 255, 255), 0.9)

    # broth droplets floating everywhere (zero-g comedy)
    drops = [(600, 380, 15), (846, 470, 12), (566, 612, 11), (892, 640, 16),
             (330, 250, 12), (700, 300, 10), (920, 830, 13), (250, 640, 10),
             (640, 860, 12), (820, 905, 10), (470, 210, 9), (150, 350, 11)]
    for x, y, r in drops:
        ellipse(x, y, r, r * 1.18, (244, 164, 62), 0.95)
        ellipse(x - r * 0.35, y - r * 0.45, r * 0.32, r * 0.4, (255, 255, 255), 0.95)
    # floating peas + chili + egg slice escaping
    for x, y in [(618, 452), (874, 556), (540, 700), (300, 360), (908, 740)]:
        ellipse(x, y, 11, 11, (96, 205, 110))
        ellipse(x - 4, y - 4, 4, 4, (220, 255, 220))
    ellipse(866, 372, 26, 15, (255, 252, 244), 1.0, 0.5)
    ellipse(866, 372, 13, 8, (250, 170, 40), 1.0, 0.5)
    # steam curls (they drift sideways in space)
    for (x, y, s) in [(640, 590, 1.0), (830, 560, 0.8)]:
        pts = bezier((x, y), (x - 34 * s, y - 44 * s), (x + 30 * s, y - 84 * s), (x - 8 * s, y - 128 * s), 32)
        polyline(pts, 6, (255, 255, 255), 0.45)


FONT = {
    "S": ["01110", "10001", "10000", "01110", "00001", "10001", "01110"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "!": ["00100", "00100", "00100", "00100", "00100", "00000", "00100"],
}


def speech_bubble():
    # comic bubble top-left: SLURP!
    ellipse(188, 168, 150, 80, (255, 255, 255))
    ring(188, 168, 150, 80, 6, INK)
    polygon([(300, 232), (372, 318), (252, 248)], (255, 255, 255))
    capsule(300, 232, 372, 318, 4, INK)
    capsule(372, 318, 252, 248, 4, INK)
    ellipse(188, 168, 142, 72, (255, 255, 255))
    word = "SLURP!"
    cell = 8
    tw = len(word) * 6 * cell - cell
    x0 = 188 - tw // 2; y0 = 168 - 7 * cell // 2
    for ci, ch in enumerate(word):
        for r, row in enumerate(FONT[ch]):
            for c, bit in enumerate(row):
                if bit == "1":
                    x = x0 + (ci * 6 + c) * cell
                    y = y0 + r * cell
                    polygon([(x, y), (x + cell - 1, y), (x + cell - 1, y + cell - 1), (x, y + cell - 1)],
                            (232, 72, 72))


def render():
    background()
    station_details()
    window_and_earth()
    corgi()
    head()
    ramen()
    speech_bubble()
    # soft vignette
    for i in range(12):
        ring(512, 512, 740 - i * 9, 740 - i * 9, 16, (8, 10, 34), 0.045)


def write_png(path):
    out_w = out_h = 1024
    raw = bytearray()
    for y in range(out_h):
        raw.append(0)
        sy = y * SS
        for x in range(out_w):
            sx = x * SS
            r = g = b = 0
            for dy in range(SS):
                base = ((sy + dy) * W + sx) * 3
                for dx in range(SS):
                    i = base + dx * 3
                    r += BUF[i]; g += BUF[i + 1]; b += BUF[i + 2]
            n = SS * SS
            raw += bytes((r // n, g // n, b // n))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", out_w, out_h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)
    os.chmod(path, 0o644)


def main():
    render()
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    if not os.path.isdir(out_dir):
        out_dir = os.path.dirname(os.path.abspath(__file__))
    write_png(os.path.join(out_dir, "entry.png"))


if __name__ == "__main__":
    sys.exit(main())
