#!/usr/bin/env python3
"""Rendert pro Skigebiet eine flache Pistenkarte (2D, von oben) mit plastischem Relief
und legt die echten Lift- und Pistenlinien aus data/geo.json exakt darüber.

Flach statt Panorama: keine Bahn verschwindet hinter einem Berg oder schrumpft in der Ferne.
Die Karte ist so gedreht wie die offiziellen Pläne (GW: Eiger oben, Mürren: Schilthorn oben ...),
das Licht fällt von links oben ein, dadurch wirkt das Relief räumlich.

Ausgabe: assets/pano-<gebiet>.webp und assets/pano-<gebiet>.json (Bildkoordinaten aller Linien;
Tunnelstücke mit Sichtbarkeit 0, damit sie gestrichelt gezeichnet werden).

Einmalig lokal ausführen:  pip install numpy pillow requests rasterio && python scripts/panorama.py [gw fi mu ad]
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


def dem(lon, lat):
    n = 2 ** Z
    tx = (lon + 180) / 360 * n
    ty = (1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * n
    x0, x1, y0, y1 = int(tx.min()), int(tx.max()), int(ty.min()), int(ty.max())
    mos = np.vstack([np.hstack([terrarium(Z, x, y) for x in range(x0, x1 + 1)]) for y in range(y0, y1 + 1)])
    return bilinear(mos, (ty - y0) * 256 - 0.5, (tx - x0) * 256 - 0.5)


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
    E, N = lv95(lon, lat)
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
    GX, GY = (tx - x0) * 256 - 0.5, (ty - y0) * 256 - 0.5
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
    return a[iy, ix]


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
    gy = -gy  # Zeile 0 = oben
    nl = np.sqrt(gx ** 2 + gy ** 2 + 1)
    nx_, ny_, nz_ = -gx / nl, -gy / nl, 1 / nl
    lam = np.clip(nx_ * sun[0] + ny_ * sun[1] + nz_ * sun[2], 0, 1)
    del gx, gy, sx_, sy_, nx_, ny_
    # Feinrelief: nur der Hochpass der swisstopo-Schattierung (deren feste NW-Sonne soll nicht gegen unsere arbeiten)
    r = rel[..., 0]
    det = blur(r, 4 / cell) - blur(r, 48 / cell)
    det = np.clip(det / (det.std() + 1e-6), -3, 3)
    lum = ortho[..., 0] * 0.3 + ortho[..., 1] * 0.59 + ortho[..., 2] * 0.11
    green = ortho[..., 1] - np.maximum(ortho[..., 0], ortho[..., 2])

    snow = np.array([0.985, 0.99, 1.0], np.float32)
    rock = np.array([0.80, 0.82, 0.86], np.float32)
    dark_rock = np.array([0.58, 0.61, 0.67], np.float32)
    tree = np.array([0.55, 0.63, 0.62], np.float32)
    ice = np.array([0.92, 0.955, 1.0], np.float32)
    water = np.array([0.72, 0.80, 0.88], np.float32)

    alb = np.broadcast_to(snow, h.shape + (3,)).copy()
    # Fels: steile Hänge (auf Fels-Flächen schon ab geringerer Neigung); Farbe aus dem Orthofoto = echte Schichtung
    bare = lc == 60
    thr = np.where(bare, 35, 43)
    rk = np.clip((slope - thr) / 8, 0, 1)
    shade = np.clip((blur(lum, 15 / cell) - 0.18) / 0.45, 0, 1)  # geglättet: ruhige Felsflächen statt Fotorauschen
    rcol = dark_rock + (rock - dark_rock) * shade[..., None]
    alb += (rcol - alb) * rk[..., None]
    gl = (lc == 70) & (slope < 36)
    alb[gl] = ice
    # Wald: Bestand aus WorldCover, Dichte (Baumgruppen, Schneisen) aus dem Orthofoto
    fd = np.clip(blur((lc == 10).astype(np.float32), 8 / cell) * 1.3, 0, 1)
    dens = np.clip((0.36 - lum) / 0.22, 0, 1) * np.clip(green * 12 + 0.6, 0, 1)
    alb += (tree - alb) * (fd * (0.15 + 0.45 * blur(dens, 6 / cell)))[..., None]
    alb[lc == 80] = water

    amb = np.array([0.72, 0.78, 0.89], np.float32)  # helle, kühle Schatten
    sunc = np.array([0.40, 0.38, 0.33], np.float32)
    sky = (0.82 + 0.18 * nz_)[..., None]
    light = amb * sky + sunc * lam[..., None]
    light *= (1 + 0.045 * det)[..., None]
    return np.clip(alb * light, 0, 1.15).astype(np.float32)


# ---------------- Karte ----------------
# Pro Gebiet: Blickrichtung oben (Grad, wie die offiziellen Pläne) und Überhöhung der Schattierung.
# Der Ausschnitt ergibt sich aus den Bahnen und Pisten des Gebiets.
VIEWS = {
    "gw": dict(up=141.0),  # Eiger, Mönch, Jungfrau oben
    "fi": dict(up=-10.0),  # Schwarzhorn oben
    "mu": dict(up=263.0),  # Schilthorn oben
    "ad": dict(up=203.0, ext=(7.28, 46.28, 7.80, 46.62)),  # Wildstrubel oben, Adelboden links, Lenk rechts
}
W, H = 2400, 1744
PAD = 0.07  # Rand um Bahnen und Pisten (Anteil der Breite)
SHADE_EXAG = 1.9  # nur für die Schattierung: mehr Plastik, Fels/Schnee bleiben nach echter Neigung
RELIEF, ORTHO = "ch.swisstopo.swissalti3d-reliefschattierung", "ch.swisstopo.swissimage"


def area_of(c):
    return min(CENTERS, key=lambda k: math.hypot((c[0] - CENTERS[k][0]) * 0.69, c[1] - CENTERS[k][1]))


def lift_points(geo, area):
    """Sichtbare Bahnpunkte (ohne Tunnel) eines Gebiets als lon/lat-Array."""
    return np.array([q[:2] for k, cs in geo["lifts"].items() if k.startswith(area + "|")
                     for part in cs[0]["p"] for q in part if not (len(q) > 2 and q[2])])


def area_pistes(geo, area, lp, near=1500):
    """Pisten des Gebiets, die höchstens `near` m an eine seiner Bahnen heranreichen
    (sonst landen Nachbargebiete wie Hohwald, Bussalp oder Elsigen im Ausschnitt)."""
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


class Frame:
    """Gedrehtes Kartenblatt: x nach rechts, y nach oben (= Richtung up), Pixel u/w."""

    def __init__(s, up, pts):
        b = math.radians(up)
        s.sb, s.cb = math.sin(b), math.cos(b)
        x, y = s.rot(*en(pts[:, 0], pts[:, 1]))
        x0, x1, y0, y1 = x.min(), x.max(), y.min(), y.max()
        pad = (x1 - x0) * PAD
        x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
        s.mpp = max((x1 - x0) / W, (y1 - y0) / H)  # Meter pro Pixel, Seitenverhältnis fix wie das Bild
        s.x0 = (x0 + x1) / 2 - W / 2 * s.mpp
        s.y1 = (y0 + y1) / 2 + H / 2 * s.mpp

    def rot(s, E, N):
        return E * s.cb - N * s.sb, E * s.sb + N * s.cb

    def px(s, lon, lat):
        x, y = s.rot(*en(lon, lat))
        return (x - s.x0) / s.mpp, (s.y1 - y) / s.mpp

    def lonlat(s):
        x = s.x0 + (np.arange(W, dtype=np.float64) + 0.5) * s.mpp
        y = s.y1 - (np.arange(H, dtype=np.float64) + 0.5) * s.mpp
        X, Y = np.meshgrid(x, y)
        E, N = X * s.cb + Y * s.sb, -X * s.sb + Y * s.cb
        return LON0 + E / MX, LAT0 + N / MY


def lines(fr, geo, area, pistes):
    def conv(pts):
        a = np.asarray(pts, dtype=np.float64)
        u, w = fr.px(a[:, 0], a[:, 1])
        tun = a[:, 2] if a.shape[1] > 2 else np.zeros(len(a))
        out = []
        for i in range(len(a)):
            p = [int(round(u[i])), int(round(w[i])), 0 if tun[i] else 1]
            if out and p == out[-1]:
                continue
            out.append(p)
        return out

    lifts = {}
    for key, cands in geo["lifts"].items():
        if key.startswith(area + "|"):
            lifts[key] = [{"k": c["k"], "p": [conv(part) for part in c["p"] if len(part) > 1]} for c in cands]
    out = []
    for p in pistes:
        item = {"d": p["d"], "p": conv(p["c"])}
        if p.get("r"):
            item["r"] = p["r"]
        out.append(item)
    return {"lifts": lifts, "pistes": out}


def main():
    only = sys.argv[1:] or list(VIEWS)
    geo = json.load(open(os.path.join(HERE, "..", "data", "geo.json"), encoding="utf-8"))
    for name in only:
        v = VIEWS[name]
        ext = v.get("ext", EXT)
        tag = "" if ext == EXT else "_" + name
        # Ausschnitt: sichtbare Bahnteile (ohne Tunnel) und alle Pisten des Gebiets
        lp = lift_points(geo, name)
        pistes = area_pistes(geo, name, lp)
        fr = Frame(v["up"], np.vstack([lp] + [np.asarray(p["c"])[:, :2] for p in pistes]))
        lon, lat = fr.lonlat()
        print(name, "Massstab %.1f m/px" % fr.mpp, file=sys.stderr)
        h = blur(heights(lon, lat, ext, tag), 10.0 / fr.mpp)
        # Licht von links oben (in Bildkoordinaten: x rechts, y oben), 40° hoch
        el, az = math.radians(40), math.radians(-45)
        sun = (math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el))
        tex = texture(h * SHADE_EXAG, worldcover(lon, lat, ext, tag), wmts(RELIEF, "png", 15, lon, lat),
                      wmts(ORTHO, "jpeg", 15, lon, lat), sun, SHADE_EXAG, fr.mpp)
        # Tiefe: Täler leicht kühler und dunkler, Gipfel hell (wirkt räumlich, bleibt eine flache Karte)
        t = np.clip((h - np.percentile(h, 2)) / (np.percentile(h, 98) - np.percentile(h, 2) + 1), 0, 1)[..., None]
        tex = tex * (0.9 + 0.1 * t) + np.array([-0.02, -0.01, 0.015], np.float32) * (1 - t)
        im = Image.fromarray((np.clip(tex, 0, 1) * 255).astype(np.uint8))
        f = os.path.join(ASSETS, f"pano-{name}.webp")
        im.save(f, "WEBP", quality=68, method=6)
        ov = lines(fr, geo, name, pistes)
        pf = os.path.join(ASSETS, f"pano-{name}.json")
        with open(pf, "w", encoding="utf-8") as fp:
            json.dump({"img": f"assets/pano-{name}.webp", "w": W, "h": H, **ov}, fp, ensure_ascii=False, separators=(",", ":"))
        print(name, os.path.getsize(f), os.path.getsize(pf), "lifts", len(ov["lifts"]), "pistes", len(ov["pistes"]), file=sys.stderr)


if __name__ == "__main__":
    main()
