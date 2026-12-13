#!/usr/bin/env python3
"""Rendert pro Skigebiet eine Panoramaansicht aus echten Höhen- und Landbedeckungsdaten
und projiziert die echten Lift- und Pistenlinien aus data/geo.json in dieselbe Kamera.

Blickwinkel: wie die offiziellen Pistenpläne (GW von Nordwesten auf die Eiger-Nordwand,
First von Süden, Mürren von Osten). Die Kameras wurden einmalig an bekannte Punkte in diesen
Plänen angepasst. Übernommen wird nur der Blickwinkel, das Bild selbst entsteht hier aus Messdaten.

Ausgabe: assets/pano-<gebiet>.webp und assets/pano.json (Bildkoordinaten aller Linien,
mit Sichtbarkeit pro Punkt, damit Tunnel und verdeckte Stücke gestrichelt gezeichnet werden).

Einmalig lokal ausführen:  pip install numpy pillow requests rasterio && python scripts/panorama.py [gw fi mu]
Höhen: Terrain Tiles (AWS Open Data). Wald/Fels/Gletscher: ESA WorldCover 2021 (CC BY 4.0).
"""
import json, math, os, sys
import numpy as np, requests
from PIL import Image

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


def grid(ext=EXT):
    E0, N0 = en(ext[0], ext[1])
    E1, N1 = en(ext[2], ext[3])
    W, H = int((E1 - E0) / CELL), int((N1 - N0) / CELL)
    E = E0 + np.arange(W) * CELL
    N = N1 - np.arange(H) * CELL  # Zeile 0 = Norden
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
def texture(h, lc, sun, exag):
    # Schnee/Fels nach echter Neigung, Schattierung nach der überhöhten Form
    sy_, sx_ = np.gradient(h / exag, CELL)
    slope = np.degrees(np.arctan(np.hypot(sx_, sy_)))
    gy, gx = np.gradient(h, CELL)
    gy = -gy  # Zeile 0 = Norden
    nx_, ny_, nz_ = -gx, -gy, np.ones_like(h)
    nl = np.sqrt(nx_ ** 2 + ny_ ** 2 + 1)
    nx_, ny_, nz_ = nx_ / nl, ny_ / nl, nz_ / nl
    lam = np.clip(nx_ * sun[0] + ny_ * sun[1] + nz_ * sun[2], 0, 1)
    rng = np.random.default_rng(7)
    noise = rng.random(h.shape, dtype=np.float32)
    fine = blur(rng.random(h.shape, dtype=np.float32), 1.5)
    fine = (fine - fine.mean()) / (fine.std() + 1e-6)
    soft = blur(noise, 0.7)
    soft = np.clip((soft - soft.mean()) / (soft.std() + 1e-6) * 0.5 + 0.5, 0, 1)

    snow = np.array([0.985, 0.99, 1.0], np.float32)
    rock = np.array([0.66, 0.69, 0.75], np.float32)
    dark_rock = np.array([0.46, 0.50, 0.58], np.float32)
    tree = np.array([0.66, 0.69, 0.73], np.float32)
    ice = np.array([0.93, 0.96, 1.0], np.float32)
    water = np.array([0.74, 0.81, 0.88], np.float32)

    alb = np.broadcast_to(snow, h.shape + (3,)).copy()
    # Fels: steile Hänge, auf Fels-Flächen schon ab geringerer Neigung; Schneestreifen über Rauschen
    bare = (lc == 60)
    thr = np.where(bare, 32, 40) + fine * 3
    rk = np.clip((slope - thr) / 10, 0, 1)
    dk = np.clip((slope - 48) / 15 + fine * 0.15, 0, 1)  # Wände dunkler
    rcol = rock + (dark_rock - rock) * dk[..., None]
    alb = alb + (rcol - alb) * rk[..., None]
    gl = (lc == 70) & (slope < 36)
    alb[gl] = ice
    # Wald: helle, dezente Winterbaum-Struktur statt dunklem Grün (wie offizielle Panoramen)
    fd = np.clip(blur((lc == 10).astype(np.float32), 1.2) * 1.2, 0, 1)
    alb = alb + (tree - alb) * (fd * (0.28 + 0.34 * soft))[..., None]
    alb[lc == 80] = water

    amb = np.array([0.68, 0.74, 0.84], np.float32)  # helle, weiche Schatten
    sunc = np.array([0.40, 0.38, 0.34], np.float32)
    sky = (0.82 + 0.18 * nz_)[..., None]
    col = alb * (amb * sky + sunc * lam[..., None])
    return np.clip(col, 0, 1.15).astype(np.float32)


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


