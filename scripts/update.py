#!/usr/bin/env python3
"""Baut site/data.json aus drei öffentlichen Quellen:
1. Pistendaten-PDF der Jungfraubahnen (Status jeder Anlage, Schnee, Lawinenstufe)
2. SLF Measurement API (IMIS-Stationen, dieselben Daten wie WhiteRisk)
3. MeteoSwiss Open Data, Lokalprognosen (dieselben Prognosen wie in der MeteoSwiss-App)
Fällt eine Quelle aus, bleibt der letzte gute Stand aus der bisherigen data.json erhalten.
"""
import io, json, math, os, re, sys, time, datetime as dt
import zoneinfo
import concurrent.futures as cf
import requests, pdfplumber

OUT = sys.argv[1] if len(sys.argv) > 1 else "site/data.json"
PREV = os.environ.get("PREV_JSON", "")
PDF_URL = "https://www.jungfrau.ch/api/live-data/pistendaten/pdf?locale=de"
SLF = "https://measurement-api.slf.ch/public/api"
MS = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-local-forecasting"
# Punkte aus ogd-local-forecasting_meta_point.csv, je Gebiet von oben am Berg bis unten im Tal.
# Für Männlichen und First gibt es keinen Punkt; Oberläger (BEGWA, 1980 m) liegt gut 2 km östlich von First.
MS_POINTS = {
    "eigergletscher": (382302, "Eigergletscher", 2311),
    "kleinescheidegg": (4270, "Kleine Scheidegg", 2060),
    "wengen": (382300, "Wengen", 1277),
    "grindelwald": (381800, "Grindelwald", 1038),
    "oberlaeger": (4271, "First (Oberläger)", 1980),
    "schilthorn": (1028, "Schilthorn", 2969),
    "muerren": (4824, "Mürren", 1660),
    "lauterbrunnen": (233, "Lauterbrunnen", 815),
}
# Stundenwerte, Zeitstempel = Ende des Intervalls (UTC). Symbol jww003i0 gilt für die 3 Stunden davor.
MS_HOURLY = {"t": "tre200h0", "c": "jww003i0", "w": "fu3010h0", "g": "fu3010h1", "r": "rre150h0"}
MS_HOURS = 48  # heute und morgen (Schweizer Zeit)
UA = {"User-Agent": "jungfrau-lifte (github.com/godinezjoel/jungfrau-lifte)"}
AREAS = [("gw", "GRINDELWALD-WENGEN"), ("fi", "GRINDELWALD-FIRST"), ("mu", "MÜRREN-SCHILTHORN")]
CENTERS = {"gw": (7.955, 46.595), "fi": (8.055, 46.650), "mu": (7.870, 46.560)}
BBOX = (7.80, 46.52, 8.12, 46.70)
HY = str.maketrans({"‑": "-", "‐": "-", "–": "–", " ": " "})


def log(*a):
    print(*a, flush=True)


def get(url, **kw):
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=30, **kw)
            r.raise_for_status()
            return r
        except Exception as e:
            log("retry", url, e)
            time.sleep(2 + i * 3)
    raise RuntimeError("failed " + url)


# ---------------- PDF ----------------
def to_rgb(c):
    if c is None:
        return None
    if isinstance(c, (int, float)):
        c = (c,)
    c = tuple(float(x) for x in c)
    if len(c) == 1:
        return (c[0],) * 3
    if len(c) == 3:
        return c
    if len(c) == 4:
        C, M, Y, K = c
        return ((1 - C) * (1 - K), (1 - M) * (1 - K), (1 - Y) * (1 - K))
    return None


def status_of(rgb):
    if not rgb:
        return None
    r, g, b = rgb
    if max(r, g, b) - min(r, g, b) < 0.15:
        return None  # grau/schwarz = kein Statuspunkt
    if g > r and g > b:
        return "o"
    if r > 0.6 and g < 0.35:
        return "c"
    if r > 0.6 and g >= 0.35:
        return "p"
    return None


def dots(page):
    out = []
    for o in list(page.curves) + list(page.rects):
        w, h = o["x1"] - o["x0"], o["bottom"] - o["top"]
        if 2 < w < 9 and 2 < h < 9:
            s = status_of(to_rgb(o.get("non_stroking_color")))
            if s:
                out.append(((o["x0"] + o["x1"]) / 2, (o["top"] + o["bottom"]) / 2, o["x1"], s))
    for ch in page.chars:
        if ch["text"] in "●•⬤":
            s = status_of(to_rgb(ch.get("non_stroking_color")))
            if s:
                out.append(((ch["x0"] + ch["x1"]) / 2, (ch["top"] + ch["bottom"]) / 2, ch["x1"], s))
    return out


