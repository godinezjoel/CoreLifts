#!/usr/bin/env python3
"""Rendert 3D-Panoramen des Jungfraugebiets aus echten Höhen- und Landbedeckungsdaten
und projiziert die echten Bahn-/Pistenlinien aus assets/geo.json in dieselbe Kamera.

Ausgabe: assets/pano-<ansicht>.webp und assets/pano.json (Bildkoordinaten aller Linien,
mit Sichtbarkeit pro Punkt, damit Tunnel und verdeckte Stücke gestrichelt gezeichnet werden).

Einmalig lokal ausführen:  pip install numpy pillow requests rasterio && python scripts/panorama.py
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
EARTH = 6371000 / 0.87  # mit Refraktion
EXAG = 1.3  # Überhöhung wie bei Panoramakarten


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


def grid():
    E0, N0 = en(EXT[0], EXT[1])
    E1, N1 = en(EXT[2], EXT[3])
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


def worldcover(lon, lat):
    f = os.path.join(TMP, "worldcover.npz")
    if not os.path.exists(f):
        import rasterio
        from rasterio.windows import from_bounds
        os.environ.setdefault("GDAL_HTTP_PROXY", os.environ.get("HTTPS_PROXY", ""))
        u = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N45E006_Map.tif"
        with rasterio.open(u) as r:
            w = from_bounds(EXT[0], EXT[1], EXT[2], EXT[3], r.transform)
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
def texture(h, lc, sun):
    gy, gx = np.gradient(h, CELL)
    gy = -gy  # Zeile 0 = Norden
    nx_, ny_, nz_ = -gx, -gy, np.ones_like(h)
    nl = np.sqrt(nx_ ** 2 + ny_ ** 2 + 1)
    nx_, ny_, nz_ = nx_ / nl, ny_ / nl, nz_ / nl
    lam = np.clip(nx_ * sun[0] + ny_ * sun[1] + nz_ * sun[2], 0, 1)
    slope = np.degrees(np.arccos(nz_))
    rng = np.random.default_rng(7)
    noise = rng.random(h.shape, dtype=np.float32)
    fine = blur(rng.random(h.shape, dtype=np.float32), 2)
    fine = (fine - fine.mean()) / (fine.std() + 1e-6)

    snow = np.array([0.95, 0.965, 0.985], np.float32)
    rock = np.array([0.40, 0.40, 0.43], np.float32)
    dark_rock = np.array([0.27, 0.27, 0.30], np.float32)
    tree = np.array([0.13, 0.20, 0.17], np.float32)
    ice = np.array([0.86, 0.92, 0.98], np.float32)
    town = np.array([0.55, 0.47, 0.42], np.float32)
    water = np.array([0.30, 0.40, 0.50], np.float32)

    alb = np.broadcast_to(snow, h.shape + (3,)).copy()
    # Fels: steile Hänge, auf Fels-Flächen schon ab geringerer Neigung
    bare = (lc == 60)
    thr = np.where(bare, 33, 41) + fine * 4
    rk = np.clip((slope - thr) / 10, 0, 1)
    rcol = rock + (dark_rock - rock) * np.clip(fine * 0.5 + 0.5, 0, 1)[..., None]
    alb = alb + (rcol - alb) * rk[..., None]
    gl = (lc == 70) & (slope < 38)
    alb[gl] = ice
    # Wald als dunkle Punkte, Siedlungen als Punkte
    fd = blur((lc == 10).astype(np.float32), 1.5)  # Walddichte, weich
    speck = np.clip(0.55 + 0.35 * blur(noise, 0.7) * 2 - 0.35, 0, 1)
    alb = alb + (tree - alb) * (np.clip(fd * 1.25, 0, 1) * (0.55 + 0.4 * speck))[..., None]
    bd = blur((lc == 50).astype(np.float32), 1.5)
    alb = alb + (town - alb) * (bd * 0.45)[..., None]
    alb[lc == 80] = water

    amb = np.array([0.50, 0.58, 0.72], np.float32)
    sunc = np.array([1.0, 0.96, 0.88], np.float32)
    sky = (0.55 + 0.45 * nz_)[..., None]
    col = alb * (amb * sky + sunc * lam[..., None] * 0.78)
    return np.clip(col, 0, 1.2).astype(np.float32)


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

    def project(s, E, N, h):
        dx, dy = E - s.E, N - s.N
        z = dx * s.sb + dy * s.cb
        x = dx * s.cb - dy * s.sb
        d2 = dx * dx + dy * dy
        hh = h - s.Hc - d2 / (2 * EARTH)
        zs = np.maximum(z, 1)
        return s.W / 2 + s.F * x / zs, s.V0 - s.F * hh / zs, z


def render(v, hgrid, tex, g0):
    E0, N1 = g0
    ss = 2
    vv = dict(v, w=v["w"] * ss, h=v["h"] * ss)
    c = Cam(vv)
    W, H = c.W, c.H
    S = 2600
    zs = np.geomspace(v.get("near", 300), 65000, S).astype(np.float32)
    s = ((np.arange(W) + 0.5 - W / 2) / c.F).astype(np.float32)
    vbuf = np.empty((S, W), np.float32)
    cbuf = np.empty((S, W, 3), np.float16)
    haze = np.array([0.80, 0.86, 0.93], np.float32)
    for k, z in enumerate(zs):
        x = s * z
        E = c.E + z * c.sb + x * c.cb
        N = c.N + z * c.cb - x * c.sb
        gx = (E - E0) / CELL
        gy = (N1 - N) / CELL
        h = bilinear(hgrid, gy, gx)
        h[(gx < 0) | (gy < 0) | (gx > hgrid.shape[1] - 2) | (gy > hgrid.shape[0] - 2)] = -20000  # ausserhalb: nichts
        d2 = z * z + x * x
        vbuf[k] = c.V0 - c.F * (h - c.Hc - d2 / (2 * EARTH)) / z
        col = bilinear(tex, gy, gx)
        t = 1 - math.exp(-z / 38000)
        cbuf[k] = col + (haze - col) * (t * 0.85)
    ymin = np.minimum.accumulate(vbuf, axis=0)
    rows = np.arange(H, dtype=np.float32) + 0.5
    img = np.empty((H, W, 3), np.float32)
    depth = np.full((H, W), np.inf, np.float32)
    top = np.array([0.36, 0.55, 0.82], np.float32)
    hor = np.array([0.82, 0.88, 0.95], np.float32)
    tt = np.clip(rows / max(c.V0, 1), 0, 1)[:, None] ** 1.6
    skycol = top + (hor - top) * tt
    for j in range(W):
        k = np.searchsorted(-ymin[:, j], -rows, side="left")
        hit = k < S
        img[:, j] = skycol
        img[hit, j] = cbuf[k[hit], j]
        depth[hit, j] = zs[k[hit]]
    im = Image.fromarray((np.clip(img, 0, 1) ** (1 / 1.1) * 255).astype(np.uint8))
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
        inside = (u >= -50) & (u <= v["w"] + 50) & (w >= -50) & (w <= v["h"] + 50) & (z > 50)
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
                pistes.append({"d": p["d"], "p": [x for x in q]})

    def label(name, lon, lat, dh=0):
        E, N = en(lon, lat)
        h = float(ground(np.array([E]), np.array([N]))[0]) + dh
        u, w, z = c.project(np.array([E]), np.array([N]), np.array([h + 5]))
        u, w, z = float(u[0]), float(w[0]), float(z[0])
        if not (0 <= u < v["w"] and 0 <= w < v["h"] and z > 50):
            return None
        if z > dep[int(w), int(u)] * 1.02 + 80:
            return None
        return [name, round(u, 1), round(w, 1)]

    stations = [l for l in (label(n, x, y) for n, x, y in geo["stations"] if n != "Schilthorn") if l]
    peaks = []
    for n, lon, lat, alt in PEAKS:
        E, N = en(lon, lat)
        # auf das lokale Maximum im Umkreis von 400 m einrasten
        gx, gy = int((E - E0) / CELL), int((N1 - N) / CELL)
        r = int(400 / CELL)
        win = hgrid[gy - r:gy + r + 1, gx - r:gx + r + 1]
        iy, ix = np.unravel_index(np.argmax(win), win.shape)
        lon2 = LON0 + (E0 + (gx - r + ix) * CELL) / MX
        lat2 = LAT0 + (N1 - (gy - r + iy) * CELL) / MY
        l = label(f"{n}", lon2, lat2)
        if l:
            peaks.append(l + [alt])
    return {"lifts": lifts, "pistes": pistes, "stations": stations, "peaks": peaks}


PEAKS = [("Eiger", 8.0053, 46.5776, 3967), ("Mönch", 7.9973, 46.5586, 4107), ("Jungfrau", 7.9625, 46.5368, 4158),
         ("Schreckhorn", 8.1181, 46.5900, 4078), ("Wetterhorn", 8.1153, 46.6383, 3692),
         ("Gr. Fiescherhorn", 8.0661, 46.5513, 4049), ("Schilthorn", 7.8350, 46.5573, 2970),
         ("Faulhorn", 8.0174, 46.6764, 2681), ("Schwarzhorn", 8.0853, 46.6585, 2928),
         ("Lauberhorn", 7.9560, 46.5905, 2472),
         ("Tschuggen", 7.9706, 46.5958, 2521), ("Breithorn", 7.8730, 46.4997, 3780),
         ("Gspaltenhorn", 7.8170, 46.5197, 3436), ("Schynige Platte", 7.9112, 46.6523, 1967)]

# Kameras: Position (lon/lat/Höhe), Blickrichtung, Öffnungswinkel, Horizontlage
VIEWS = {
    "all": dict(lon=7.965, lat=46.735, alt=7500, bearing=184, fov=72, w=2400, h=1300, horizon=0.10),
    "gw": dict(lon=8.020, lat=46.682, alt=6400, bearing=199, fov=74, w=2200, h=1300, horizon=0.06),
    "fi": dict(lon=8.047, lat=46.603, alt=5000, bearing=5, fov=66, w=2000, h=1250, horizon=0.0),
    "mu": dict(lon=7.975, lat=46.586, alt=6300, bearing=258, fov=68, w=2000, h=1250, horizon=0.04),
}


def main():
    only = [a for a in sys.argv[1:] if not a.startswith("{")] or list(VIEWS)
    for a in sys.argv[1:]:
        if a.startswith("{"):
            for k, o in json.loads(a).items():
                VIEWS[k].update(o)
    E0, N1, W, H, lon, lat = grid()
    print("grid", W, H, file=sys.stderr)
    h = dem(lon, lat).astype(np.float32)
    h = blur(h, 1) * EXAG
    lc = worldcover(lon, lat)
    geo = json.load(open(os.path.join(ASSETS, "geo.json")))
    pf = os.path.join(ASSETS, "pano.json")
    out = json.load(open(pf)) if os.path.exists(pf) else {}
    for name in only:
        v = VIEWS[name]
        b = math.radians(v["bearing"])
        # Sonne von hinten links der Kamera, 38° hoch
        az = b + math.pi + math.radians(55)
        el = math.radians(38)
        sun = (math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el))
        tex = texture(h, lc, sun)
        im, dep = render(v, h, tex, (E0, N1))
        f = os.path.join(ASSETS, f"pano-{name}.webp")
        im.save(f, "WEBP", quality=74, method=6)
        ov = overlay(v, h, dep, (E0, N1), geo)
        cam = {k: v[k] for k in ("lon", "lat", "alt", "bearing", "fov", "horizon")}
        cam.update(exag=EXAG, lon0=LON0, lat0=LAT0, mx=round(MX, 2), my=MY, earth=round(EARTH))
        out[name] = {"img": f"assets/pano-{name}.webp", "w": v["w"], "h": v["h"], "cam": cam, **ov}
        print(name, os.path.getsize(f), "lifts", len(ov["lifts"]), "pistes", len(ov["pistes"]),
              "labels", len(ov["stations"]), len(ov["peaks"]), file=sys.stderr)
        json.dump(out, open(pf, "w"), ensure_ascii=False, separators=(",", ":"))
    print(pf, os.path.getsize(pf), file=sys.stderr)


if __name__ == "__main__":
    main()
