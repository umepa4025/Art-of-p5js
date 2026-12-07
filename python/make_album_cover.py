"""朝凪 (Asanagi) — a 1990s indie album sleeve rendered from scratch in Python.

写真は一枚も使わず、空・防波堤・海・砂浜を数式とベクター図形だけで組み立て、
最後に 90 年代のフィルム写真（ハレーション・粒子・S 字トーン）として仕上げる。

Usage:
    python3 make_album_cover.py            # -> asanagi.png (2048 x 2048)
    python3 make_album_cover.py --size 1024
"""

import argparse
import math
import os
import sys

import numpy as np
import skia
import uharfbuzz as hb
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates

SEED = 2937
FONT_DIR = "/usr/share/fonts/opentype/inter"
FONT_TITLE = os.path.join(FONT_DIR, "InterDisplay-Light.otf")
FONT_SMALL = os.path.join(FONT_DIR, "Inter-Medium.otf")

# Reflectance limits of a real C-type print: never pure 0 or 255.
R_MIN, R_MAX = 18.0, 242.0


# ---------------------------------------------------------------- helpers
def lerp(a, b, t):
    return a + (b - a) * t


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def srgb_to_lin(c):
    c = np.asarray(c, dtype=np.float32) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def ramp(t, stops):
    """Piecewise-linear colour ramp in linear light. stops: [(pos, (r,g,b)), ...]"""
    t = np.clip(t, 0.0, 1.0)
    pos = np.array([s[0] for s in stops], dtype=np.float32)
    cols = np.stack([srgb_to_lin(s[1]) for s in stops])
    out = np.empty(t.shape + (3,), dtype=np.float32)
    for c in range(3):
        out[..., c] = np.interp(t, pos, cols[:, c])
    return out


def noise_tex(rng, n, sigma_y, sigma_x):
    """Tileable anisotropic noise, normalised to zero mean / unit std."""
    f = gaussian_filter(rng.standard_normal((n, n)).astype(np.float32),
                        (sigma_y, sigma_x), mode="wrap")
    return (f - f.mean()) / (f.std() + 1e-6)


def sample(tex, u, v):
    """Bilinear wrap sampling of a square texture at (u, v) in texels."""
    n = tex.shape[0]
    u, v = np.broadcast_arrays(u, v)
    return map_coordinates(tex, [np.mod(v, n), np.mod(u, n)], order=1, mode="wrap")


def mask_from_path(path, w, h):
    surf = skia.Surface(w, h)
    c = surf.getCanvas()
    c.clear(skia.ColorTRANSPARENT)
    c.drawPath(path, skia.Paint(AntiAlias=True, Color=skia.ColorWHITE))
    return surf.makeImageSnapshot().toarray()[..., 3].astype(np.float32) / 255.0


# ---------------------------------------------------------------- sky
def render_sky(H, W, hy, rng):
    y = np.arange(H, dtype=np.float32)[:, None] / hy  # 0 top, 1 horizon
    t = np.broadcast_to(y, (H, W))
    sky = ramp(t, [
        (0.00, (232, 180, 142)),   # pale peach at the top
        (0.35, (238, 168, 112)),
        (0.62, (236, 140, 80)),    # deep orange
        (0.82, (236, 128, 84)),
        (0.93, (226, 112, 98)),    # salmon glow just above the cloud bank
        (1.00, (214, 106, 104)),
    ]).copy()

    # Low stratus bank: soft horizontal streaks, darker and cooler.
    xs = np.arange(W, dtype=np.float32)[None, :]
    streak = noise_tex(rng, 1024, 1.2, 60.0)
    u = xs * 0.5 + 0 * y
    band = np.zeros((H, W), np.float32)
    for centre, width, strength, off in [(0.86, 0.045, 0.55, 0), (0.92, 0.02, 0.35, 300),
                                         (0.965, 0.018, 0.45, 600), (0.80, 0.03, 0.22, 900)]:
        prof = np.exp(-((y - centre) / width) ** 2)
        wob = sample(streak, u + off, y * 220.0 + off)
        band += strength * prof * np.clip(0.55 + 0.45 * wob, 0, 1.4)
    cloud_col = srgb_to_lin((120, 88, 104))
    k = np.clip(band, 0, 0.85)[..., None]
    sky = sky * (1 - k) + cloud_col * k
    # thin bright salmon rift between the banks
    rift = np.exp(-((y - 0.945) / 0.008) ** 2) * (0.6 + 0.4 * sample(streak, u + 77, y * 300))
    sky += rift[..., None] * srgb_to_lin((250, 120, 110)) * 0.35
    return sky * 0.95