def render(v, hgrid, tex, g0):
    E0, N1 = g0
    ss = 2
    vv = dict(v, w=v["w"] * ss, h=v["h"] * ss)
    c = Cam(vv)
    W, H = c.W, c.H
    S = 2600
    zs = np.geomspace(500, 65000, S).astype(np.float32)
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
        img[hit, j] = cbuf[k[hit], j]
        depth[hit, j] = zs[k[hit]]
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


def overlay(v, hgrid, dep, g0, geo):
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
        lc = []
        for cnd in cands:
            ps = [q for part in cnd["p"] for q in line(part, cnd["k"])]
            lc.append({"k": cnd["k"], "p": ps})
        if any(x["p"] for x in lc):
            lifts[key] = lc
    pistes = []
    for p in geo["pistes"]:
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
               cut=[7.90, 46.6345, 8.04, 46.6265]),  # Lütschental: Nordhang weg
    "fi": dict(lon=8.0803, lat=46.5269, alt=5500, bearing=-10.2, fov=30.0, horizon=0.165, bend=4.46, exag=1.45,
               cut=[7.98, 46.6175, 8.12, 46.6315]),  # Grindelwald: alles südlich weg
    "mu": dict(lon=8.0162, lat=46.5842, alt=5500, bearing=263.0, fov=36.0, horizon=-0.06, bend=0.0, exag=1.45,
               cut=[7.922, 46.62, 7.912, 46.54]),  # Lauterbrunnental: Wengener Seite weg, inkl. Lauterbrunnen & Stechelberg
    "ad": dict(lon=7.5150, lat=46.5550, alt=7400, bearing=177.0, fov=60.0, horizon=0.04, bend=0.0, exag=1.45,
               cut=[7.35, 46.510, 7.70, 46.510], ext=(7.28, 46.28, 7.80, 46.62)),  # Adelboden-Lenk von N auf Wildstrubel
}
for _v in VIEWS.values():
    _v.update(w=2400, h=1744)


def main():
    only = [a for a in sys.argv[1:] if not a.startswith("{")] or list(VIEWS)
    for a in sys.argv[1:]:
        if a.startswith("{"):
            for k, o in json.loads(a).items():
                VIEWS[k].update(o)
    geo = json.load(open(os.path.join(HERE, "..", "data", "geo.json")))
    cache = {}
    for name in only:
        v = VIEWS[name]
        ext = v.get("ext", EXT)
        if ext not in cache:
            E0, N1, W, H, lon, lat = grid(ext)
            print("grid", name, W, H, file=sys.stderr)
            h = blur(dem(lon, lat).astype(np.float32), 1)
            tag = "" if ext == EXT else "_" + name
            lc = worldcover(lon, lat, ext, tag)
            cache[ext] = (E0, N1, h, lc)
        E0, N1, h, lc = cache[ext]
        b = math.radians(v["bearing"])
        # Sonne von links (leicht von hinten), 32° hoch: Grate und Mulden werden lesbar
        az = b + math.pi + math.radians(80)
        el = math.radians(32)
        sun = (math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el))
        hx = h * v["exag"]
        tex = texture(hx, lc, sun, v["exag"])
        im, dep = render(v, hx, tex, (E0, N1))
        f = os.path.join(ASSETS, f"pano-{name}.webp")
        im.save(f, "WEBP", quality=74, method=6)
        ov = overlay(v, hx, dep, (E0, N1), geo)
        pf = os.path.join(ASSETS, f"pano-{name}.json")
        with open(pf, "w") as fp:
            json.dump({"img": f"assets/pano-{name}.webp", "w": v["w"], "h": v["h"], **ov}, fp, ensure_ascii=False, separators=(",", ":"))
        print(name, os.path.getsize(f), pf, os.path.getsize(pf), "lifts", len(ov["lifts"]), "pistes", len(ov["pistes"]), file=sys.stderr)


if __name__ == "__main__":
    main()
