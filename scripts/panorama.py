#!/usr/bin/env python3
"""Rendert pro Skigebiet ein ruhiges, modernes 2.5D-Bergpanorama (Blick geradeaus auf die Gipfel,
wie klassische Schweizer Pistenpläne, aber schlicht und ohne Orthofoto-Rauschen) in Hell- und
Dunkelmodus, und projiziert alle echten Lift- und Pistenlinien aus data/geo.json sowie Gipfel-,
Orts- und Webcam-Koordinaten exakt darauf.

Ausgabe:
  assets/pano-<gebiet>.webp       (Hellmodus)
  assets/pano-<gebiet>-dark.webp  (Dunkelmodus)
  assets/pano-<gebiet>.json       (projizierte Linien, Gipfel, Orte, Webcams, Schneestationen)

Einmalig lokal ausführen:
  pip install numpy scipy pillow requests rasterio
  python scripts/panorama.py [gw fi mu ad]
  python scripts/panorama.py stations        (nur Schneestationen neu setzen, braucht kein rasterio)
  PREVIEW=0.45 python scripts/panorama.py   (schnelle Vorschau)

Höhen: Terrarium Terrain Tiles (AWS Open Data). Wald/Gletscher/Wasser: ESA WorldCover 2021 (CC BY 4.0).
Linien: OpenStreetMap / Overture Maps (ODbL).
"""
import json, math, os, sys
import numpy as np, requests
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter

CENTERS = {"gw": (7.955, 46.595), "fi": (8.055, 46.650), "mu": (7.870, 46.560), "ad": (7.510, 46.463)}
HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "..", "assets")
TMP = os.environ.get("TMPDIR", "/tmp")
LON0, LAT0 = 7.95, 46.60
MX, MY = 111320 * math.cos(math.radians(LAT0)), 110574.0
EXT = (7.62, 46.36, 8.30, 46.80)
CELL = 12.0  # m Rasterweite im Höhen-/Texturgitter
Z = 13


def en(lon, lat):
    return (np.asarray(lon, dtype=np.float64) - LON0) * MX, (np.asarray(lat, dtype=np.float64) - LAT0) * MY