# ---------------------------------------------------------------- land
def tetrapod_path(rng, W, hy, s):
    """Breakwater of stacked concrete blocks: a lumpy silhouette sloping into the sea."""
    base = hy + 70 * s                     # where the blocks meet the water
    tip = 1000 * s
    blobs = skia.Path()
    ridge = []
    x = -60 * s
    while x < tip:
        fall = np.clip((x - 520 * s) / (tip - 520 * s), 0, 1)
        r = rng.uniform(34, 58) * s * (1 - 0.45 * fall)
        top = hy - 62 * s + (fall ** 1.25) * 120 * s + rng.uniform(-9, 9) * s
        cx, cy = x + r * 0.5, top + r
        ridge.append((cx, cy))
        # each block: a rounded lump, sometimes with a protruding leg
        blobs.addOval(skia.Rect(cx - r * 1.05, cy - r, cx + r * 1.05, cy + r))
        if rng.random() < 0.55:
            ang = rng.uniform(-2.4, -0.7)
            lx, ly = cx + math.cos(ang) * r * 0.85, cy + math.sin(ang) * r * 0.85
            blobs.addCircle(lx, ly, r * rng.uniform(0.32, 0.48))
        x += r * rng.uniform(0.8, 1.2)
    # solid body below the ridge of block centres
    body = skia.Path()
    body.moveTo(-60 * s, base + 20 * s)
    for cx, cy in ridge:
        body.lineTo(cx, cy)
    body.lineTo(tip + 40 * s, base)
    body.lineTo(tip + 40 * s, base + 20 * s)
    body.close()
    p = skia.Op(blobs, body, skia.PathOp.kUnion_PathOp)
    # the little gantry frame standing on top
    g = skia.Path()
    gx, gy = 230 * s, hy - 100 * s
    g.addRect(skia.Rect(gx, gy, gx + 175 * s, gy + 5 * s))
    for dx in (4, 88, 168):
        g.addRect(skia.Rect(gx + dx * s, gy, gx + (dx + 4) * s, gy + 46 * s))
    p = skia.Op(p, g, skia.PathOp.kUnion_PathOp)
    # waterline: blocks disappear into the sea with a slightly uneven edge
    clip = skia.Path()
    clip.moveTo(-80 * s, -80 * s)
    clip.lineTo(W + 80, -80 * s)
    clip.lineTo(W + 80, base)
    for xi in np.linspace(W + 80, -80 * s, 40):
        clip.lineTo(xi, base + rng.uniform(-3, 3) * s - (xi / (tip)) * 6 * s)
    clip.close()
    return skia.Op(p, clip, skia.PathOp.kIntersect_PathOp)


def far_coast_path(rng, W, hy, s):
    p = skia.Path()
    p.moveTo(980 * s, hy + 12 * s)
    xs = np.linspace(980 * s, W + 20, 60)
    for i, x in enumerate(xs):
        bump = 4 * s + 3 * s * math.sin(i * 0.7) + rng.uniform(0, 3) * s
        if 1500 * s < x < 1900 * s:
            bump += 6 * s
        p.lineTo(x, hy + 6 * s - bump)
    p.lineTo(W + 20, hy + 14 * s)
    p.close()
    # tiny harbour structures
    for x, w, h in [(1230, 60, 14), (1310, 30, 9), (1600, 50, 18), (1660, 12, 26),
                    (1780, 70, 10), (1990, 40, 12)]:
        p.addRect(skia.Rect(x * s, hy - h * s, (x + w) * s, hy + 6 * s))
    return p


# ---------------------------------------------------------------- sea & sand
def shoreline(xs, W, H, s):
    """Wet-sand edge (top of the dry beach), a gentle diagonal like the photo."""
    t = xs / W
    return (1500 + 360 * t + 25 * np.sin(t * 5.0)) * s


