"""Carrier Tone — TETRAPOD's 1997 sleeve, rendered from scratch in Python.

The dawn sea from `make_album_cover.py` glows on an old CRT monitor. The paste-up
(monitor, taped title strips) is then printed the way a small label would have
done it in 1997: separated into two spot inks (navy + dawn orange), screened into
rotated halftone dots, and pressed onto off-white stock with Beer-Lambert overprint,
plus faint fuser-roller streaks. No photos, no image models.

Usage:
    python3 make_carrier_tone.py              # -> carrier_tone.png (2048 x 2048)
    python3 make_carrier_tone.py --size 1024
"""

import argparse
import math
import os
import sys

import numpy as np
import skia
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter, map_coordinates

from make_album_cover import (mask_from_path, render_scene, smoothstep, srgb_to_lin,
                              text_path)

SEED = 1997
FONT_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_TITLE = "/usr/share/fonts/opentype/inter/InterDisplay-Light.otf"

R_MIN, R_MAX = 18.0, 242.0
PAPER = np.array([236, 233, 222], np.float32) / 255.0      # uncoated off-white
INK_NAVY = np.array([38, 58, 118], np.float32) / 255.0     # spot ink 1
INK_ORANGE = np.array([238, 128, 62], np.float32) / 255.0  # spot ink 2