def col_of(cols, x):
    return next((k for k, x0, x1 in cols if x0 <= x < x1), None)


def lines_of(page, cols):
    words = page.extract_words(extra_attrs=["fontname", "size"], keep_blank_chars=False, x_tolerance=1.5)
    words = [w for w in words if w["text"] not in "●•⬤"]
    rows = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        c = col_of(cols, w["x0"])
        for r in rows:
            if r["col"] == c and abs(r["top"] - w["top"]) < 2.5 and w["x0"] - r["x1"] < 12:
                r["words"].append(w); r["x1"] = w["x1"]; break
        else:
            rows.append({"col": c, "top": w["top"], "bottom": w["bottom"], "x0": w["x0"], "x1": w["x1"], "words": [w]})
    for r in rows:
        r["text"] = " ".join(w["text"] for w in r["words"]).translate(HY).strip()
        f = r["words"][0]["fontname"]
        r["bold"] = bool(re.search(r"Bold|Semi|Black|Heavy|Medium", f))
        r["size"] = r["words"][0]["size"]
    return rows


def col_bounds(page):
    xs = []
    for key, name in AREAS:
        for w in page.extract_words(x_tolerance=1.5):
            if w["text"].translate(HY).upper().startswith(name):
                xs.append((key, (w["x0"] + w["x1"]) / 2, w["top"]))
                break
    if len(xs) != 3:
        return None
    xs.sort(key=lambda t: t[1])
    mids = [(xs[0][1] + xs[1][1]) / 2, (xs[1][1] + xs[2][1]) / 2]
    return [(xs[0][0], 0, mids[0]), (xs[1][0], mids[0], mids[1]), (xs[2][0], mids[1], page.width)], min(t[2] for t in xs)


def num(rx, t, f=int):
    m = re.search(rx, t, re.S | re.I)
    return f(m.group(1)) if m else None


