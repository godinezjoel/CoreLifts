#!/usr/bin/env python3
"""Rendert die topografischen Hintergrundbilder assets/relief-dark.webp und assets/relief-light.webp.

Einmalig lokal ausführen (nicht in CI):  pip install numpy pillow requests && python scripts/relief.py
Höhendaten: Terrain Tiles (Terrarium) auf AWS Open Data, https://registry.opendata.aws/terrain-tiles/
Die Projektion muss zu index.html passen: x=(lon-LON0)*K, y=(LAT0-lat)*K*R.
"""
import io, math, os, sys
import numpy as np, requests
from PIL import Image

K, LAT0, LON0, R = 4000, 46.68, 7.82, 1.46
BB = (7.79, 46.515, 8.12, 46.695)  # lon0, lat0, lon1, lat1 (mit Rand um den "Alle"-Ausschnitt)
PPU = 2.0  # Bildpixel pro SVG-Einheit
Z = 14
OUT = os.path.join(os.path.dirname(__file__), "..", "assets")
CACHE = os.path.join(os.environ.get("TMPDIR", "/tmp"), "terrarium")
URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"


def tile_xy(lon, lat, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def tile(z, x, y):
    os.makedirs(CACHE, exist_ok=True)
    f = os.path.join(CACHE, f"{z}_{x}_{y}.png")
    if not os.path.exists(f):
        r = requests.get(URL.format(z=z, x=x, y=y), timeout=30)
        r.raise_for_status()
        open(f, "wb").write(r.content)
    a = np.asarray(Image.open(f).convert("RGB"), dtype=np.float64)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


def dem():
    x0, y0 = tile_xy(BB[0], BB[3], Z)
    x1, y1 = tile_xy(BB[2], BB[1], Z)
    tx0, ty0, tx1, ty1 = int(x0), int(y0), int(x1), int(y1)
    mosaic = np.vstack([np.hstack([tile(Z, x, y) for x in range(tx0, tx1 + 1)]) for y in range(ty0, ty1 + 1)])
    W = round((BB[2] - BB[0]) * K * PPU)
    H = round((BB[3] - BB[1]) * K * R * PPU)
    lon = BB[0] + (np.arange(W) + 0.5) / W * (BB[2] - BB[0])
    lat = BB[3] - (np.arange(H) + 0.5) / H * (BB[3] - BB[1])
    LON, LAT = np.meshgrid(lon, lat)
    n = 2 ** Z
    gx = ((LON + 180) / 360 * n - tx0) * 256 - 0.5
    gy = ((1 - np.arcsinh(np.tan(np.radians(LAT))) / np.pi) / 2 * n - ty0) * 256 - 0.5
    i0, j0 = np.floor(gx).astype(int), np.floor(gy).astype(int)
    fx, fy = gx - i0, gy - j0
    m = mosaic
    e = (m[j0, i0] * (1 - fx) * (1 - fy) + m[j0, i0 + 1] * fx * (1 - fy)
         + m[j0 + 1, i0] * (1 - fx) * fy + m[j0 + 1, i0 + 1] * fx * fy)
    # Pixelgrösse in Metern (für Hangneigung)
    mx = (BB[2] - BB[0]) / W * 111320 * math.cos(math.radians(46.6))
    my = (BB[3] - BB[1]) / H * 110540
    return e, mx, my


def blur(a, r):
    k = np.exp(-0.5 * (np.arange(-3 * r, 3 * r + 1) / r) ** 2)
    k /= k.sum()
    a = np.apply_along_axis(lambda v: np.convolve(np.pad(v, 3 * r, mode="edge"), k, "valid"), 1, a)
    return np.apply_along_axis(lambda v: np.convolve(np.pad(v, 3 * r, mode="edge"), k, "valid"), 0, a)


def shade(e, mx, my, az=315, alt=40, zf=1.3):
    dy, dx = np.gradient(e * zf, my, mx)
    slope = np.arctan(np.hypot(dx, dy))
    aspect = np.arctan2(-dx, dy)
    a, z = math.radians(360 - az + 90), math.radians(90 - alt)
    s = np.cos(z) * np.cos(slope) + np.sin(z) * np.sin(slope) * np.cos(a - aspect)
    return np.clip(s, 0, 1), slope


def contour(e, step, width):
    f = e / step
    gy, gx = np.gradient(f)
    g = np.hypot(gx, gy) + 1e-9
    d = np.abs(f - np.round(f)) / g  # Abstand zur Linie in Pixeln
    return np.clip(1 - (d - width / 2), 0, 1)


def mix(a, b, t):
    return a + (b - a) * t[..., None]


def hexc(h):
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.float64)


def render(e, sh, slope, theme):
    lo, hi = 600.0, 4100.0
    t = np.clip((e - lo) / (hi - lo), 0, 1)
    if theme == "dark":
        valley, high, snow, shadow, light = hexc("#0e1b26"), hexc("#24394a"), hexc("#4a6276"), hexc("#050b10"), hexc("#6c8397")
        c100, c500 = hexc("#2a4152"), hexc("#3b566a")
    else:
        valley, high, snow, shadow, light = hexc("#d3dee6"), hexc("#e9eff3"), hexc("#ffffff"), hexc("#7d93a6"), hexc("#ffffff")
        c100, c500 = hexc("#b6c5d1"), hexc("#97aabb")
    base = mix(valley, high, np.clip(t * 1.6, 0, 1))
    base = mix(base, snow, np.clip((e - 2300) / 1600, 0, 1) * np.clip(1.4 - slope * 1.2, 0, 1))
    s = sh - math.cos(math.radians(50))  # 0 = flaches Gelände
    img = mix(base, shadow, np.clip(-s * 1.15, 0, 0.85))
    img = mix(img, light, np.clip(s * 0.9, 0, 0.6))
    es = blur(e, 2)
    img = mix(img, c100, contour(es, 100, 0.9) * 0.55)
    img = mix(img, c500, contour(es, 500, 1.4) * 0.8)
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))


def main():
    e, mx, my = dem()
    print("DEM", e.shape, "min", e.min().round(), "max", e.max().round(), file=sys.stderr)
    sh, slope = shade(blur(e, 1), mx, my)
    os.makedirs(OUT, exist_ok=True)
    for theme in ("dark", "light"):
        f = os.path.join(OUT, f"relief-{theme}.webp")
        render(e, sh, slope, theme).save(f, "WEBP", quality=72, method=6)
        print(f, os.path.getsize(f), file=sys.stderr)
    x0, y0 = (BB[0] - LON0) * K, (LAT0 - BB[3]) * K * R
    print(f"image x={x0:.1f} y={y0:.1f} w={(BB[2]-BB[0])*K:.1f} h={(BB[3]-BB[1])*K*R:.1f}")


if __name__ == "__main__":
    main()