# ---------------- Daten ----------------
def terrarium(z, x, y):
    d = os.path.join(TMP, "terrarium")
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, f"{z}_{x}_{y}.png")
    if not os.path.exists(f):
        r = requests.get(f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png", timeout=60)
        r.raise_for_status()
        open(f, "wb").write(r.content)
    a = np.asarray(Image.open(f).convert("RGB"), dtype=np.float32)
    return a[..., 0] * 256.0 + a[..., 1] + a[..., 2] / 256.0 - 32768.0


def bilinear(a, y, x):
    y = np.clip(y, 0, a.shape[0] - 1.001)
    x = np.clip(x, 0, a.shape[1] - 1.001)
    i, j = y.astype(np.int32), x.astype(np.int32)
    fy, fx = (y - i), (x - j)
    if a.ndim == 3:
        fy, fx = fy[..., None], fx[..., None]
    return (a[i, j] * (1 - fx) * (1 - fy) + a[i, j + 1] * fx * (1 - fy)
            + a[i + 1, j] * (1 - fx) * fy + a[i + 1, j + 1] * fx * fy)


def dem(lon, lat):
    n = 2 ** Z
    tx = (np.asarray(lon, dtype=np.float64) + 180.0) / 360.0 * n
    ty = (1.0 - np.arcsinh(np.tan(np.radians(np.asarray(lat, dtype=np.float64)))) / np.pi) / 2.0 * n
    x0, x1, y0, y1 = int(tx.min()), int(tx.max()), int(ty.min()), int(ty.max())
    mos = np.vstack([np.hstack([terrarium(Z, x, y) for x in range(x0, x1 + 1)]) for y in range(y0, y1 + 1)])
    return bilinear(mos, (ty - y0) * 256.0 - 0.5, (tx - x0) * 256.0 - 0.5).astype(np.float32)


def worldcover(lon, lat, ext=EXT, tag=""):
    f = os.path.join(TMP, f"worldcover{tag}.npz")
    if not os.path.exists(f):
        import rasterio
        from rasterio.windows import from_bounds
        os.environ.setdefault("GDAL_HTTP_PROXY", os.environ.get("HTTPS_PROXY", ""))
        u = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N45E006_Map.tif"
        with rasterio.open(u) as r:
            w = from_bounds(ext[0], ext[1], ext[2], ext[3], r.transform)
            a = r.read(1, window=w)
            t = r.window_transform(w)
        np.savez_compressed(f, a=a, t=np.array([t.c, t.a, t.f, t.e]))
    z = np.load(f)
    a, (c, sx, fy, sy) = z["a"], z["t"]
    ix = np.clip(((lon - c) / sx).astype(int), 0, a.shape[1] - 1)
    iy = np.clip(((lat - fy) / sy).astype(int), 0, a.shape[0] - 1)
    return a[iy, ix]


def grid(ext):
    E0, N0 = en(ext[0], ext[1])
    E1, N1 = en(ext[2], ext[3])
    W = int((E1 - E0) / CELL) + 1
    H = int((N1 - N0) / CELL) + 1
    E = E0 + np.arange(W, dtype=np.float64) * CELL
    N = N1 - np.arange(H, dtype=np.float64) * CELL
    EE, NN = np.meshgrid(E, N)
    return float(E0), float(N1), W, H, LON0 + EE / MX, LAT0 + NN / MY


# ---------------- Ruhige alpine Panorama-Textur (Hell & Dunkel) ----------------
def build_texture(h_raw, lc, bearing_deg, exag, dark=False):
    """Schlichte, scharf modellierte Schweizer Berg-Illustration ohne Satellitenrauschen:
    klarer weisser Schnee, fein gezeichnete Schiefer-Felswände auf steilen Flanken,
    gedämpfte Salbei-Wälder in den unteren Lagen."""
    h_s = gaussian_filter(h_raw, sigma=0.75)
    h_m = gaussian_filter(h_raw, sigma=3.2)

    # Echte Hangneigung (ohne Überhöhung) für Felswände
    sy0, sx0 = np.gradient(h_s, CELL)
    slope = np.degrees(np.arctan(np.hypot(sx0, sy0)))

    # Oberflächennormale mit Relief-Überhöhung
    gy, gx = np.gradient(h_s * exag, CELL)
    gy = -gy
    nl = np.sqrt(gx * gx + gy * gy + 1.0)
    nx, ny, nz = -gx / nl, -gy / nl, 1.0 / nl

    # Kurvatur für klare Grate und feine Fels-Struktur
    curv = np.clip((h_s - h_m) / 36.0, -1.0, 1.0)
    # Feine hochfrequente Gratstruktur auf Fels (vermeidet glatte Plastik-Wände)
    fine_c = np.clip((h_raw - gaussian_filter(h_raw, sigma=1.8)) / 14.0, -1.0, 1.0)

    # Hauptsonne von links-oben relativ zur Blickrichtung + weiches Gegenlicht
    sun_az = math.radians(bearing_deg - 110.0)
    sun_el = math.radians(34.0)
    lam = np.clip(nx * math.sin(sun_az) * math.cos(sun_el) + ny * math.cos(sun_az) * math.cos(sun_el) + nz * math.sin(sun_el), 0.0, 1.0)

    f_az = math.radians(bearing_deg + 75.0)
    f_el = math.radians(48.0)
    fill = np.clip(nx * math.sin(f_az) * math.cos(f_el) + ny * math.cos(f_az) * math.cos(f_el) + nz * math.sin(f_el), 0.0, 1.0)

    # Wald (WorldCover 10), ruhig geglättet mit dezenter Kronenstruktur
    forest = np.clip((gaussian_filter((lc == 10).astype(np.float32), sigma=1.15) - 0.24) / 0.36, 0.0, 1.0)
    yy, xx = np.indices(h_raw.shape)
    canopy = ((((xx * 3 + yy * 5) % 7) < 2).astype(np.float32) * 0.55
              + (((xx * 7 + yy * 2) % 11) < 3).astype(np.float32) * 0.45)
    canopy = gaussian_filter(canopy, sigma=0.55)

    # Fels: steile Flanken (Eiger, Mönch, Jungfrau, Schilthorn, Mürrenfluh, Wildstrubel)
    bare = gaussian_filter((lc == 60).astype(np.float32), sigma=0.9)
    rock_thr = 33.5 - 5.0 * bare - 3.5 * np.clip(curv, 0.0, 1.0)
    rock = np.clip((slope - rock_thr) / 9.5, 0.0, 1.0) * (1.0 - 0.78 * forest)

    # Gletscher (70) & Seen (80)
    glacier = np.clip(gaussian_filter((lc == 70).astype(np.float32), sigma=1.1), 0.0, 1.0) * (1.0 - rock * 0.75)
    water = np.clip((gaussian_filter((lc == 80).astype(np.float32), sigma=0.7) - 0.25) / 0.35, 0.0, 1.0)

    if not dark:
        snow_hi = np.array([0.994, 0.997, 1.000], np.float32)
        snow_lo = np.array([0.795, 0.836, 0.892], np.float32)  # klare kühle Schneeschatten
        rock_hi = np.array([0.720, 0.752, 0.795], np.float32)  # hellgrauer Kalk/Schiefer
        rock_lo = np.array([0.405, 0.448, 0.512], np.float32)  # plastischer Felsen-Schatten
        tree_hi = np.array([0.780, 0.835, 0.802], np.float32)  # ruhiges Winter-Salbei
        tree_lo = np.array([0.610, 0.680, 0.655], np.float32)
        ice_col = np.array([0.905, 0.948, 0.988], np.float32)
        wat_col = np.array([0.750, 0.830, 0.895], np.float32)
    else:
        snow_hi = np.array([0.345, 0.368, 0.398], np.float32)
        snow_lo = np.array([0.130, 0.148, 0.175], np.float32)
        rock_hi = np.array([0.245, 0.265, 0.292], np.float32)
        rock_lo = np.array([0.092, 0.105, 0.124], np.float32)
        tree_hi = np.array([0.175, 0.230, 0.198], np.float32)
        tree_lo = np.array([0.102, 0.142, 0.124], np.float32)
        ice_col = np.array([0.275, 0.322, 0.375], np.float32)
        wat_col = np.array([0.140, 0.200, 0.255], np.float32)

    lit = np.clip(0.16 + 0.74 * lam + 0.15 * fill + 0.12 * curv, 0.0, 1.0)[..., None]
    snow_c = snow_lo + (snow_hi - snow_lo) * lit
    rock_lit = np.clip(0.12 + 0.72 * lam + 0.18 * curv + 0.20 * fine_c, 0.0, 1.0)[..., None]
    rock_c = rock_lo + (rock_hi - rock_lo) * rock_lit
    tree_c = tree_lo + (tree_hi - tree_lo) * np.clip(0.15 + 0.70 * lam - 0.18 * canopy, 0.0, 1.0)[..., None]

    col = snow_c
    col = col + (ice_col - col) * (glacier * 0.42)[..., None]
    col = col + (rock_c - col) * (rock * 0.85)[..., None]
    col = col + (tree_c - col) * (forest * 0.76)[..., None]
    col = col + (wat_col - col) * water[..., None]

    return np.clip(col, 0.0, 1.0).astype(np.float32)


# ---------------- Kamera (geradeaus auf die Gipfel, sauberer Horizont & Vordergrund) ----------------
class Cam:
    def __init__(s, v):
        s.E, s.N = en(v["lon"], v["lat"])
        s.Hc = float(v["alt"])
        b = math.radians(v["bearing"])
        s.sb, s.cb = math.sin(b), math.cos(b)
        s.W, s.H = int(v["w"]), int(v["h"])
        s.F = s.W / 2.0 / math.tan(math.radians(v["fov"] / 2.0))
        s.V0 = s.H * float(v["horizon"])
        s.B = float(v.get("bend", 0.0)) * 1e-6
        s.zmin = float(v.get("zmin", 800.0))
        s.zmax = float(v.get("zmax", 35000.0))
        if v.get("cut"):
            a, p2 = en(v["cut"][0], v["cut"][1]), en(v["cut"][2], v["cut"][3])
            s.cut = (float(a[0]), float(a[1]), float(p2[0] - a[0]), float(p2[1] - a[1]))
            s.side = s.cross(s.E, s.N) > 0
        else:
            s.cut = None

    def cross(s, E, N):
        x0, y0, dx, dy = s.cut
        return dx * (N - y0) - dy * (E - x0)

    def kept(s, E, N):
        if s.cut is None:
            return np.ones_like(E, dtype=bool) if isinstance(E, np.ndarray) else True
        return (s.cross(E, N) > 0) != s.side

    def project(s, E, N, h):
        dx, dy = E - s.E, N - s.N
        z = dx * s.sb + dy * s.cb
        x = dx * s.cb - dy * s.sb
        d2 = dx * dx + dy * dy
        hh = h - s.Hc + s.B * d2
        zs = np.maximum(z, 1.0)
        return s.W / 2.0 + s.F * x / zs, s.V0 - s.F * hh / zs, z


def render_pair(v, hgrid, tex_light, tex_dark, g0):
    """Rendert Hell- und Dunkel-Panorama im selben Raymarch-Durchgang (2x Supersampling)."""
    E0, N1 = g0
    ss = 2 if v["w"] >= 1400 else 1
    vv = dict(v, w=v["w"] * ss, h=v["h"] * ss)
    c = Cam(vv)
    W, H = c.W, c.H
    S = 2600 if ss == 2 else 1400
    zs = np.geomspace(c.zmin, c.zmax, S).astype(np.float32)
    s_ray = ((np.arange(W, dtype=np.float32) + 0.5 - W / 2.0) / c.F).astype(np.float32)

    vbuf = np.empty((S, W), np.float32)
    gone = np.empty((S, W), bool)
    cbuf_l = np.empty((S, W, 3), np.float16)
    cbuf_d = np.empty((S, W, 3), np.float16)

    # Himmel / Dunst exakt passend zu --map (#F2F4F7 hell / #14171A dunkel)
    sky_l = np.array([0.949, 0.957, 0.969], np.float32)  # #F2F4F7
    sky_d = np.array([0.078, 0.090, 0.102], np.float32)  # #14171A
    haze_l = np.array([0.935, 0.950, 0.968], np.float32)
    haze_d = np.array([0.090, 0.104, 0.120], np.float32)

    for k, z in enumerate(zs):
        x = s_ray * z
        E = c.E + z * c.sb + x * c.cb
        N = c.N + z * c.cb - x * c.sb
        gx = (E - E0) / CELL
        gy = (N1 - N) / CELL
        h = bilinear(hgrid, gy, gx)
        out = (gx < 0) | (gy < 0) | (gx > hgrid.shape[1] - 2) | (gy > hgrid.shape[0] - 2) | ~c.kept(E, N)
        h[out] = -20000.0
        gone[k] = out
        d2 = z * z + x * x
        vbuf[k] = c.V0 - c.F * (h - c.Hc + c.B * d2) / z
        # Sanfter Luftperspektive-Dunst für Tiefe (Vordergrund klar, Hintergrundgipfel leicht dunstig)
        t = (1.0 - math.exp(-max(0.0, float(z) - c.zmin) / 36000.0)) * 0.45
        cl = bilinear(tex_light, gy, gx)
        cd = bilinear(tex_dark, gy, gx)
        cbuf_l[k] = cl + (haze_l - cl) * t
        cbuf_d[k] = cd + (haze_d - cd) * t

    ymin = np.minimum.accumulate(vbuf, axis=0)
    rows = np.arange(H, dtype=np.float32) + 0.5
    img_l = np.empty((H, W, 3), np.float32)
    img_d = np.empty((H, W, 3), np.float32)
    depth = np.full((H, W), np.inf, np.float32)

    for j in range(W):
        k = np.searchsorted(-ymin[:, j], -rows, side="left")
        hit = k < S
        img_l[:, j] = sky_l
        img_d[:, j] = sky_d
        kk = np.clip(k, 1, S - 1)
        v0, v1 = vbuf[kk - 1, j], vbuf[kk, j]
        t = np.clip((v0 - rows) / np.maximum(v0 - v1, 1e-3), 0.0, 1.0)[:, None]
        cl = cbuf_l[kk - 1, j].astype(np.float32) * (1.0 - t) + cbuf_l[kk, j].astype(np.float32) * t
        cd = cbuf_d[kk - 1, j].astype(np.float32) * (1.0 - t) + cbuf_d[kk, j].astype(np.float32) * t
        img_l[hit, j] = cl[hit]
        img_d[hit, j] = cd[hit]
        depth[hit, j] = (zs[kk - 1] * (1.0 - t[:, 0]) + zs[kk] * t[:, 0])[hit]
        first_row = np.where(k == 0, vbuf[0, j], vbuf[kk, j])
        wall = hit & ((k == 0) | gone[kk - 1, j]) & (rows > first_row + 1.0)
        img_l[wall, j] = sky_l
        img_d[wall, j] = sky_d
        depth[wall, j] = np.inf

    im_l = Image.fromarray((np.clip(img_l, 0, 1) * 255.0 + 0.5).astype(np.uint8))
    im_d = Image.fromarray((np.clip(img_d, 0, 1) * 255.0 + 0.5).astype(np.uint8))
    if ss > 1:
        im_l = im_l.resize((v["w"], v["h"]), Image.LANCZOS)
        im_d = im_d.resize((v["w"], v["h"]), Image.LANCZOS)
        dep = depth.reshape(v["h"], ss, v["w"], ss).min(axis=(1, 3))
    else:
        dep = depth
    return im_l, im_d, dep


# ---------------- Kamera-Presets (exakt auf die 4 Beispiel-Ansichten abgestimmt) ----------------
VIEWS = {
    # Grindelwald-Wengen: Wetterhorn/Schreckhorn links, Eiger/Mönch/Jungfrau als freie Skyline gegen Himmel,
    # Grindelwald unten links, Männlichen vorne Mitte, Wengen/Lauterbrunnen unten rechts.
    "gw": dict(lon=7.912, lat=46.664, alt=6350, bearing=143.5, fov=63.0, horizon=0.14, bend=0.0, exag=1.42,
               zmin=3500, zmax=24500),
    # Grindelwald-First: Faulhorn links, Oberjoch/Schwarzhorn oben frei gegen Himmel, Grosse Scheidegg rechts,
    # Grindelwald unten links, Firstbahn mittig hoch, alle oberen Lifte klar sichtbar.
    "fi": dict(lon=8.058, lat=46.592, alt=4350, bearing=-8.5, fov=56.0, horizon=0.14, bend=0.4, exag=1.38,
               zmin=2500, zmax=15000, cut=[7.95, 46.615, 8.18, 46.634]),
    # Mürren-Schilthorn: Schilthorn zentral oben in den Himmel ragend, Birg darunter, Schiltgrat links,
    # Mürren-Felsband & Allmendhubel/Winteregg/Grütschalp mittig, Stechelberg unten links, Lauterbrunnen unten rechts.
    # Osthang des Lauterbrunnentals sanft auf Talbodenhöhe (860 m) abgesenkt, damit Stechelberg–Lauterbrunnen frei liegen.
    "mu": dict(lon=7.992, lat=46.578, alt=4700, bearing=263.5, fov=49.0, horizon=0.06, bend=0.0, exag=1.35,
               zmin=2200, zmax=18500, flat_cut=(7.918, 46.630, 7.910, 46.535, 860.0)),
    # Adelboden-Lenk: Wildstrubel zentral oben frei gegen Himmel, Adelboden links, Sillerenbühl/Hahnenmoos/Metschstand
    # über den breiten Kessel verteilt, Lenk/Betelberg rechts.
    "ad": dict(lon=7.598, lat=46.576, alt=6150, bearing=204.5, fov=47.5, horizon=0.13, bend=0.0, exag=1.40,
               zmin=5800, zmax=23500, ext=(7.28, 46.28, 7.80, 46.62)),
}
BASE_W, BASE_H = 2400, 1600

# Reale Gipfel, Orte und Webcam-Standorte (WGS84)
LANDMARKS = {
    "gw": {
        "peaks": [
            (8.0054, 46.5776, "Eiger", 3970),
            (7.9972, 46.5586, "Mönch", 4107),
            (7.9625, 46.5369, "Jungfrau", 4158),
            (8.1158, 46.6388, "Wetterhorn", 3692),
            (7.9481, 46.5784, "Lauberhorn", 2472),
            (7.9378, 46.6129, "Männlichen", 2343),
        ],
        "places": [
            (8.0414, 46.6242, "Grindelwald", 1034),
            (7.9219, 46.6054, "Wengen", 1274),
            (7.9086, 46.5935, "Lauterbrunnen", 796),
            (7.9611, 46.5852, "Kleine Scheidegg", 2061),
            (7.9735, 46.5763, "Eigergletscher", 2320),
            (7.9329, 46.5877, "Wengernalp", 1873),
        ],
        "cams": [
            (0, 7.9611, 46.5852, "Kleine Scheidegg"),
            (1, 7.9395, 46.6128, "Männlichen"),
            (2, 7.9735, 46.5763, "Eigergletscher"),
            (4, 8.0226, 46.6213, "Grindelwald Terminal"),
        ],
    },
    "fi": {
        "peaks": [
            (8.0757, 46.6869, "Schwarzhorn", 2928),
            (8.0005, 46.6746, "Faulhorn", 2681),
            (8.0537, 46.6606, "First", 2167),
        ],
        "places": [
            (8.0414, 46.6242, "Grindelwald", 1034),
            (8.0442, 46.6435, "Bort", 1570),
            (8.0470, 46.6542, "Schreckfeld", 1955),
            (8.0156, 46.6524, "Waldspitz", 1918),
        ],
        "cams": [
            (0, 8.0537, 46.6606, "First"),
            (1, 8.0470, 46.6542, "Schreckfeld"),
        ],
    },
    "mu": {
        "peaks": [
            (7.8351, 46.5573, "Schilthorn", 2970),
            (7.8576, 46.5612, "Birg", 2677),
            (7.8780, 46.5955, "Bietenhorn", 2756),
        ],
        "places": [
            (7.8926, 46.5594, "Mürren", 1638),
            (7.9029, 46.5567, "Stechelberg", 910),
            (7.8931, 46.5476, "Gimmelwald", 1367),
            (7.9086, 46.5935, "Lauterbrunnen", 796),
            (7.8944, 46.5754, "Winteregg", 1578),
            (7.8878, 46.5637, "Allmendhubel", 1907),
        ],
        "cams": [
            (0, 7.8351, 46.5573, "Schilthorn"),
            (1, 7.8576, 46.5612, "Birg"),
            (2, 7.8878, 46.5637, "Allmendhubel"),
        ],
    },
    "ad": {
        "peaks": [
            (7.5284, 46.4004, "Wildstrubel", 3244),
            (7.4883, 46.4981, "Albristhorn", 2763),
            (7.5210, 46.4470, "Regenbolshorn", 2193),
            (7.4926, 46.4586, "Metschstand", 2103),
            (7.4939, 46.4508, "Hahnenmoos", 1956),
        ],
        "places": [
            (7.5586, 46.4927, "Adelboden", 1353),
            (7.4437, 46.4584, "Lenk", 1068),
            (7.5300, 46.4730, "Sillerenbühl", 1974),
            (7.5269, 46.4596, "Geils", 1707),
            (7.4606, 46.4748, "Betelberg", 1943),
        ],
        "cams": [
            (0, 7.5300, 46.4730, "Sillerenbühl"),
            (1, 7.4926, 46.4586, "Metschstand"),
            (3, 7.5618, 46.4418, "Engstligenalp"),
            (4, 7.5416, 46.5015, "Tschentenalp"),
        ],
    },
}


# SLF-Schneestationen (WGS84, measurement-api.slf.ch); Messwerte kommen zur Laufzeit über den Code aus data.json
SNOW_STATIONS = {
    "SCH2": (7.83473, 46.57692), "ADE2": (7.58263, 46.43437), "MAE2": (7.94354, 46.61865), "LHO2": (7.94374, 46.58279),
    "ELS2": (7.64164, 46.52960), "FIR2": (8.06440, 46.66878), "OTT2": (7.56164, 46.53970), "FAE2": (7.49525, 46.52041),
    "1GD0": (8.06432, 46.65792), "1MR0": (7.89018, 46.55844), "1GB0": (8.05139, 46.64728), "1AD0": (7.56071, 46.49204),
    "1WE0": (7.92132, 46.60644), "1LB0": (7.91190, 46.58894),
}


def stations(name, v):
    """Projiziert die Schneestationen des Gebiets, die im Bild und höchstens knapp hinter einem Grat liegen."""
    c = Cam(v)

    def ground(E, N):
        h = dem(LON0 + E / MX, LAT0 + N / MY).astype(np.float64)
        if v.get("flat_cut"):
            lon1, lat1, lon2, lat2, vh = v["flat_cut"]
            (aE, aN), (bE, bN) = en(lon1, lat1), en(lon2, lat2)
            dx, dy = float(bE - aE), float(bN - aN)
            side = 1.0 if (dx * (c.N - aN) - dy * (c.E - aE)) > 0 else -1.0
            w = np.clip(((dx * (N - aN) - dy * (E - aE)) / math.hypot(dx, dy) * side + 150.0) / 450.0, 0.0, 1.0)
            h = h * (1.0 - w) + vh * w
        return h * v["exag"]

    out = []
    for code, (lon, lat) in SNOW_STATIONS.items():
        if area_of((lon, lat)) != name:
            continue
        E, N = en([lon], [lat])
        u, w, z = c.project(E, N, ground(E, N) + 25.0)
        x, y = int(round(float(u[0]))), int(round(float(w[0])))
        if z[0] < c.zmin or not (24 <= x <= c.W - 24 and 20 <= y <= c.H - 20) or not c.kept(E, N)[0]:
            continue
        t = np.linspace(c.zmin / z[0], 0.985, 500)
        pe, pn = c.E + (E - c.E) * t, c.N + (N - c.N) * t
        ridge = c.project(pe, pn, np.where(c.kept(pe, pn), ground(pe, pn), -20000.0))[1].min()
        print(f"  {name} {code}: {x},{y}, verdeckt {max(0.0, y - ridge):.0f} px", file=sys.stderr)
        if y - ridge <= 60:
            out.append({"c": code, "x": x, "y": y})
    return out


def update_stations():
    """Nur die Stationspunkte in den bestehenden pano-*.json erneuern (ohne neu zu rendern)."""
    for name, v in VIEWS.items():
        pf = os.path.join(ASSETS, f"pano-{name}.json")
        with open(pf, encoding="utf-8") as fp:
            p = json.load(fp)
        p["snow"] = stations(name, dict(v, w=p["w"], h=p["h"]))
        with open(pf, "w", encoding="utf-8", newline="\n") as fp:
            json.dump(p, fp, ensure_ascii=False, separators=(",", ":"))


def area_of(c):
    return min(CENTERS, key=lambda k: math.hypot((c[0] - CENTERS[k][0]) * 0.69, c[1] - CENTERS[k][1]))


def lift_points(geo, area):
    return np.array([q[:2] for k, cs in geo["lifts"].items() if k.startswith(area + "|")
                     for part in cs[0]["p"] for q in part if not (len(q) > 2 and q[2])])


def area_pistes(geo, area, lp, near=1500):
    LE, LN = en(lp[:, 0], lp[:, 1])
    out = []
    for p in geo["pistes"]:
        if len(p["c"]) < 2 or area_of(p["c"][len(p["c"]) // 2]) != area:
            continue
        c = np.asarray(p["c"])
        E, N = en(c[:, 0], c[:, 1])
        if ((E[:, None] - LE[None]) ** 2 + (N[:, None] - LN[None]) ** 2).min() <= near * near:
            out.append(p)
    return out


def overlay(v, hgrid, dep, g0, geo, area, pistes):
    E0, N1 = g0
    c = Cam(v)
    W, H = c.W, c.H

    def ground(E, N):
        return bilinear(hgrid, (N1 - N) / CELL, (E - E0) / CELL)

    def line(pts, kind):
        lon = np.array([p[0] for p in pts], dtype=np.float64)
        lat = np.array([p[1] for p in pts], dtype=np.float64)
        tun = np.array([p[2] if len(p) > 2 else 0 for p in pts], dtype=np.int32)
        E, N = en(lon, lat)
        seg = np.hypot(np.diff(E), np.diff(N))
        n = np.maximum(1, (seg / 18.0).astype(int))
        TT = np.concatenate([np.full(n[i], tun[i]) for i in range(len(seg))] + [tun[-1:]])
        EE = np.concatenate([np.linspace(E[i], E[i + 1], n[i], endpoint=False) for i in range(len(seg))] + [E[-1:]])
        NN = np.concatenate([np.linspace(N[i], N[i + 1], n[i], endpoint=False) for i in range(len(seg))] + [N[-1:]])
        g = ground(EE, NN)
        if kind in ("chair", "gondola", "cable", "drag"):
            t = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(EE), np.diff(NN)))])
            t = t / max(float(t[-1]), 1.0)
            cab = g[0] + 15.0 + (g[-1] + 15.0 - g[0] - 15.0) * t
            h = np.maximum(g + (6.0 if kind == "drag" else 14.0), cab if kind != "drag" else g + 6.0)
        else:
            h = g + 5.0
        u, w, z = c.project(EE, NN, h)
        ui = np.clip(u.astype(int), 0, W - 1)
        wi = np.clip(w.astype(int), 0, H - 1)
        inside = (u >= -40) & (u <= W + 40) & (w >= -40) & (w <= H + 40) & (z > c.zmin * 0.5) & c.kept(EE, NN)
        d = dep[wi, ui]
        # Grosszügige Tiefen-Toleranz für Bahnen (damit einzelne Kuppen keine Bahn verdecken)
        tol = 1.08 if kind != "piste" else 1.025
        off = 180.0 if kind != "piste" else 70.0
        vis = inside & (TT == 0) & (z <= d * tol + off) & (u >= 0) & (u < W) & (w >= 0) & (w < H)
        out, last = [], None
        for i in range(len(u)):
            if not inside[i]:
                if out and out[-1] is not None:
                    out.append(None)
                last = None
                continue
            p = [int(round(float(u[i]))), int(round(float(w[i]))), int(vis[i])]
            if last and abs(p[0] - last[0]) + abs(p[1] - last[1]) < 2 and p[2] == last[2] and i < len(u) - 1:
                continue
            out.append(p)
            last = p
        parts, cur = [], []
        for p in out:
            if p is None:
                if len(cur) > 1:
                    parts.append(cur)
                cur = []
            else:
                cur.append(p)
        if len(cur) > 1:
            parts.append(cur)
        return parts

    lifts = {}
    vis_l, hid_l = 0, 0
    for key, cands in geo["lifts"].items():
        if not key.startswith(area + "|"):
            continue
        lc = []
        for cnd in cands:
            ps = [q for part in cnd["p"] for q in line(part, cnd["k"])]
            lc.append({"k": cnd["k"], "p": ps})
        if any(x["p"] for x in lc):
            lifts[key] = lc
            for pt in [q for part in lc[0]["p"] for q in part]:
                if pt[2]: vis_l += 1
                else: hid_l += 1

    out_p = []
    for p in pistes:
        for q in line(p["c"], "piste"):
            if any(x[2] for x in q):
                item = {"d": p["d"], "p": q}
                if p.get("r"):
                    item["r"] = p["r"]
                out_p.append(item)

    def proj_pt(lon, lat, lift_m=20.0):
        E, N = en(lon, lat)
        g = float(ground(E, N))
        u, w, z = c.project(float(E), float(N), g + lift_m)
        ui, wi = int(round(float(u))), int(round(float(w)))
        if 24 <= ui <= W - 24 and 20 <= wi <= H - 20 and float(z) > 100 and c.kept(float(E), float(N)):
            return ui, wi
        return None

    lm = LANDMARKS.get(area, {})
    peaks, places, cams = [], [], []
    for lon, lat, nm, elev in lm.get("peaks", []):
        pt = proj_pt(lon, lat, 35.0)
        if pt:
            peaks.append({"n": nm, "e": elev, "x": pt[0], "y": pt[1]})
    for lon, lat, nm, elev in lm.get("places", []):
        pt = proj_pt(lon, lat, 15.0)
        if pt:
            places.append({"n": nm, "e": elev, "x": pt[0], "y": pt[1]})
    for idx, lon, lat, nm in lm.get("cams", []):
        pt = proj_pt(lon, lat, 25.0)
        if pt:
            cams.append({"i": idx, "n": nm, "x": pt[0], "y": pt[1]})

    print(f"  {area}: lifts {len(lifts)} (vis {vis_l}/{vis_l+hid_l} pts), pistes {len(out_p)}, peaks {len(peaks)}, places {len(places)}, cams {len(cams)}", file=sys.stderr)
    return {"lifts": lifts, "pistes": out_p, "peaks": peaks, "places": places, "cams": cams}