def parse_pdf(b):
    pdf = pdfplumber.open(io.BytesIO(b))
    log("PDF pages", len(pdf.pages))
    p0 = pdf.pages[0]
    t0 = p0.extract_text().translate(HY)
    m = re.search(r"Aktualisierung:\s*(\d{1,2}\.\d{1,2}\.\d{4}),?\s*(\d{1,2}:\d{2})?", t0)
    stamp = f"{m.group(1)} {m.group(2) or ''}".strip() if m else None
    log("stamp", stamp)

    # Temperaturen der Wetterboxen
    W = p0.extract_words(x_tolerance=1.5)
    temps = [w for w in W if re.fullmatch(r"-?\d{1,2}°", w["text"])]
    names = {"FIRST": "First", "KLEINE-": "Kl. Scheidegg", "MÄNNLICHEN": "Männlichen", "SCHILTHORN": "Schilthorn",
             "GRINDELWALD": "Grindelwald", "WENGEN": "Wengen", "MÜRREN": "Mürren"}
    weather = []
    if temps:
        ytop = min(t["top"] for t in temps)
        heads = [w for w in W if w["text"].translate(HY) in names and w["top"] < ytop]
        for t in sorted(temps, key=lambda t: t["x0"]):
            cx = (t["x0"] + t["x1"]) / 2
            h = min(heads, key=lambda h: abs((h["x0"] + h["x1"]) / 2 - cx), default=None)
            if h is not None:
                weather.append({"name": names[h["text"].translate(HY)], "t": int(t["text"][:-1])})
    log("weather", weather)

    areas = {k: {"groups": [], "sections": {}} for k, _ in AREAS}
    cb = col_bounds(p0)
    if cb:
        cols, ytop = cb
        for key, x0, x1 in cols:
            t = p0.crop((x0, ytop, x1, p0.height)).extract_text().translate(HY)
            a = areas[key]
            pairs = re.findall(r"(\d+)\s*/\s*(\d+)\s*(km)?", t)
            km = next((p for p in pairs if p[2]), None)
            rest = [p for p in pairs if not p[2]]
            a["km"] = [int(km[0]), int(km[1])] if km else None
            a["lifts"] = [int(rest[0][0]), int(rest[0][1])] if rest else None
            a["fun"] = [int(x) for x in re.findall(r"Fun\s+(\d+)\s*/\s*(\d+)", t)[0]] if re.search(r"Fun\s+\d", t) else None
            a["sled"] = [int(x) for x in re.findall(r"Schlittelwege\s+(\d+)\s*/\s*(\d+)", t)[0]] if re.search(r"Schlittelwege\s+\d", t) else None
            a["valley"] = [int(x) for x in re.findall(r"Talabfahrten\s+(\d+)\s*/\s*(\d+)", t)[0]] if re.search(r"Talabfahrten\s+\d", t) else None
            a["newsnow"] = num(r"Neuschnee\s+seit\s+24\s*h\D*?(\d+)\s*CM", t)
            if a["newsnow"] is None:
                a["newsnow"] = num(r"(?:Neuschnee|Fresh)[^\n]*?\b(\d+)\s*CM", t)
            a["snow"] = num(r"(?:Snow height|Schneeh\S*)[^\n\d]*?(\d+)\s*CM", t)
            q = re.search(r"(?:Snow quality|Schneequalit\S*)\s+([^\n]+)", t)
            a["quality"] = q.group(1).strip().title() if q else None
            av = re.search(r"Lawinenwarnstufe\s+(\d)(?:\s*\((\d)\))?", t)
            a["aval"] = int(av.group(1)) if av else None
            alt = re.search(r"(\d{3,4})\s*[-–]\s*(\d{3,4})\s*m", t)
            a["alt"] = f"{alt.group(1)}–{alt.group(2)} m" if alt else None
            info = re.search(r"m ü\. M\.\s*\n(.+?)\n\s*\d+\s*/", t, re.S)
            a["info"] = info.group(1).strip() if info and "www.jungfrau.ch" not in info.group(1) else None
            log(key, {k: v for k, v in a.items() if k not in ("groups", "sections")})
    else:
        log("WARN: keine Spaltenköpfe auf Seite 1")

    # Listen ab Seite 2
    cols = None
    current = {k: {"sec": None, "grp": None, "last": None} for k, _ in AREAS}
    for pi, page in enumerate(pdf.pages[1:], start=2):
        cb = col_bounds(page)
        if cb:
            cols = cb[0]
        if not cols:
            log("WARN: keine Spalten auf Seite", pi); continue
        D = dots(page)
        R = lines_of(page, cols)
        log(f"page {pi}: {len(R)} lines, {len(D)} dots, curves={len(page.curves)} rects={len(page.rects)}")
        for r in sorted(R, key=lambda r: r["top"]):
            key = r["col"]
            if not key:
                continue
            cur, a, txt = current[key], areas[key], r["text"]
            if txt.lower().startswith("jungfrau.ch") or re.search(r"m ü\. ?M\.?$", txt) or txt.upper().startswith(dict(AREAS)[key]):
                continue
            cy = (r["top"] + r["bottom"]) / 2
            d = [x for x in D if abs(x[1] - cy) < 4.5 and -2 < r["x0"] - x[2] < 14]
            if d:
                item = {"n": txt, "s": d[0][3]}
                sec = cur["sec"] or "ANLAGEN"
                if sec == "ANLAGEN":
                    if not a["groups"] or a["groups"][-1]["g"] != (cur["grp"] or "Anlagen"):
                        a["groups"].append({"g": cur["grp"] or "Anlagen", "items": []})
                    a["groups"][-1]["items"].append(item)
                else:
                    a["sections"].setdefault(sec.title(), []).append(item)
                cur["last"] = item
            elif re.sub(r"[^A-Za-zÄÖÜäöü]", "", txt).isupper() and len(txt) > 3:
                cur["sec"], cur["grp"], cur["last"] = txt.strip(), None, None
            elif r["bold"] or re.search(r"(bahnen?|lifte|Bus)$", txt):
                cur["grp"], cur["last"] = re.sub(r"^[^\wÄÖÜäöü]+", "", txt).strip(), None
            elif cur["last"] is not None:
                cur["last"]["n"] += " " + txt
    for k, a in areas.items():
        n = sum(len(g["items"]) for g in a["groups"])
        log(k, "lifts parsed", n, "sections", {s: len(v) for s, v in a["sections"].items()})
    return {"stamp": stamp, "weather": weather, "areas": areas}


# ---------------- SLF ----------------
def nearest_area(lon, lat):
    return min(CENTERS, key=lambda k: math.hypot((lon - CENTERS[k][0]) * 0.69, lat - CENTERS[k][1]))