def render_sea(H, W, hy, sky, rng, s):
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    below = np.maximum(yy - hy, 0.5)
    # Ground-plane projection: camera ~1.6 m high, depth z grows toward horizon.
    focal = 1.1 * W
    z = 1.6 * focal / below                       # metres
    wx = (xx - W * 0.5) * z / focal               # metres across

    ripple = noise_tex(rng, 1024, 0.8, 4.0)       # short horizontal chop
    swell = noise_tex(rng, 1024, 3.0, 30.0)
    # Sample in world space so ripples shrink correctly with distance.
    r1 = sample(ripple, wx * 26.0, z * 30.0)
    r2 = sample(swell, wx * 4.0, z * 5.0)
    slope = r1 * 0.75 + r2 * 0.55
    # Far rows: average out the chop (Nyquist) so the horizon doesn't alias.
    fade = np.clip(below / (160 * s), 0, 1)
    slope *= 0.3 + 0.7 * fade

    # Reflected sky row: tilted facets reflect a bit higher/lower in the sky.
    refl_y = np.clip(hy - below * 0.6 - slope * 60 * s * fade - 6 * s, 0, hy - 1)
    refl = np.stack([map_coordinates(sky[..., c], [refl_y, xx], order=1) for c in range(3)], -1)
    # water absorbs the warm end: the reflection turns rose-lavender
    refl *= np.array([0.74, 0.70, 0.86], np.float32)

    # Water body colour: cool slate-blue, darker near the camera.
    depth_t = np.clip(below / (H - hy), 0, 1)
    body = ramp(depth_t, [(0, (96, 108, 140)), (0.25, (64, 76, 112)), (1, (44, 52, 82))])
    # Fresnel: grazing angles (near the horizon) mirror the sky.
    fres = 0.06 + 0.6 * np.exp(-below / (55 * s))
    sea = body * (1 - fres[..., None]) + refl * fres[..., None]
    # Facets tilted toward the bright dawn sky flash silver-lavender.
    glint = smoothstep(0.45, 1.7, slope) * (0.55 + 0.45 * fade) * (1 - 0.35 * depth_t)
    shade = smoothstep(-0.2, -1.6, slope) * 0.45
    glint_col = srgb_to_lin((218, 220, 234))
    sea *= (1 - shade)[..., None]
    sea = sea * (1 - glint[..., None] * 0.85) + glint_col * glint[..., None] * 0.85

    # Breaking waves: a dark wave face, a bright curling lip, whitewater behind it.
    shore_y = shoreline(xx[0], W, H, s)[None, :]
    foam_tex = noise_tex(rng, 1024, 1.2, 7.0)
    lace = sample(foam_tex, xx * 1.1, yy * 1.6)
    lace2 = sample(foam_tex, xx * 0.4 + 300, yy * 0.7)
    for crest_frac, width, strength, phase in [(0.36, 7, 0.5, 1.0), (0.62, 16, 1.2, 2.3),
                                               (0.80, 10, 0.6, 4.1)]:
        span = shore_y - hy
        cy = hy + span * crest_frac + 18 * s * np.sin(xx / (300 * s) + phase) \
            + 10 * s * np.sin(xx / (90 * s) + phase * 3)
        wpx = width * s
        d = (yy - cy) / wpx
        # the wave only breaks along part of its length
        breaking = smoothstep(-0.3, 0.6, np.sin(xx / (420 * s) + phase) + 0.25 * lace2)
        face = np.exp(-((d - 2.2) / 1.8) ** 2) * 0.7 * strength * (0.5 + 0.5 * breaking)
        lip = np.exp(-(d / 0.9) ** 2) * np.clip(0.7 + 0.5 * lace, 0, 1.2) * strength * breaking
        white = np.exp(-((d + 3.5) / 3.0) ** 2) * smoothstep(0.1, 1.0, lace + 0.3) * 0.6 * strength * breaking
        sea *= (1 - face)[..., None]
        k = np.clip(lip + white, 0, 0.95)[..., None]
        sea = sea * (1 - k) + glint_col * 1.05 * k

    # Swash: thin sheet of water sliding up the sand, mirror-bright with lacy foam edge.
    swash_top = shore_y - 45 * s - 20 * s * np.sin(xx / (210 * s))
    sw = smoothstep(swash_top - 10 * s, swash_top + 25 * s, yy) * (yy < shore_y)
    edge = np.exp(-((yy - (shore_y - 6 * s)) / (6 * s)) ** 2) * np.clip(0.6 + 0.5 * lace, 0, 1)
    sheet = srgb_to_lin((176, 180, 212))
    sea = sea * (1 - sw[..., None] * 0.5) + sheet * sw[..., None] * 0.5
    sea = sea + glint_col * edge[..., None] * 0.5

    # Dry/dark sand below the shore line.
    sand_n = gaussian_filter(rng.standard_normal((H, W)).astype(np.float32), 1.2)
    sand_big = gaussian_filter(rng.standard_normal((H, W)).astype(np.float32), 40 * s)
    sand_big /= sand_big.std() + 1e-6
    sand = ramp(np.clip((yy - shore_y) / (H - 1500 * s), 0, 1),
                [(0, (52, 52, 66)), (0.25, (36, 37, 48)), (1, (26, 27, 34))])
    sand *= (1 + 0.06 * sand_n + 0.05 * sand_big)[..., None]
    # wet sheen right at the waterline
    wet = np.exp(-np.maximum(yy - shore_y, 0) / (35 * s)) * (yy >= shore_y)
    sand = sand + srgb_to_lin((150, 150, 186)) * wet[..., None] * 0.35

    on_sand = smoothstep(-2 * s, 2 * s, yy - shore_y)[..., None]
    return sea * (1 - on_sand) + sand * on_sand


