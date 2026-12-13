#!/usr/bin/env python3
"""Baut data/geo.json: echte Linien aller Bahnen, Zahnradbahnen und Pisten im Jungfraugebiet.

Quelle: Overture Maps (Daten aus OpenStreetMap, ODbL), gelesen per HTTP-Range direkt aus dem
öffentlichen S3-Bucket, nur die Zeilengruppen in der Bounding Box. Einmalig lokal ausführen:
  pip install pyarrow shapely networkx requests && python scripts/geo.py
"""
import io, json, math, os, re, sys
import requests, pyarrow as pa, pyarrow.parquet as pq, networkx as nx
from shapely import wkb
from shapely.geometry import LineString

OV = "https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com"
REL = os.environ.get("OVERTURE_RELEASE", "release/2026-11-18.0")
BBOXES = [(7.75, 46.48, 8.16, 46.72), (7.44, 46.42, 7.62, 46.52)]
CACHE = os.path.join(os.environ.get("TMPDIR", "/tmp"), "overture")
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "geo.json")
CENTERS = {"gw": (7.955, 46.595), "fi": (8.055, 46.650), "mu": (7.870, 46.560), "ad": (7.510, 46.463)}
S = requests.Session()


class RangeFile(io.RawIOBase):
    def __init__(s, url, size): s.url, s.size, s.pos = url, size, 0
    def readable(s): return True
    def seekable(s): return True
    def tell(s): return s.pos
    def seek(s, o, w=0):
        s.pos = o if w == 0 else s.pos + o if w == 1 else s.size + o
        return s.pos
    def readinto(s, b):
        n = min(len(b), s.size - s.pos)
        if n <= 0:
            return 0
        r = S.get(s.url, headers={"Range": f"bytes={s.pos}-{s.pos + n - 1}"}, timeout=120)
        r.raise_for_status()
        b[:n] = r.content
        s.pos += n
        return n


def in_any_bbox(xmin, xmax, ymin, ymax):
    return any(xmin <= b[2] and xmax >= b[0] and ymin <= b[3] and ymax >= b[1] for b in BBOXES)


def overture(theme, cols):
    os.makedirs(CACHE, exist_ok=True)
    f = os.path.join(CACHE, theme.replace("/", "_") + "_v2.parquet")
    if os.path.exists(f):
        return pq.read_table(f).to_pylist()
    x = S.get(f"{OV}/?list-type=2&prefix={REL}/theme={theme}/").text
    parts = []
    for key, size in re.findall(r"<Key>([^<]+)</Key>.*?<Size>(\d+)", x):
        pf = pq.ParquetFile(io.BufferedReader(RangeFile(f"{OV}/{key}", int(size)), buffer_size=1 << 20))
        md, names, rgs = pf.metadata, pf.schema_arrow.names, []
        for i in range(md.num_row_groups):
            st = {}
            for j in range(md.row_group(i).num_columns):
                c = md.row_group(i).column(j)
                if c.path_in_schema.startswith("bbox.") and c.statistics:
                    st[c.path_in_schema] = (c.statistics.min, c.statistics.max)
            if len(st) == 4 and not in_any_bbox(st["bbox.xmin"][0], st["bbox.xmax"][1],
                                                st["bbox.ymin"][0], st["bbox.ymax"][1]):
                continue
            rgs.append(i)
        print(theme, key[-40:], len(rgs), "row groups", file=sys.stderr)
        if rgs:
            tb = pf.read_row_groups(rgs, columns=[c for c in cols if c in names])
            bb = tb.column("bbox").to_pylist()
            idx = [i for i, b in enumerate(bb) if in_any_bbox(b["xmin"], b["xmax"], b["ymin"], b["ymax"])]
            if idx:
                parts.append(tb.take(idx))
    tb = pa.concat_tables(parts)
    pq.write_table(tb, f)
    return tb.to_pylist()


def norm(s):  # identisch mit norm() in index.html
    s = re.sub(r"\(.*?\)", "", str(s).lower())
    s = re.sub(r"[–—-]", "-", s)
    return re.sub(r"[^a-zäöü\-]", "", s)


def area_of(lon, lat):
    return min(CENTERS, key=lambda k: math.hypot((lon - CENTERS[k][0]) * 0.69, lat - CENTERS[k][1]))