def parse_slf():
    st = get(f"{SLF}/imis/stations").json()
    st = [s for s in st if BBOX[0] <= s["lon"] <= BBOX[2] and BBOX[1] <= s["lat"] <= BBOX[3]]
    daily = {}
    try:
        for d in get(f"{SLF}/imis/daily-snow").json():
            daily.setdefault(d["station_code"], []).append(d)
    except Exception as e:
        log("daily-snow fail", e)
    snow, wind = [], []
    for s in st:
        try:
            ms = get(f"{SLF}/imis/station/{s['code']}/measurements").json()
        except Exception as e:
            log("station fail", s["code"], e); continue
        ms = sorted(ms, key=lambda m: m["measure_date"])
        if not ms:
            continue
        last = ms[-1]
        base = {"code": s["code"], "name": s["label"], "elev": round(s["elevation"]), "lon": s["lon"], "lat": s["lat"],
                "area": nearest_area(s["lon"], s["lat"]), "time": last["measure_date"], "ta": last.get("TA_30MIN_MEAN")}
        if s["type"].startswith("SNOW"):
            hs = [m.get("HS") for m in ms]
            vals = [h for h in hs if h is not None]
            dd = sorted(daily.get(s["code"], []), key=lambda d: d["measure_date"])
            base.update({
                "hs": round(vals[-1]) if vals else None,
                "d24": round(vals[-1] - vals[0]) if len(vals) > 1 else None,
                "hn": dd[-1]["HN_1D"] if dd else None,
                "hnPrev": dd[-2]["HN_1D"] if len(dd) > 1 else None,
                "hsDaily": [[d["measure_date"][:10], d["HS"]] for d in dd],
                "series": [None if h is None else round(h, 1) for h in hs],
                "tss": last.get("TSS_30MIN_MEAN"),
            })
            snow.append(base)
        else:
            base.update({"vw": last.get("VW_30MIN_MEAN"), "vmax": last.get("VW_30MIN_MAX"), "dw": last.get("DW_30MIN_MEAN")})
            wind.append(base)
    # manuelle Vergleichsstationen (Beobachter, 1x täglich)
    manual = []
    try:
        sp = get(f"{SLF}/study-plot/stations").json()
        sp = [s for s in sp if BBOX[0] <= s["lon"] <= BBOX[2] and BBOX[1] <= s["lat"] <= BBOX[3]]
        for s in sp:
            try:
                ms = sorted(get(f"{SLF}/study-plot/station/{s['code']}/measurements").json(), key=lambda m: m["measure_date"])
            except Exception as e:
                log("study fail", s["code"], e); continue
            if ms:
                last = ms[-1]
                manual.append({"code": s["code"], "name": s["label"], "elev": round(s["elevation"]), "lon": s["lon"], "lat": s["lat"],
                               "area": nearest_area(s["lon"], s["lat"]), "time": last["measure_date"],
                               "hs": last.get("HS"), "hn": last.get("HN_1D")})
    except Exception as e:
        log("study-plot fail", e)
    snow.sort(key=lambda s: -s["elev"]); wind.sort(key=lambda s: -s["elev"]); manual.sort(key=lambda s: -s["elev"])
    log("SLF snow", [(s["code"], s["hs"], s["hn"]) for s in snow])
    log("SLF wind", [(s["code"], s["vw"]) for s in wind])
    log("SLF manual", [(s["code"], s["name"], s["hs"]) for s in manual])
    return {"snow": snow, "wind": wind, "manual": manual}


def ms_url(run, p):
    return f"{MS}/{run[:8]}-ch/vnut12.lssw.{run}.{p}.csv"


def ms_latest_run(now):
    """Neuester stündlicher Lauf, für den schon alle benötigten Dateien da sind."""
    h = now.replace(minute=0, second=0, microsecond=0)
    for k in range(6):
        run = (h - dt.timedelta(hours=k)).strftime("%Y%m%d%H%M")
        if all(requests.head(ms_url(run, p), headers=UA, timeout=20).status_code == 200 for p in MS_HOURLY.values()):
            return run
    raise RuntimeError("kein MeteoSwiss-Lauf gefunden")


def ms_rows(p, run, pids, lo, hi):
    """{(Punkt, Zeit): Wert} für die Punkte pids im Zeitfenster lo..hi (UTC, JJJJMMTTHHMM).
    Eine Datei enthält alle ~5800 Punkte (~33 MB). Die Sortierung ist je nach Parameter verschieden
    (nach Zeit, nach Punkt, teils gemischt), darum wird gestreamt und nur bei Zeitsortierung früh abgebrochen."""
    ids, lo, hi = {str(x).encode() for x in pids}, lo.encode(), hi.encode()
    for i in range(3):
        out = {}
        try:
            with requests.get(ms_url(run, p), headers=UA, timeout=60, stream=True) as r:
                r.raise_for_status()
                lines = r.iter_lines(chunk_size=1 << 20)
                head = next(lines).decode("latin-1").split(";")
                ip, idt, iv = head.index("point_id"), head.index("Date"), len(head) - 1
                by_time, first = None, None
                for line in lines:
                    f = line.split(b";")
                    if len(f) <= iv:
                        continue
                    if by_time is None:  # an den ersten beiden Zeilen erkennen, ob nach Zeit sortiert
                        if first is None:
                            first = f[ip]
                        else:
                            by_time = f[ip] != first
                    d = f[idt]
                    if by_time and d > hi:
                        break
                    if f[ip] in ids and lo <= d <= hi and f[iv].strip():
                        out[(int(f[ip]), d.decode())] = float(f[iv])
            return out
        except Exception as e:
            log("retry", p, e)
            time.sleep(2 + i * 3)
    raise RuntimeError("failed " + p)