# ---------------------------------------------------------------- film
def film_finish(lin, rng, s):
    # Lens: very slight softness.
    lin = gaussian_filter(lin, (0.8 * s, 0.8 * s, 0))
    # Halation: bright areas bleed red-orange through the film base.
    lum = lin @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    hi = np.clip(lum - 0.55, 0, None)
    hal = gaussian_filter(hi, 18 * s) * 0.6 + gaussian_filter(hi, 60 * s) * 0.4
    lin = lin + hal[..., None] * np.array([0.55, 0.22, 0.08], np.float32)

    # Film S-curve (filmic toe/shoulder), then gamma to display.
    x = np.maximum(lin, 0)
    tone = (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)
    srgb = np.where(tone <= 0.0031308, tone * 12.92, 1.055 * np.power(np.clip(tone, 0, 1), 1 / 2.4) - 0.055)

    # Clumped silver-halide grain: two scales, strongest in shadows/mids.
    H, W, _ = srgb.shape
    g = (gaussian_filter(rng.standard_normal((H, W)).astype(np.float32), 0.7 * s) * 1.6
         + gaussian_filter(rng.standard_normal((H, W)).astype(np.float32), 1.8 * s) * 2.2)
    l2 = srgb.mean(axis=2)
    amt = 0.035 * (1.0 - 0.6 * l2)
    srgb = srgb + (g * amt)[..., None]
    # a tiny bit of per-channel dye-cloud colour noise
    srgb += gaussian_filter(rng.standard_normal((H, W, 3)).astype(np.float32), (1.2 * s, 1.2 * s, 0)) * 0.012

    # Soft roll-off into print reflectance bounds.
    v = np.clip(srgb, -0.2, 1.2) * 255.0
    span = R_MAX - R_MIN
    out = R_MIN + span / (1 + np.exp(-(v - 128.0) / 52.0))
    # renormalise the logistic so mid-tones keep their contrast
    lo = R_MIN + span / (1 + np.exp(128.0 / 52.0))
    hi_ = R_MIN + span / (1 + np.exp(-127.0 / 52.0))
    out = R_MIN + (out - lo) / (hi_ - lo) * span
    return np.clip(out, R_MIN, R_MAX)


# ---------------------------------------------------------------- type
class SkiaPen(BasePen):
    def __init__(self, glyphset, path, sx, sy, ox, oy):
        super().__init__(glyphset)
        self.p, self.sx, self.sy, self.ox, self.oy = path, sx, sy, ox, oy

    def _t(self, pt):
        return self.ox + pt[0] * self.sx, self.oy - pt[1] * self.sy

    def _moveTo(self, pt):
        self.p.moveTo(*self._t(pt))

    def _lineTo(self, pt):
        self.p.lineTo(*self._t(pt))

    def _curveToOne(self, a, b, c):
        self.p.cubicTo(*self._t(a), *self._t(b), *self._t(c))

    def _qCurveToOne(self, a, b):
        self.p.quadTo(*self._t(a), *self._t(b))

    def _closePath(self):
        self.p.close()


