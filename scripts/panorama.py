#!/usr/bin/env python3
"""Rendert pro Skigebiet eine Panoramaansicht aus echten Höhen- und Landbedeckungsdaten
und projiziert die echten Lift- und Pistenlinien aus data/geo.json in dieselbe Kamera.

Blickwinkel: wie die offiziellen Pistenpläne (GW von Nordwesten auf die Eiger-Nordwand,
First von Süden, Mürren von Osten). Die Kameras wurden einmalig an bekannte Punkte in diesen
Plänen angepasst. Übernommen wird nur der Blickwinkel, das Bild selbst entsteht hier aus Messdaten.

Ausgabe: assets/pano-<gebiet>.webp und assets/pano.json (Bildkoordinaten aller Linien,
mit Sichtbarkeit pro Punkt, damit Tunnel und verdeckte Stücke gestrichelt gezeichnet werden).

Einmalig lokal ausführen:  pip install numpy pillow requests rasterio && python scripts/panorama.py [gw fi mu ad]
Schnelle Probebilder:      PREVIEW=0.35 python scripts/panorama.py ad   (landen in $TMPDIR, nicht in assets/)
Höhen: swisstopo swissALTI3D (Lücken: Terrain Tiles, AWS Open Data). Relief und Orthofoto: swisstopo
(Reliefschattierung swissALTI3D, SWISSIMAGE; Geodaten © swisstopo). Wald/Gletscher: ESA WorldCover 2021 (CC BY 4.0).
"""
import json, math, os, sys
import numpy as np, requests
from PIL import Image

CENTERS = {"gw": (7.955, 46.595), "fi": (8.055, 46.650), "mu": (7.870, 46.560), "ad": (7.510, 46.463)}  # wie geo.py
HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "..", "assets")
TMP = os.environ.get("TMPDIR", "/tmp")
LON0, LAT0 = 7.95, 46.60
MX, MY = 111320 * math.cos(math.radians(LAT0)), 110574.0
EXT = (7.62, 46.36, 8.30, 46.80)  # lon0, lat0, lon1, lat1
CELL = 12.0  # m
Z = 13


def en(lon, lat):
    return (np.asarray(lon) - LON0) * MX, (np.asarray(lat) - LAT0) * MY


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
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


def grid(ext=EXT, cell=CELL):
    E0, N0 = en(ext[0], ext[1])
    E1, N1 = en(ext[2], ext[3])
    W, H = int((E1 - E0) / cell), int((N1 - N0) / cell)
    E = E0 + np.arange(W) * cell
    N = N1 - np.arange(H) * cell  # Zeile 0 = Norden
    lon = LON0 + E / MX
    lat = LAT0 + N / MY
    return E0, N1, W, H, lon, lat