def coords(g, nd=5):
    return [[round(x, nd), round(y, nd)] for x, y in g.coords]


KIND = {"chair_lift": "chair", "gondola": "gondola", "cable_car": "cable", "mixed_lift": "gondola",
        "t-bar": "drag", "j-bar": "drag", "platter": "drag", "drag_lift": "drag", "rope_tow": "drag", "magic_carpet": "drag"}


def main():
    infra = overture("base/type=infrastructure", ["geometry", "names", "subtype", "class", "source_tags", "bbox"])
    landuse = overture("base/type=land_use", ["geometry", "names", "subtype", "class", "source_tags", "bbox"])
    seg = overture("transportation/type=segment", ["geometry", "names", "subtype", "class", "bbox", "rail_flags"])

    # --- Seilbahnen und Lifte
    lifts = []
    for r in infra:
        if r["subtype"] != "aerialway" or r["class"] not in KIND:
            continue
        g = wkb.loads(r["geometry"])
        if g.geom_type != "LineString":
            continue
        c = g.centroid
        lifts.append({"name": (r["names"] or {}).get("primary") or "", "kind": KIND[r["class"]], "g": g,
                      "area": area_of(c.x, c.y), "c": (c.x, c.y)})

    def find(name=None, near=None, kind=None, maxd=0.01):
        cand = [l for l in lifts if (name is None or l["name"] == name) and (kind is None or l["kind"] == kind)]
        if near:
            cand = [l for l in cand if math.hypot((l["c"][0] - near[0]) * 0.69, l["c"][1] - near[1]) < maxd]
            cand.sort(key=lambda l: math.hypot((l["c"][0] - near[0]) * 0.69, l["c"][1] - near[1]))
        if not cand:
            raise SystemExit(f"nicht gefunden: {name} {near} {kind}")
        return cand

    # --- Bahnnetz (Schmalspur, Zahnrad, Standseilbahn) als Graph
    G = nx.Graph()
    for r in seg:
        if r["subtype"] != "rail" or r["class"] not in ("narrow_gauge", "funicular", "unknown", "standard_gauge"):
            continue
        g = wkb.loads(r["geometry"])
        pts = [(round(x, 5), round(y, 5)) for x, y in g.coords]
        tun = [(f["between"] or [0, 1]) for f in (r["rail_flags"] or []) if "is_tunnel" in f["values"]]
        L = [0.0]
        for a, b in zip(pts, pts[1:]):
            L.append(L[-1] + math.hypot((a[0] - b[0]) * 0.69, a[1] - b[1]))
        for i, (a, b) in enumerate(zip(pts, pts[1:])):
            m = (L[i] + L[i + 1]) / 2 / (L[-1] or 1)
            G.add_edge(a, b, w=L[i + 1] - L[i], cls=r["class"], t=any(t0 <= m <= t1 for t0, t1 in tun))
    # Lücken zwischen Teilstücken (unterschiedliche Endpunkte) bis 40 m überbrücken
    comp = {n: i for i, c in enumerate(nx.connected_components(G)) for n in c}
    ends = [n for n in G.nodes if G.degree(n) == 1]
    for e in ends:
        near = [n for n in G.nodes if comp[n] != comp[e] and math.hypot((n[0] - e[0]) * 0.69, n[1] - e[1]) < 0.00036]
        if near:
            n = min(near, key=lambda n: math.hypot((n[0] - e[0]) * 0.69, n[1] - e[1]))
            G.add_edge(e, n, w=math.hypot((n[0] - e[0]) * 0.69, n[1] - e[1]), cls=G.edges[next(iter(G.edges(e)))]["cls"], t=False)
    nodes = list(G.nodes)

    def snap(p):
        return min(nodes, key=lambda n: math.hypot((n[0] - p[0]) * 0.69, n[1] - p[1]))

    def rail(*stops):
        path = []
        for a, b in zip(stops, stops[1:]):
            p = nx.shortest_path(G, snap(a), snap(b), weight="w")
            path += p if not path else p[1:]
        # dritter Wert 1 = Punkt liegt im Tunnel
        return [[round(a[0], 5), round(a[1], 5), int(G.edges[a, b]["t"])] for a, b in zip(path, path[1:])] + [list(path[-1]) + [0]]

    ST = {"LB": (7.9080, 46.5984), "WE": (7.9209, 46.6050), "KS": (7.9609, 46.5851), "GW": (8.0325, 46.6245),
          "GG": (8.0236, 46.6225), "EG": (7.9749, 46.5748), "JJ": (7.9827, 46.5475), "GA": (7.8907, 46.5966),
          "MU": (7.8971, 46.5637)}

    out = {}

    def put(key, kind, *geoms):
        c = {"k": kind, "p": [g if isinstance(g, list) else coords(g) for g in geoms]}
        if c not in out.setdefault(key, []):
            out[key].append(c)

    # automatisch über den Namen (Seilbahnen/Lifte mit OSM-Namen)
    for l in lifts:
        ctr = CENTERS[l["area"]]
        rad = 0.06 if l["area"] == "ad" else 0.04
        if l["name"] and math.hypot((l["c"][0] - ctr[0]) * 0.69, l["c"][1] - ctr[1]) < rad:
            put(l["area"] + "|" + norm(re.sub(r"^(Sesselbahn|Skilift|Luftseilbahn)\s+", "", l["name"])), l["kind"], l["g"])

    # Bahnen, deren Namen im PDF anders heissen oder die aus Teilstücken bestehen
    mb = sorted(find("Männlichenbahn"), key=lambda l: -l["c"][0])  # Grund -> Holenstein -> Männlichen
    put("gw|grindelwaldgrund-männlichen", "gondola", *[l["g"] for l in mb])
    put("gw|grindelwaldgrund-holenstein", "gondola", *[l["g"] for l in mb if l["c"][0] > 7.97])
    put("gw|holenstein-männlichen", "gondola", *[l["g"] for l in mb if l["c"][0] <= 7.97])
    put("gw|wengen-männlichen", "cable", find("Wengen LWM")[0]["g"])
    put("gw|männlichen", "drag", find(None, (7.943, 46.609), "drag", 0.003)[0]["g"])
    put("gw|figeler", "drag", find("Figeller")[0]["g"])
    put("gw|lauterbrunnen-kleinescheidegg", "rail", rail(ST["LB"], ST["WE"], ST["KS"]))
    put("gw|grindelwald-kleinescheidegg", "rail", rail(ST["GW"], ST["GG"], ST["KS"]))
    put("gw|kleinescheidegg-jungfraujoch", "rail", rail(ST["KS"], ST["EG"], ST["JJ"]))
    fb = sorted(find("Firstbahn"), key=lambda l: l["c"][1])  # Grindelwald -> Bort -> Schreckfeld -> First
    for k, l in zip(("grindelwald-bort", "bort-schreckfeld", "schreckfeld-first"), fb):
        put("fi|" + k, "gondola", l["g"])
    put("fi|bodmilift", "drag", find("Bodmi 1")[0]["g"])
    put("fi|bodmiarena", "drag", find("Bodmi 2")[0]["g"])
    put("mu|lauterbrunnen-mürren", "rail", rail(ST["GA"], ST["MU"]))
    put("mu|lauterbrunnen-grütschalp", "cable", find("Mürrenbahn")[0]["g"])
    comp = [e for e in G.edges(data=True) if e[2]["cls"] == "funicular" and abs(e[0][0] - 7.893) < 0.012 and abs(e[0][1] - 46.564) < 0.008]
    if comp:
        sub = nx.Graph([(a, b) for a, b, _ in comp])
        ends = [n for n in sub.nodes if sub.degree(n) == 1]
        a, b = max(((x, y) for x in ends for y in ends), key=lambda p: math.dist(*p))
        put("mu|mürren-allmendhubel", "rail", LineString(nx.shortest_path(sub, a, b)).simplify(0.00002))
    put("mu|mürren-birg", "cable", find("Mürren - Birg")[0]["g"])
    put("mu|gimmelwald-mürren", "cable", find("Gimmelwald – Mürren")[0]["g"])
    put("mu|stechelberg-gimmelwald", "cable", find("Stechelberg – Gimmelwald")[0]["g"])
    put("mu|stechelberg-mürren", "cable", find("Stechelberg - Mürren")[0]["g"])
    put("mu|birg-schilthorn", "cable", find("Birg - Schilthorn")[0]["g"])
    put("mu|allmiboden", "drag", find("Allmendhubel", kind="drag")[0]["g"])
    put("mu|allmendhubel", "drag", find("Allmendhubel", kind="drag")[0]["g"])
    # Adelboden-Lenk Hauptgebiet: Namen in OSM vs. adelboden-lenk.ch
    put("ad|höchsthorn", "chair", find("Bergläger - Höchsthorn")[0]["g"])
    put("ad|metschstand", "chair", find("Metschmaad - Metschstand")[0]["g"])
    put("ad|kleinskiliftlurnigegge", "drag", find("Lurnigegge")[0]["g"])
    put("ad|förderbandbühlberg", "drag", find("", (7.4712, 46.4531), "drag", 0.005)[0]["g"])
    put("ad|förderbandgeils", "drag", find("", (7.5091, 46.4580), "drag", 0.005)[0]["g"])

    # --- Pisten (nur Linien, Abfahrt)
    pistes = []
    for r in landuse:
        if r["class"] != "downhill":
            continue
        g = wkb.loads(r["geometry"])
        if g.geom_type != "LineString":
            continue
        tags = dict(r["source_tags"] or [])
        d = tags.get("piste:difficulty") or "intermediate"
        d = {"novice": "easy", "expert": "advanced"}.get(d, d)
        ref = (tags.get("piste:ref") or tags.get("ref") or "").strip()
        nm = (r["names"] or {}).get("primary") or ""
        if not ref and nm:
            m = re.match(r"^(\d{1,3}[a-z]?)\b", nm)
            if m:
                ref = m.group(1)
        p = {"d": d, "n": nm, "c": coords(g.simplify(0.00003))}
        if ref:
            p["r"] = ref
        pistes.append(p)

    # --- Stationen: Endpunkte der Linien mit Namen
    def end(g, f):  # Endpunkt der Linie, der f (min/max nach Länge) erfüllt
        return f((g.coords[0], g.coords[-1]), key=lambda c: c[0])
    stations = [
        ["Grindelwald", 8.0325, 46.6245], ["Terminal", 8.0186, 46.6247], ["Brandegg", 8.0112, 46.6089],
        ["Alpiglen", 8.0020, 46.6001], ["Kl. Scheidegg", 7.9609, 46.5851], ["Eigergletscher", 7.9749, 46.5748],
        ["Jungfraujoch", 7.9827, 46.5475], ["Wengernalp", 7.9390, 46.5757], ["Wengen", 7.9209, 46.6050],
        ["Lauterbrunnen", 7.9080, 46.5984], ["Männlichen", 7.9409, 46.6132], ["Holenstein", *end(mb[0]["g"], min)],
        ["Bort", 8.0518, 46.6468], ["Schreckfeld", 8.0653, 46.6585], ["First", 8.0538, 46.6599],
        ["Grütschalp", 7.8907, 46.5966], ["Winteregg", 7.8960, 46.5818], ["Mürren", 7.8971, 46.5637],
        ["Allmendhubel", *min(out["mu|mürren-allmendhubel"][0]["p"][0][::len(out["mu|mürren-allmendhubel"][0]["p"][0]) - 1], key=lambda c: c[0])] if "mu|mürren-allmendhubel" in out else None,
        ["Birg", *end(find("Birg - Schilthorn")[0]["g"], max)], ["Schilthorn", 7.8350, 46.5573],
        ["Gimmelwald", *end(find("Stechelberg – Gimmelwald")[0]["g"], min)],
        ["Stechelberg", *end(find("Stechelberg – Gimmelwald")[0]["g"], max)],
    ]
    stations = [[s[0], round(s[1], 5), round(s[2], 5)] for s in stations if s]
    json.dump({"src": "Overture Maps / OpenStreetMap (ODbL)", "lifts": out, "pistes": pistes, "stations": stations},
              open(OUT, "w"), ensure_ascii=False, separators=(",", ":"))
    print("lifts", len(out), "pistes", len(pistes), "->", OUT, os.path.getsize(OUT), file=sys.stderr)
    for k in sorted(out):
        print(" ", k, [(c["k"], len(c["p"])) for c in out[k]], file=sys.stderr)


if __name__ == "__main__":
    main()