def text_path(font_file, text, size_px, x, y, tracking=0.0):
    """HarfBuzz shaping -> fontTools outlines -> skia.Path (baseline at y)."""
    if not os.path.exists(font_file):
        raise FileNotFoundError(f"font missing: {font_file}")
    blob = hb.Blob.from_file_path(font_file)
    face = hb.Face(blob)
    font = hb.Font(face)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf, {"kern": True, "liga": True})
    tt = TTFont(font_file)
    gs = tt.getGlyphSet()
    order = tt.getGlyphOrder()
    upem = tt["head"].unitsPerEm
    sc = size_px / upem
    path = skia.Path()
    pen_x = x
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        name = order[info.codepoint]
        gs[name].draw(SkiaPen(gs, path, sc, sc, pen_x + pos.x_offset * sc, y - pos.y_offset * sc))
        pen_x += pos.x_advance * sc + tracking * size_px
    return skia.AsWinding(skia.Simplify(path))


def lay_type(img, s):
    H, W, _ = img.shape
    m = 120 * s
    paths = []
    title = text_path(FONT_TITLE, "asanagi", 118 * s, m, H - m - 70 * s, tracking=0.02)
    # align on tight ink bounds (the left stem of "y" to the margin)
    b = title.computeTightBounds()
    title.offset(m - b.left(), 0)
    paths.append((title, (234, 226, 232), 0.94))
    artist = text_path(FONT_SMALL, "TETRAPOD", 30 * s, m, H - m, tracking=0.32)
    b = artist.computeTightBounds()
    artist.offset(m - b.left(), 0)
    paths.append((artist, (214, 204, 214), 0.85))
    cat = text_path(FONT_SMALL, "TTP-07  ·  1996", 22 * s, 0, m + 0 * s, tracking=0.18)
    b = cat.computeTightBounds()
    cat.offset(W - m - b.right(), 0)
    paths.append((cat, (120, 70, 60), 0.7))

    rng = np.random.default_rng(SEED + 9)
    tooth = gaussian_filter(rng.random((H, W)).astype(np.float32), 0.9 * s)
    tooth = (tooth - tooth.min()) / (tooth.max() - tooth.min() + 1e-6)
    for path, col, alpha in paths:
        a = mask_from_path(path, W, H)
        # ink sits on the print's tooth: slightly broken coverage
        a = a * (0.86 + 0.14 * tooth) * alpha
        img = img * (1 - a[..., None]) + np.array(col, np.float32) * a[..., None]
    return img


# ---------------------------------------------------------------- scene
def render_scene(N, rng):
    """The dawn beach in linear light (before any film or print process)."""
    s = N / 2048.0
    H = W = N
    hy = 900 * s

    sky = render_sky(H, W, hy, rng)
    img = render_sea(H, W, hy, sky, rng, s)
    yy = np.arange(H)[:, None]
    img = np.where((yy < hy)[..., None], sky, img)

    # Silhouettes: the far coast in haze, the breakwater nearly black-plum.
    coast = mask_from_path(far_coast_path(rng, W, hy, s), W, H)
    img = img * (1 - coast[..., None] * 0.85) + srgb_to_lin((70, 62, 92)) * coast[..., None] * 0.85
    pier = mask_from_path(tetrapod_path(rng, W, hy, s), W, H)
    img = img * (1 - pier[..., None]) + srgb_to_lin((22, 18, 26)) * pier[..., None]
    return img.astype(np.float32)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "asanagi.png"))
    args = ap.parse_args()

    N = args.size
    s = N / 2048.0
    rng = np.random.default_rng(SEED)
    img = render_scene(N, rng)

    out = film_finish(img.astype(np.float32), rng, s)
    out = lay_type(out, s)
    out = np.clip(out, R_MIN, R_MAX)

    # Checks: print bounds, no clipped pixels.
    assert out.min() >= R_MIN - 1e-3 and out.max() <= R_MAX + 1e-3
    Image.fromarray(np.round(out).astype(np.uint8)).save(args.out, optimize=True)
    print(f"saved {args.out}  min={out.min():.1f} max={out.max():.1f}")


if __name__ == "__main__":
    sys.exit(main())