def parse_meteoswiss(now):
    """Stündliche MeteoSwiss-Lokalprognose für heute und morgen an den Punkten in MS_POINTS."""
    run = ms_latest_run(now)
    day0 = now.astimezone(zoneinfo.ZoneInfo("Europe/Zurich")).replace(hour=0, minute=0, second=0, microsecond=0)
    t0 = day0.astimezone(dt.timezone.utc) + dt.timedelta(hours=1)  # erste Stunde: 00–01 Uhr Schweizer Zeit
    keys = [(t0 + dt.timedelta(hours=i)).strftime("%Y%m%d%H%M") for i in range(MS_HOURS)]
    pids = {pid for pid, _, _ in MS_POINTS.values()}
    st = {k: {"name": n, "elev": e} for k, (_, n, e) in MS_POINTS.items()}
    with cf.ThreadPoolExecutor(len(MS_HOURLY)) as ex:
        got = dict(zip(MS_HOURLY, ex.map(lambda p: ms_rows(p, run, pids, keys[0], keys[-1]), MS_HOURLY.values())))
    for f in MS_HOURLY:
        for k, (pid, _, _) in MS_POINTS.items():
            v = [got[f].get((pid, d)) for d in keys]
            st[k][f] = [None if x is None else round(x, 1) if f in ("t", "r") else int(round(x)) for x in v]
    miss = {k: f for k in st for f in MS_HOURLY if all(x is None for x in st[k][f])}
    if miss:
        log("meteoswiss missing", miss)
    if not any(x is not None for k in st for x in st[k]["t"]):
        raise ValueError("keine MeteoSwiss-Werte")
    log("meteoswiss run", run, "from", t0.isoformat())
    return {"src": "MeteoSwiss", "run": run, "t0": t0.strftime("%Y-%m-%dT%H:%M:%SZ"), "st": st}


def main():
    prev = {}
    if PREV and os.path.exists(PREV):
        try:
            prev = json.load(open(PREV))
        except Exception:
            prev = {}
    out = {"fetched": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    try:
        r = get(PDF_URL)
        out["lifts"] = parse_pdf(r.content)
        out["lifts"]["ok"] = True
        if os.environ.get("SAVE_PDF"):
            open(os.environ["SAVE_PDF"], "wb").write(r.content)
    except Exception as e:
        log("PDF FAIL", repr(e))
        out["lifts"] = {**prev.get("lifts", {}), "ok": False}
    try:
        out["slf"] = parse_slf()
        out["slf"]["ok"] = True
    except Exception as e:
        log("SLF FAIL", repr(e))
        out["slf"] = {**prev.get("slf", {}), "ok": False}
    # MeteoSwiss rechnet stündlich neu (Dateien kurz nach der vollen Stunde): solange der letzte Lauf
    # jünger als 65 min ist und vom gleichen Tag stammt, den alten Stand übernehmen statt neu zu laden.
    pw, now = prev.get("weather") or {}, dt.datetime.now(dt.timezone.utc)
    try:
        run = dt.datetime.strptime(pw.get("run", ""), "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
        t0 = dt.datetime.fromisoformat(pw["t0"].replace("Z", "+00:00"))
        reuse = pw.get("src") == "MeteoSwiss" and now - run < dt.timedelta(minutes=65) and now - t0 < dt.timedelta(hours=23)
    except Exception:
        reuse = False
    if reuse:
        out["weather"] = {**pw, "ok": True}
        log("meteoswiss reuse", pw["run"])
    else:
        try:
            out["weather"] = parse_meteoswiss(now)
            out["weather"]["ok"] = True
        except Exception as e:
            log("WEATHER FAIL", repr(e))
            out["weather"] = {**(pw if pw.get("src") == "MeteoSwiss" else {}), "ok": False}
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    json.dump(out, open(OUT, "w"), ensure_ascii=False, separators=(",", ":"))
    log("wrote", OUT, os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