def lin_to_srgb(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def tonemap(lin):
    x = np.maximum(lin, 0)
    return (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)


# ---------------------------------------------------------------- the monitor
def rrect(l, t, r, b, rad):
    p = skia.Path()
    p.addRRect(skia.RRect.MakeRectXY(skia.Rect(l, t, r, b), rad, rad))
    return p


def bevel_shade(mask, bevel_px, light=(-0.55, -0.65, 0.52)):
    """3D surface normals from a distance-transform bevel; Lambert shading."""
    d = distance_transform_edt(mask > 0.5).astype(np.float32)
    t = np.clip(d / bevel_px, 0, 1)
    height = gaussian_filter(np.sqrt(np.clip(1 - (1 - t) ** 2, 0, 1)), 1.5)
    gy, gx = np.gradient(height)
    k = bevel_px * 0.5
    nx, ny, nz = -gx * k, -gy * k, np.ones_like(gx)
    n = np.sqrt(nx * nx + ny * ny + nz * nz)
    lx, ly, lz = np.array(light) / np.linalg.norm(light)
    lam = np.clip((nx * lx + ny * ly + nz * lz) / n, 0, 1)
    return lam


def render_paste_up(N, rng):
    s = N / 2048.0
    H = W = N
    img = np.ones((H, W, 3), np.float32) * srgb_to_lin((236, 233, 222))

    # Monitor geometry (a beige 1990s 15-inch CRT, seen straight on).
    cx = W * 0.5
    body = rrect(cx - 640 * s, 300 * s, cx + 640 * s, 1330 * s, 70 * s)
    bezel_in = rrect(cx - 545 * s, 385 * s, cx + 545 * s, 1205 * s, 46 * s)
    stand = skia.Path()
    stand.moveTo(cx - 260 * s, 1320 * s)
    stand.lineTo(cx + 260 * s, 1320 * s)
    stand.lineTo(cx + 360 * s, 1430 * s)
    stand.lineTo(cx - 360 * s, 1430 * s)
    stand.close()
    foot = rrect(cx - 400 * s, 1420 * s, cx + 400 * s, 1470 * s, 14 * s)

    # soft contact shadow on the table
    sh = mask_from_path(rrect(cx - 430 * s, 1450 * s, cx + 430 * s, 1490 * s, 20 * s), W, H)
    sh = gaussian_filter(sh, 22 * s)
    img *= (1 - 0.45 * sh)[..., None]

    plastic = srgb_to_lin((168, 160, 142))
    for path, bevel, dim in [(foot, 10 * s, 0.78), (stand, 14 * s, 0.72), (body, 40 * s, 1.0)]:
        m = mask_from_path(path, W, H)
        lam = bevel_shade(m, bevel)
        col = plastic[None, None, :] * (0.25 + 0.8 * lam[..., None]) * dim
        img = img * (1 - m[..., None]) + col * m[..., None]

    # recessed bezel: inner shadow
    inner = mask_from_path(bezel_in, W, H)
    lam = bevel_shade(inner, 22 * s, light=(0.55, 0.65, 0.5))   # light from the other side = recess
    img = img * (1 - inner[..., None]) + (plastic * 0.55)[None, None, :] * (0.4 + 0.6 * lam[..., None]) * inner[..., None]

    # vents and a power LED on the chin
    for i in range(14):
        x0 = cx - 520 * s + i * 22 * s
        v = mask_from_path(rrect(x0, 1250 * s, x0 + 9 * s, 1290 * s, 4 * s), W, H)
        img *= (1 - 0.45 * v)[..., None]
    led = mask_from_path(rrect(cx + 470 * s, 1262 * s, cx + 500 * s, 1274 * s, 6 * s), W, H)
    img = img * (1 - led[..., None]) + srgb_to_lin((120, 230, 120))[None, None] * led[..., None]

    # ---- the tube: dawn sea through a curved glass with scanlines
    scr_l, scr_t, scr_r, scr_b = cx - 500 * s, 425 * s, cx + 500 * s, 1165 * s
    screen_path = rrect(scr_l, scr_t, scr_r, scr_b, 60 * s)
    sm = mask_from_path(screen_path, W, H)

    scene_n = int(1024 * s) if s < 1 else 1024
    scene = render_scene(scene_n, np.random.default_rng(2937))
    # crop the interesting band of the beach picture (4:3 like a tube)
    sh_, sw_ = scene.shape[:2]
    crop_t, crop_b = int(sh_ * 0.14), int(sh_ * 0.86)
    crop_l, crop_r = int(sw_ * 0.02), int(sw_ * 0.98)

    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    u = (xx - (scr_l + scr_r) / 2) / ((scr_r - scr_l) / 2)    # -1..1
    v = (yy - (scr_t + scr_b) / 2) / ((scr_b - scr_t) / 2)
    r2 = u * u + v * v
    k = 0.08                                                 # barrel distortion
    ud, vd = u * (1 + k * r2), v * (1 + k * r2)
    src_x = crop_l + (ud + 1) / 2 * (crop_r - crop_l)
    src_y = crop_t + (vd + 1) / 2 * (crop_b - crop_t)
    pic = np.stack([map_coordinates(scene[..., c], [src_y, src_x], order=1, mode="nearest")
                    for c in range(3)], -1)

    # raster lines: 240 visible lines across the tube height
    line = (vd + 1) / 2 * 120.0
    scan = 0.45 + 0.55 * np.cos(np.pi * line) ** 2
    pic *= scan[..., None]
    # phosphor bloom and edge falloff of the tube
    bloom = gaussian_filter(pic, (10 * s, 10 * s, 0))
    pic = pic * 0.9 + bloom * 0.35
    pic *= (1 - 0.55 * smoothstep(0.55, 1.35, r2))[..., None]
    # specular highlight of the curved glass (top-left)
    spec = np.exp(-(((u + 0.5) / 0.45) ** 2 + ((v + 0.7) / 0.12) ** 2)) * 0.08
    pic += spec[..., None]
    img = img * (1 - sm[..., None]) + pic * sm[..., None]
    return img


# ---------------------------------------------------------------- 2-ink separation
def separate_two_inks(srgb):
    """Least-squares split of an RGB image into two spot-ink optical densities."""
    eps = 1e-3
    t = -np.log(np.clip(srgb, eps, 1) / PAPER)                   # target OD per channel
    a = -np.log(INK_NAVY / PAPER)
    b = -np.log(INK_ORANGE / PAPER)
    aa, bb, ab = a @ a, b @ b, a @ b
    ta, tb = t @ a, t @ b
    det = aa * bb - ab * ab
    x = (ta * bb - tb * ab) / det
    y = (tb * aa - ta * ab) / det
    # if one ink goes negative, fall back to the other ink alone
    x1 = np.clip(ta / aa, 0, None)
    y1 = np.clip(tb / bb, 0, None)
    neg_x, neg_y = x < 0, y < 0
    x = np.where(neg_x, 0, np.where(neg_y, x1, x))
    y = np.where(neg_y, 0, np.where(neg_x, y1, y))
    return np.clip(x, 0, 1.0), np.clip(y, 0, 1.0), a, b


def c2_tapered_halftone(alpha, period, angle_deg):
    h, w = alpha.shape
    ca, sa = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u = (xx * ca + yy * sa) / period
    v = (-xx * sa + yy * ca) / period
    dist = np.hypot((u - np.floor(u)) - 0.5, (v - np.floor(v)) - 0.5)
    t = np.clip(alpha, 0.0, 1.0)
    smooth_t = t * t * t * (t * (t * 6.0 - 15.0) + 10.0)
    dot_r = np.sqrt(smooth_t * 0.88 / math.pi) * 1.12
    aa = max(0.9 / period, 0.04)
    return np.clip((dot_r - dist) / aa + 0.5, 0.0, 1.0)


# ---------------------------------------------------------------- paste-up type
def tape_and_type(N, rng):
    """Solid (unscreened) line-art plates: masking tape strips and the type on them."""
    s = N / 2048.0
    W = H = N
    tape = np.zeros((H, W), np.float32)
    navy_line = np.zeros((H, W), np.float32)
    orange_line = np.zeros((H, W), np.float32)

    def place(path, angle, pivot):
        m = skia.Matrix()
        m.setRotate(angle, *pivot)
        path.transform(m)
        return path

    # title strip, lower left, slightly crooked
    strip = rrect(150 * s, 1610 * s, 1010 * s, 1745 * s, 3 * s)
    pv = (580 * s, 1677 * s)
    tape = np.maximum(tape, mask_from_path(place(strip, -2.2, pv), W, H))
    title = text_path(FONT_TITLE, "carrier tone", 92 * s, 0, 1712 * s, tracking=0.01)
    b = title.computeTightBounds()
    title.offset(200 * s - b.left(), 0)
    navy_line = np.maximum(navy_line, mask_from_path(place(title, -2.2, pv), W, H))

    # artist strip, typed on a label maker / typewriter
    strip2 = rrect(170 * s, 1790 * s, 640 * s, 1860 * s, 3 * s)
    pv2 = (405 * s, 1825 * s)
    tape = np.maximum(tape, mask_from_path(place(strip2, 1.4, pv2), W, H))
    artist = text_path(FONT_MONO, "TETRAPOD", 40 * s, 0, 1840 * s, tracking=0.25)
    b = artist.computeTightBounds()
    artist.offset(205 * s - b.left(), 0)
    navy_line = np.maximum(navy_line, mask_from_path(place(artist, 1.4, pv2), W, H))

    # catalogue number top right, straight onto the paper in orange
    cat = text_path(FONT_MONO, "TTP-08 / 1997 / 33 1/3", 26 * s, 0, 150 * s, tracking=0.08)
    b = cat.computeTightBounds()
    cat.offset(W - 140 * s - b.right(), 0)
    orange_line = np.maximum(orange_line, mask_from_path(cat, W, H))

    # a strip of tape holding the monitor picture onto the board (top corner)
    corner = rrect(1420 * s, 250 * s, 1760 * s, 330 * s, 3 * s)
    tape = np.maximum(tape, mask_from_path(place(corner, 34, (1590 * s, 290 * s)), W, H))

    # printer's crop marks in the corners
    for (x, y, dx, dy) in [(90, 90, 1, 1), (1958, 90, -1, 1), (90, 1958, 1, -1), (1958, 1958, -1, -1)]:
        p = skia.Path()
        p.addRect(skia.Rect(min(x, x + dx * 50) * s, (y - 1) * s, max(x, x + dx * 50) * s, (y + 1) * s))
        p.addRect(skia.Rect((x - 1) * s, min(y, y + dy * 50) * s, (x + 1) * s, max(y, y + dy * 50) * s))
        navy_line = np.maximum(navy_line, mask_from_path(p, W, H) * 0.9)
    return tape, navy_line, orange_line


# ---------------------------------------------------------------- print
def print_sheet(paste_lin, N, rng):
    s = N / 2048.0
    H = W = N
    srgb = lin_to_srgb(tonemap(paste_lin * 1.05))
    cov_navy, cov_orange, od_navy, od_orange = separate_two_inks(srgb)

    tape, navy_line, orange_line = tape_and_type(N, rng)
    # tape is translucent: it prints as a faint orange tint with darker edges
    tape_edge = np.clip(tape - gaussian_filter(tape, 2.5 * s), 0, 1)
    cov_orange = np.maximum(cov_orange, tape * 0.16 + tape_edge * 0.5)
    cov_navy = cov_navy * (1 - tape * 0.25)

    # Screen each ink at its own angle (coarse ~45 lpi at 2048 px for 12" sleeve)
    period = 11.0 * s
    dots_navy = c2_tapered_halftone(cov_navy, period, 15.0)
    dots_orange = c2_tapered_halftone(cov_orange, period, 75.0)
    # solid line art goes on top of the screened plates
    dots_navy = np.maximum(dots_navy, navy_line)
    dots_orange = np.maximum(dots_orange, orange_line)

    # slight misregistration of the orange plate
    dots_orange = np.roll(dots_orange, (int(3 * s), int(-2 * s)), axis=(0, 1))

    # paper fibre and toner/ink starvation
    fibre = gaussian_filter(rng.standard_normal((H, W)).astype(np.float32), 1.0 * s)
    blotch = gaussian_filter(rng.standard_normal((H, W)).astype(np.float32), 30 * s)
    blotch /= blotch.std() + 1e-6
    starve = np.clip(0.93 + 0.04 * blotch + 0.05 * fibre, 0.75, 1.0)
    # hot fuser roller: faint vertical streaks
    xs = np.arange(W, dtype=np.float32)
    streak = gaussian_filter(rng.standard_normal(W).astype(np.float32), 40 * s)
    streak = 1 + 0.012 * streak / (streak.std() + 1e-6)

    od = (dots_navy * starve)[..., None] * od_navy + (dots_orange * starve)[..., None] * od_orange
    paper = PAPER[None, None, :] * (1 + 0.012 * fibre)[..., None] * streak[None, :, None]
    out = paper * np.exp(-od)
    out = gaussian_filter(out, (0.5 * s, 0.5 * s, 0))          # ink spread
    out = out * 255.0
    return np.clip(out, R_MIN, R_MAX)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "carrier_tone.png"))
    args = ap.parse_args()
    rng = np.random.default_rng(SEED)
    paste = render_paste_up(args.size, rng)
    out = print_sheet(paste, args.size, rng)
    assert out.min() >= R_MIN and out.max() <= R_MAX
    Image.fromarray(np.round(out).astype(np.uint8)).save(args.out, optimize=True)
    print(f"saved {args.out}  min={out.min():.1f} max={out.max():.1f}")


if __name__ == "__main__":
    sys.exit(main())