def main():
    only = sys.argv[1:] or list(VIEWS)
    pv = float(os.environ.get("PREVIEW", "1.0"))
    dbg = os.environ.get("DEBUG_DIR", "")
    geo = json.load(open(os.path.join(HERE, "..", "data", "geo.json"), encoding="utf-8"))
    cache = {}
    for name in only:
        v = dict(VIEWS[name], w=int(round(BASE_W * pv)), h=int(round(BASE_H * pv)))
        ext = v.get("ext", EXT)
        tag = "" if ext == EXT else "_" + name
        if ext not in cache:
            E0, N1, GW, GH, lon, lat = grid(ext)
            print("grid", name, GW, GH, file=sys.stderr)
            h_raw = dem(lon, lat)
            lc = worldcover(lon, lat, ext, tag)
            cache[ext] = (E0, N1, h_raw, lc)
        E0, N1, h_raw, lc = cache[ext]
        h_use = h_raw
        if v.get("flat_cut"):
            lon1, lat1, lon2, lat2, vh = v["flat_cut"]
            aE, aN = en(lon1, lat1)
            bE, bN = en(lon2, lat2)
            cE, cN = en(v["lon"], v["lat"])
            dx, dy = float(bE - aE), float(bN - aN)
            ln = math.hypot(dx, dy)
            E_g = E0 + np.arange(h_raw.shape[1], dtype=np.float64) * CELL
            N_g = N1 - np.arange(h_raw.shape[0], dtype=np.float64) * CELL
            EE, NN = np.meshgrid(E_g, N_g)
            side = 1.0 if (dx * (cN - aN) - dy * (cE - aE)) > 0 else -1.0
            dist = ((dx * (NN - aN) - dy * (EE - aE)) / ln) * side  # >0 = Kameraseite
            w_flat = np.clip((dist + 150.0) / 450.0, 0.0, 1.0).astype(np.float32)
            h_use = h_raw * (1.0 - w_flat) + vh * w_flat
        h_s = gaussian_filter(h_use, sigma=0.75)
        tex_l = build_texture(h_use, lc, v["bearing"], v["exag"], dark=False)
        tex_d = build_texture(h_use, lc, v["bearing"], v["exag"], dark=True)
        im_l, im_d, dep = render_pair(v, h_s * v["exag"], tex_l, tex_d, (E0, N1))

        fl = os.path.join(ASSETS, f"pano-{name}.webp")
        fd = os.path.join(ASSETS, f"pano-{name}-dark.webp")
        im_l.save(fl, "WEBP", quality=82, method=6)
        im_d.save(fd, "WEBP", quality=82, method=6)

        lp = lift_points(geo, name)
        pistes = area_pistes(geo, name, lp)
        ov = overlay(v, h_s * v["exag"], dep, (E0, N1), geo, name, pistes)
        pf = os.path.join(ASSETS, f"pano-{name}.json")
        with open(pf, "w", encoding="utf-8") as fp:
            json.dump({"img": f"assets/pano-{name}.webp", "imgDark": f"assets/pano-{name}-dark.webp",
                       "w": v["w"], "h": v["h"], **ov, "snow": stations(name, v)}, fp, ensure_ascii=False, separators=(",", ":"))
        if dbg:
            os.makedirs(dbg, exist_ok=True)
            di = im_l.copy()
            dr = ImageDraw.Draw(di)
            for k, cs in ov["lifts"].items():
                for part in cs[0]["p"]:
                    for i in range(1, len(part)):
                        a, b = part[i - 1], part[i]
                        dr.line((a[0], a[1], b[0], b[1]), fill=(25, 165, 80) if a[2] and b[2] else (140, 145, 155), width=3)
            di.save(os.path.join(dbg, f"dbg_{name}.png"))
        print(f"  saved {os.path.basename(fl)} ({os.path.getsize(fl)} B), {os.path.basename(fd)} ({os.path.getsize(fd)} B)", file=sys.stderr)


if __name__ == "__main__":
    update_stations() if sys.argv[1:] == ["stations"] else main()