def dem(lon, lat):
    n = 2 ** Z
    tx = (lon + 180) / 360 * n
    ty = (1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * n
    x0, x1, y0, y1 = int(tx.min()), int(tx.max()), int(ty.min()), int(ty.max())
    mos = np.vstack([np.hstack([terrarium(Z, x, y) for x in range(x0, x1 + 1)]) for y in range(y0, y1 + 1)])
    gx = (tx - x0) * 256 - 0.5
    gy = (ty - y0) * 256 - 0.5
    GX, GY = np.meshgrid(gx, gy)
    return bilinear(mos, GY, GX)


def lv95(lon, lat):
    # Näherungsformeln swisstopo (WGS84 -> LV95, Genauigkeit ~1 m)
    p = (np.asarray(lat) * 3600 - 169028.66) / 10000
    l = (np.asarray(lon) * 3600 - 26782.5) / 10000
    E = 2600072.37 + 211455.93 * l - 10938.51 * l * p - 0.36 * l * p * p - 44.54 * l ** 3
    N = 1200147.07 + 308807.95 * p + 3745.25 * l * l + 76.63 * p * p - 194.56 * l * l * p + 119.79 * p ** 3
    return E, N


ALTI = 10.0  # m, Rasterweite des swissALTI3D-Mosaiks


def alti3d(ext, tag):
    """swissALTI3D-Mosaik in LV95 (2-m-Kacheln, über die COG-Übersichten auf 10 m gemittelt)."""
    f = os.path.join(TMP, f"alti3d{tag}.npz")
    if os.path.exists(f):
        z = np.load(f)
        return z["a"], float(z["e0"]), float(z["n1"])
    import rasterio
    from rasterio.enums import Resampling
    from concurrent.futures import ThreadPoolExecutor
    os.environ.update(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif")
    cE, cN = lv95([ext[0], ext[2], ext[0], ext[2]], [ext[1], ext[1], ext[3], ext[3]])
    e0, e1 = int(cE.min() // 1000), int(cE.max() // 1000) + 1
    n0, n1 = int(cN.min() // 1000), int(cN.max() // 1000) + 1
    tiles = {}
    url = (f"https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissalti3d/items"
           f"?bbox={ext[0]},{ext[1]},{ext[2]},{ext[3]}&limit=100")
    while url:
        d = requests.get(url, timeout=60).json()
        for it in d["features"]:
            yr, en_ = it["id"].split("_")[1:3]
            e, n = map(int, en_.split("-"))
            href = next((a["href"] for k, a in it["assets"].items() if "_2_" in k and k.endswith(".tif")), None)
            if href and ((e, n) not in tiles or tiles[(e, n)][0] < yr):
                tiles[(e, n)] = (yr, href)
        url = next((l["href"] for l in d.get("links", []) if l["rel"] == "next"), None)
    k = int(1000 / ALTI)
    a = np.full(((n1 - n0) * k, (e1 - e0) * k), np.nan, np.float32)
    print("swissALTI3D", len(tiles), "Kacheln", file=sys.stderr)

    def get(item):
        (e, n), (_, href) = item
        if not (e0 <= e < e1 and n0 <= n < n1):
            return
        for _ in range(3):
            try:
                with rasterio.open("/vsicurl/" + href) as r:
                    t = r.read(1, out_shape=(k, k), resampling=Resampling.average)
                break
            except Exception:
                t = None
        if t is not None:
            t[t < -100] = np.nan
            a[(n1 - n - 1) * k:(n1 - n) * k, (e - e0) * k:(e - e0 + 1) * k] = t

    with ThreadPoolExecutor(16) as ex:
        list(ex.map(get, tiles.items()))
    np.savez_compressed(f, a=a, e0=e0 * 1000, n1=n1 * 1000)
    return a, e0 * 1000.0, n1 * 1000.0


def heights(lon, lat, ext, tag):
    """Höhen aus swissALTI3D; Lücken (Ausland) mit Terrain Tiles füllen."""
    a, e0, n1 = alti3d(ext, tag)
    LON, LAT = np.meshgrid(lon, lat)
    E, N = lv95(LON, LAT)
    h = bilinear(a, (n1 - N) / ALTI - 0.5, (E - e0) / ALTI - 0.5)
    bad = ~np.isfinite(h)
    if bad.any():
        h[bad] = dem(lon, lat)[bad]
    return h.astype(np.float32)


def wmts(layer, fmt, z, lon, lat):
    """swisstopo-WMTS-Kacheln (Web Mercator) auf das Raster (lon, lat) abtasten, Werte 0..1."""
    d = os.path.join(TMP, "wmts", layer)
    os.makedirs(d, exist_ok=True)
    n = 2 ** z
    tx = (np.asarray(lon) + 180) / 360 * n
    ty = (1 - np.arcsinh(np.tan(np.radians(np.asarray(lat)))) / np.pi) / 2 * n
    x0, x1, y0, y1 = int(tx.min()), int(tx.max()), int(ty.min()), int(ty.max())
    from concurrent.futures import ThreadPoolExecutor

    def tile(xy):
        x, y = xy
        f = os.path.join(d, f"{z}_{x}_{y}.{fmt}")
        if not os.path.exists(f):
            r = requests.get(f"https://wmts.geo.admin.ch/1.0.0/{layer}/default/current/3857/{z}/{x}/{y}.{fmt}", timeout=60)
            if r.status_code != 200:
                return np.full((256, 256, 3), 255, np.uint8)
            open(f, "wb").write(r.content)
        return np.asarray(Image.open(f).convert("RGB"))

    xy = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    with ThreadPoolExecutor(12) as ex:
        tl = list(ex.map(tile, xy))
    cols = x1 - x0 + 1
    mos = np.vstack([np.hstack(tl[r * cols:(r + 1) * cols]) for r in range(y1 - y0 + 1)])
    GX, GY = np.meshgrid((tx - x0) * 256 - 0.5, (ty - y0) * 256 - 0.5)
    out = np.empty(GX.shape + (3,), np.float32)
    for c in range(3):  # pro Kanal, damit der Speicher klein bleibt
        out[..., c] = bilinear(mos[..., c].astype(np.float32), GY, GX) / 255
    return out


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
    return a[np.ix_(iy, ix)]


def bilinear(a, y, x):
    y = np.clip(y, 0, a.shape[0] - 1.001)
    x = np.clip(x, 0, a.shape[1] - 1.001)
    i, j = y.astype(np.int32), x.astype(np.int32)
    fy, fx = (y - i), (x - j)
    if a.ndim == 3:
        fy, fx = fy[..., None], fx[..., None]
    return (a[i, j] * (1 - fx) * (1 - fy) + a[i, j + 1] * fx * (1 - fy)
            + a[i + 1, j] * (1 - fx) * fy + a[i + 1, j + 1] * fx * fy)


def blur(a, r):
    p = max(1, int(math.ceil(3 * r)))
    k = np.exp(-0.5 * (np.arange(-p, p + 1) / r) ** 2).astype(np.float32)
    k /= k.sum()
    a = np.pad(a, p, mode="edge")
    a = sum(k[i] * a[:, i:i + a.shape[1] - 2 * p] for i in range(len(k)))
    a = sum(k[i] * a[i:i + a.shape[0] - 2 * p, :] for i in range(len(k)))
    return a


# ---------------- Textur ----------------
def texture(h, lc, rel, ortho, sun, exag, cell):
    """Winterbild aus swisstopo-Daten: Form aus swissALTI3D, Feinrelief aus der swisstopo-Reliefschattierung,
    Fels- und Waldstruktur aus SWISSIMAGE. Schlicht gehalten: Schnee weiss, Fels grau, Wald gedämpft."""
    sy_, sx_ = np.gradient(h / exag, cell)
    slope = np.degrees(np.arctan(np.hypot(sx_, sy_)))
    gy, gx = np.gradient(h, cell)
    gy = -gy  # Zeile 0 = Norden
    nl = np.sqrt(gx ** 2 + gy ** 2 + 1)
    nx_, ny_, nz_ = -gx / nl, -gy / nl, 1 / nl
    lam = np.clip(nx_ * sun[0] + ny_ * sun[1] + nz_ * sun[2], 0, 1)
    del gx, gy, sx_, sy_, nx_, ny_
    # Feinrelief: nur der Hochpass der swisstopo-Schattierung (deren feste NW-Sonne soll nicht gegen unsere arbeiten)
    r = rel[..., 0]
    det = r - blur(r, 48 / cell)
    det = np.clip(det / (det.std() + 1e-6), -3, 3)
    lum = ortho[..., 0] * 0.3 + ortho[..., 1] * 0.59 + ortho[..., 2] * 0.11
    green = ortho[..., 1] - np.maximum(ortho[..., 0], ortho[..., 2])

    snow = np.array([0.985, 0.99, 1.0], np.float32)
    rock = np.array([0.75, 0.77, 0.82], np.float32)
    dark_rock = np.array([0.47, 0.50, 0.57], np.float32)
    tree = np.array([0.47, 0.55, 0.55], np.float32)
    ice = np.array([0.92, 0.955, 1.0], np.float32)
    water = np.array([0.72, 0.80, 0.88], np.float32)

    alb = np.broadcast_to(snow, h.shape + (3,)).copy()
    # Fels: steile Hänge (auf Fels-Flächen schon ab geringerer Neigung); Farbe aus dem Orthofoto = echte Schichtung
    bare = (lc == 60) | ((lum > 0.45) & (green < 0) & (slope > 28))
    thr = np.where(bare, 35, 43) - np.clip(det, -1, 1) * 2
    rk = np.clip((slope - thr) / 8, 0, 1)
    shade = np.clip((blur(lum, 6 / cell) - 0.18) / 0.45, 0, 1)  # leicht geglättet: steile Wände werden sonst streifig
    rcol = dark_rock + (rock - dark_rock) * shade[..., None]
    alb += (rcol - alb) * rk[..., None]
    gl = (lc == 70) & (slope < 36)
    alb[gl] = ice
    # Wald: Bestand aus WorldCover, Dichte (Baumgruppen, Schneisen) aus dem Orthofoto
    fd = np.clip(blur((lc == 10).astype(np.float32), 8 / cell) * 1.3, 0, 1)
    dens = np.clip((0.36 - lum) / 0.22, 0, 1) * np.clip(green * 12 + 0.6, 0, 1)
    alb += (tree - alb) * (fd * (0.12 + 0.62 * dens))[..., None]
    alb[lc == 80] = water

    amb = np.array([0.72, 0.78, 0.89], np.float32)  # helle, kühle Schatten
    sunc = np.array([0.40, 0.38, 0.33], np.float32)
    sky = (0.82 + 0.18 * nz_)[..., None]
    light = amb * sky + sunc * lam[..., None]
    light *= (1 + 0.07 * det)[..., None]
    return np.clip(alb * light, 0, 1.15).astype(np.float32)


# ---------------- Kamera ----------------
class Cam:
    def __init__(s, v):
        s.E, s.N = en(v["lon"], v["lat"])
        s.Hc = v["alt"]
        b = math.radians(v["bearing"])
        s.sb, s.cb = math.sin(b), math.cos(b)
        s.W, s.H = v["w"], v["h"]
        s.F = s.W / 2 / math.tan(math.radians(v["fov"] / 2))
        s.V0 = s.H * v["horizon"]  # Zeile des Horizonts (Scherung statt Neigung)
        s.B = v.get("bend", 0) * 1e-6  # >0 hebt entferntes Gelände an (wie gemalte Panoramen)
        # Schnittlinie: Gelände auf der Kameraseite wird weggelassen (Vordergrund freistellen)
        a, b = en(v["cut"][0], v["cut"][1]), en(v["cut"][2], v["cut"][3])
        s.cut = (float(a[0]), float(a[1]), float(b[0] - a[0]), float(b[1] - a[1]))
        s.side = s.cross(s.E, s.N) > 0

    def cross(s, E, N):
        x0, y0, dx, dy = s.cut
        return dx * (N - y0) - dy * (E - x0)

    def kept(s, E, N):
        return (s.cross(E, N) > 0) != s.side

    def project(s, E, N, h):
        dx, dy = E - s.E, N - s.N
        z = dx * s.sb + dy * s.cb
        x = dx * s.cb - dy * s.sb
        d2 = dx * dx + dy * dy
        hh = h - s.Hc + s.B * d2
        zs = np.maximum(z, 1)
        return s.W / 2 + s.F * x / zs, s.V0 - s.F * hh / zs, z


def render(v, hgrid, tex, g0, fine=None):
    E0, N1 = g0
    ss = 2
    vv = dict(v, w=v["w"] * ss, h=v["h"] * ss)
    c = Cam(vv)
    W, H = c.W, c.H
    S = 4200
    zs = np.geomspace(400, 65000, S).astype(np.float32)
    s = ((np.arange(W) + 0.5 - W / 2) / c.F).astype(np.float32)
    vbuf = np.empty((S, W), np.float32)
    gone = np.empty((S, W), bool)
    cbuf = np.empty((S, W, 3), np.float16)
    haze = np.array([0.95, 0.965, 0.99], np.float32)
    for k, z in enumerate(zs):
        x = s * z
        E = c.E + z * c.sb + x * c.cb
        N = c.N + z * c.cb - x * c.sb
        gx = (E - E0) / CELL
        gy = (N1 - N) / CELL
        h = bilinear(hgrid, gy, gx)
        out = (gx < 0) | (gy < 0) | (gx > hgrid.shape[1] - 2) | (gy > hgrid.shape[0] - 2) | ~c.kept(E, N)
        h[out] = -20000  # ausserhalb oder weggeschnitten: nichts
        gone[k] = out
        d2 = z * z + x * x
        vbuf[k] = c.V0 - c.F * (h - c.Hc + c.B * d2) / z
        col = bilinear(tex, gy, gx)
        if fine:  # Nahbereich: feinere Textur, am Rand weich eingeblendet
            fE0, fN1, fc, ftex = fine
            fx, fy = (E - fE0) / fc, (fN1 - N) / fc
            edge = np.minimum(np.minimum(fx, fy), np.minimum(ftex.shape[1] - 2 - fx, ftex.shape[0] - 2 - fy)) * fc
            m = edge > 0
            if m.any():
                w = np.clip(edge[m] / 700, 0, 1)[:, None]
                col[m] = col[m] * (1 - w) + bilinear(ftex, fy[m], fx[m]) * w
        t = 1 - math.exp(-z / 45000)
        cbuf[k] = col + (haze - col) * (t * 0.7)
    ymin = np.minimum.accumulate(vbuf, axis=0)
    rows = np.arange(H, dtype=np.float32) + 0.5
    img = np.empty((H, W, 3), np.float32)
    depth = np.full((H, W), np.inf, np.float32)
    top = np.array([0.96, 0.975, 0.995], np.float32)
    hor = np.array([0.99, 0.995, 1.0], np.float32)
    tt = np.clip(rows / max(c.V0, 1), 0, 1)[:, None] ** 1.6
    skycol = top + (hor - top) * tt
    fog = np.array([0.97, 0.98, 0.995], np.float32)
    for j in range(W):
        k = np.searchsorted(-ymin[:, j], -rows, side="left")
        hit = k < S
        img[:, j] = skycol
        # zwischen den beiden Tiefenschichten interpolieren, in denen die Zeile das Gelände trifft:
        # sonst werden steile Wände zu Streifen gezogen
        kk = np.clip(k, 1, S - 1)
        v0, v1 = vbuf[kk - 1, j], vbuf[kk, j]
        t = np.clip((v0 - rows) / np.maximum(v0 - v1, 1e-3), 0, 1)
        col = cbuf[kk - 1, j].astype(np.float32) * (1 - t[:, None]) + cbuf[kk, j].astype(np.float32) * t[:, None]
        img[hit, j] = col[hit]
        depth[hit, j] = (zs[kk - 1] * (1 - t) + zs[kk] * t)[hit]
        # Schnittkante: unter der ersten Geländezeile nach weggelassenem Gelände nur Dunst
        kk = np.clip(k, 1, S - 1)
        wall = hit & gone[kk - 1, j] & (rows > vbuf[kk, j] + 1)
        img[wall, j] = fog
        depth[wall, j] = np.inf
    im = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
    im = im.resize((v["w"], v["h"]), Image.LANCZOS)
    # Tiefenpuffer in Endauflösung (Minimum der 2x2-Blöcke)
    dep = depth.reshape(v["h"], ss, v["w"], ss).min(axis=(1, 3))
    return im, dep


def overlay(v, hgrid, dep, g0, geo, area):
    E0, N1 = g0
    c = Cam(v)

    def ground(E, N):
        return bilinear(hgrid, (N1 - N) / CELL, (E - E0) / CELL)

    def line(pts, kind):
        lon = np.array([p[0] for p in pts])
        lat = np.array([p[1] for p in pts])
        tun = np.array([p[2] if len(p) > 2 else 0 for p in pts])
        E, N = en(lon, lat)
        # verdichten (alle ~15 m)
        seg = np.hypot(np.diff(E), np.diff(N))
        n = np.maximum(1, (seg / 15).astype(int))
        TT = np.concatenate([np.full(n[i], tun[i]) for i in range(len(seg))] + [tun[-1:]])
        EE = np.concatenate([np.linspace(E[i], E[i + 1], n[i], endpoint=False) for i in range(len(seg))] + [E[-1:]])
        NN = np.concatenate([np.linspace(N[i], N[i + 1], n[i], endpoint=False) for i in range(len(seg))] + [N[-1:]])
        g = ground(EE, NN)
        if kind in ("chair", "gondola", "cable", "drag"):
            t = np.concatenate([[0], np.cumsum(np.hypot(np.diff(EE), np.diff(NN)))])
            t = t / max(t[-1], 1)
            cab = g[0] + 12 + (g[-1] + 12 - g[0] - 12) * t
            h = np.maximum(g + (4 if kind == "drag" else 10), cab if kind != "drag" else g + 4)
        else:
            h = g + 3
        u, w, z = c.project(EE, NN, h)
        ui = np.clip(u.astype(int), 0, v["w"] - 1)
        wi = np.clip(w.astype(int), 0, v["h"] - 1)
        inside = (u >= -50) & (u <= v["w"] + 50) & (w >= -50) & (w <= v["h"] + 50) & (z > 50) & c.kept(EE, NN)
        d = dep[wi, ui]
        vis = inside & (TT == 0) & (z <= d * 1.015 + 40) & (u >= 0) & (u < v["w"]) & (w >= 0) & (w < v["h"])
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
        # in Stücke ohne Lücken zerlegen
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
    for key, cands in geo["lifts"].items():
        if not key.startswith(area + "|"):  # nur das eigene Gebiet, sonst ragen Nachbargebiete ins Bild
            continue
        lc = []
        for cnd in cands:
            ps = [q for part in cnd["p"] for q in line(part, cnd["k"])]
            lc.append({"k": cnd["k"], "p": ps})
        if any(x["p"] for x in lc):
            lifts[key] = lc
    pistes = []
    for p in geo["pistes"]:
        c0 = p["c"][len(p["c"]) // 2]
        if min(CENTERS, key=lambda k: math.hypot((c0[0] - CENTERS[k][0]) * 0.69, c0[1] - CENTERS[k][1])) != area:
            continue
        for q in line(p["c"], "piste"):
            if any(x[2] for x in q):
                item = {"d": p["d"], "p": [x for x in q]}
                if p.get("r"):
                    item["r"] = p["r"]
                pistes.append(item)

    return {"lifts": lifts, "pistes": pistes}


# Kameras: Position (lon/lat, Höhe in überhöhten Metern), Blickrichtung, Öffnungswinkel,
# Horizontlage, Überhöhung, Biegung und Nahgrenze (näheres Gelände wird weggelassen,
# damit kein Vordergrund die Sicht verdeckt). An die offiziellen Pläne angepasst.
VIEWS = {
    "gw": dict(lon=7.9245, lat=46.6520, alt=5697, bearing=141.0, fov=59.7, horizon=0.136, bend=0.0, exag=1.45,
               cut=[7.90, 46.6345, 8.04, 46.6265], near=(7.87, 46.535, 8.06, 46.64)),  # Lütschental: Nordhang weg
    "fi": dict(lon=8.0803, lat=46.5269, alt=5500, bearing=-10.2, fov=30.0, horizon=0.165, bend=4.46, exag=1.45,
               cut=[7.98, 46.6175, 8.12, 46.6315], near=(8.015, 46.60, 8.105, 46.69)),  # Grindelwald: alles südlich weg
    "mu": dict(lon=8.0162, lat=46.5842, alt=5500, bearing=263.0, fov=36.0, horizon=-0.06, bend=0.0, exag=1.45,
               cut=[7.922, 46.62, 7.912, 46.54], near=(7.805, 46.53, 7.93, 46.61)),  # Lauterbrunnental: Wengener Seite weg, inkl. Lauterbrunnen & Stechelberg
    # Adelboden-Lenk: eigene, nähere Kamera von Nordosten; Engstligenalp links, Adelboden vorne, Lenk rechts, Wildstrubel hinten.
    # Kamera so gewählt, dass alle Anlagen das Bild füllen (statt der weiten, kleinteiligen Sicht des offiziellen Plans).
    "ad": dict(lon=7.6000, lat=46.5600, alt=5000, bearing=203.0, fov=40.0, horizon=0.10, bend=0.0, exag=1.45,
               cut=[7.35, 46.512, 7.70, 46.512], ext=(7.28, 46.28, 7.80, 46.62), near=(7.425, 46.405, 7.61, 46.525)),
}
for _v in VIEWS.values():
    _v.update(w=2400, h=1744)


FINE = 5.0  # m, Rasterweite der Nahbereichs-Textur
RELIEF, ORTHO = "ch.swisstopo.swissalti3d-reliefschattierung", "ch.swisstopo.swissimage"


def main():
    only = [a for a in sys.argv[1:] if not a.startswith("{")] or list(VIEWS)
    for a in sys.argv[1:]:
        if a.startswith("{"):
            for k, o in json.loads(a).items():
                VIEWS[k].update(o)
    pv = float(os.environ.get("PREVIEW", "1"))  # z.B. PREVIEW=0.35 für schnelle Probebilder der Kamera
    geo = json.load(open(os.path.join(HERE, "..", "data", "geo.json"), encoding="utf-8"))
    cache = {}
    for name in only:
        v = dict(VIEWS[name])
        v.update(w=int(v["w"] * pv), h=int(v["h"] * pv))
        ext = v.get("ext", EXT)
        tag = "" if ext == EXT else "_" + name
        if ext not in cache:
            E0, N1, W, H, lon, lat = grid(ext)
            print("grid", name, W, H, file=sys.stderr)
            h = blur(heights(lon, lat, ext, tag), 1.0)
            lc = worldcover(lon, lat, ext, tag)
            rel = wmts(RELIEF, "png", 13, lon, lat)
            ortho = wmts(ORTHO, "jpeg", 13, lon, lat)
            cache.clear()
            cache[ext] = (E0, N1, h, lc, rel, ortho)
        E0, N1, h, lc, rel, ortho = cache[ext]
        b = math.radians(v["bearing"])
        # Sonne von links (leicht von hinten), 32° hoch: Grate und Mulden werden lesbar
        az = b + math.pi + math.radians(80)
        el = math.radians(32)
        sun = (math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el))
        hx = h * v["exag"]
        tex = texture(hx, lc, rel, ortho, sun, v["exag"], CELL)
        # Nahbereich rund ums Skigebiet in feinerer Auflösung (swisstopo-Kacheln Zoom 15)
        fE0, fN1, _, _, flon, flat = grid(v["near"], FINE)
        fh = heights(flon, flat, ext, tag) * v["exag"]
        ftex = texture(fh, worldcover(flon, flat, ext, tag), wmts(RELIEF, "png", 15, flon, flat),
                       wmts(ORTHO, "jpeg", 15, flon, flat), sun, v["exag"], FINE)
        del fh
        im, dep = render(v, hx, tex, (E0, N1), (fE0, fN1, FINE, ftex))
        del ftex, tex
        f = os.path.join(ASSETS, f"pano-{name}.webp")
        if pv != 1:
            f = os.path.join(TMP, f"pano-{name}-preview.webp")
        im.save(f, "WEBP", quality=70, method=6)
        ov = overlay(v, hx, dep, (E0, N1), geo, name)
        pf = os.path.join(ASSETS if pv == 1 else TMP, f"pano-{name}.json")
        with open(pf, "w", encoding="utf-8") as fp:
            json.dump({"img": f"assets/pano-{name}.webp", "w": v["w"], "h": v["h"], **ov}, fp, ensure_ascii=False, separators=(",", ":"))
        print(name, f, os.path.getsize(f), pf, os.path.getsize(pf), "lifts", len(ov["lifts"]), "pistes", len(ov["pistes"]), file=sys.stderr)


if __name__ == "__main__":
    main()
