#!/usr/bin/env python3
"""Baut site/data.json aus drei öffentlichen Quellen:
1. Jungfraubahnen Live-JSON (Status jeder Anlage & Piste, Schnee, Lawinenstufe)
2. SLF Measurement API (IMIS-Stationen, dieselben Daten wie WhiteRisk)
3. MeteoSwiss Open Data, Lokalprognosen (per HTTP-Range-Suche, ~1.7 MB statt ~137 MB)
Fällt eine Quelle aus, bleibt der letzte gute Stand aus der bisherigen data.json erhalten.
"""
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import sys
import time
import zoneinfo

import requests

OUT = sys.argv[1] if len(sys.argv) > 1 else "site/data.json"
PREV = os.environ.get("PREV_JSON", "")
RESORT_URL = "https://www.jungfrau.ch/api/live-data/resort?locale=de"
SLF = "https://measurement-api.slf.ch/public/api"
MS = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-local-forecasting"
# (point_id, point_type_id, Anzeige, Höhe m) aus ogd-local-forecasting_meta_point.csv
MS_POINTS = {
    "eigergletscher": (382302, 2, "Eigergletscher", 2311),
    "kleinescheidegg": (4270, 1, "Kleine Scheidegg", 2060),
    "wengen": (382300, 2, "Wengen", 1277),
    "grindelwald": (381800, 2, "Grindelwald", 1038),
    "oberlaeger": (4271, 1, "First (Oberläger)", 1980),
    "schilthorn": (1028, 3, "Schilthorn", 2969),
    "muerren": (4824, 1, "Mürren", 1660),
    "lauterbrunnen": (233, 1, "Lauterbrunnen", 815),
}
MS_HOURLY = {"t": "tre200h0", "c": "jww003i0", "w": "fu3010h0", "g": "fu3010h1", "r": "rre150h0"}
MS_HOURS = 48  # heute und morgen (Schweizer Zeit)
UA = {"User-Agent": "jungfrau-lifte (github.com/godinezjoel/jungfrau-lifte)"}
AREA_MAP = {"grindelwald_wengen": "gw", "grindelwald_first": "fi", "muerren_schilthorn": "mu"}
CENTERS = {"gw": (7.955, 46.595), "fi": (8.055, 46.650), "mu": (7.870, 46.560)}
BBOX = (7.80, 46.52, 8.12, 46.70)
ZURICH = zoneinfo.ZoneInfo("Europe/Zurich")

STATUS_MAP = {"OPEN": "o", "IN_PREPARATION": "p"}
LIFT_GROUP = {
    "RACK_RAILWAY": ("Bahnen", "rail"),
    "RAILWAY": ("Bahnen", "rail"),
    "FUNICULAR": ("Bahnen", "rail"),
    "AERIAL_TRAMWAY": ("Luftseilbahnen", "cable"),
    "CABLE_CAR": ("Gondelbahnen", "gondola"),
    "CHAIR_LIFT_2_SEATS": ("Sesselbahnen", "chair"),
    "CHAIR_LIFT_4_SEATS": ("Sesselbahnen", "chair"),
    "CHAIR_LIFT_6_SEATS": ("Sesselbahnen", "chair"),
    "CHAIR_LIFT": ("Sesselbahnen", "chair"),
    "SKI_LIFT": ("Skilifte", "drag"),
    "CONVEYOR_BELT": ("Skilifte", "drag"),
    "BUS": ("Bus", ""),
}
TRACK_SEC = {
    "PISTE_EASY": "Pisten",
    "PISTE_MEDIUM": "Pisten",
    "PISTE_HARD": "Pisten",
    "PISTE_COMBINED": "Pisten",
    "PISTE_VARIANT": "Pisten",
    "VALLEY_RUN": "Pisten",
    "TOBOGGANING": "Schlittelwege",
    "TOBOGGANING_COMBINED": "Schlittelwege",
    "HIKING": "Winterwanderwege",
    "FUN": "Fun",
}
QUALITY_DE = {
    "POWDER": "Pulver",
    "HARD": "Hart",
    "SPRING": "Sulz",
    "WET": "Nass",
    "GRIPPY": "Griffig",
    "FRESH": "Neuschnee",
    "FROZEN": "Gefroren",
    "GRANULAR": "Firn",
}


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


# ---------------- Jungfrau Live-JSON ----------------
def parse_resort(data):
    lu = data.get("lastUpdated")
    stamp = None
    if lu:
        try:
            ts = dt.datetime.fromisoformat(lu.replace("Z", "+00:00")).astimezone(ZURICH)
            stamp = ts.strftime("%d.%m.%Y %H:%M")
        except Exception:
            stamp = lu

    areas = {}
    for res in data.get("resorts") or []:
        rid = (res.get("resort") or {}).get("id")
        key = AREA_MAP.get(rid)
        if not key:
            continue
        s = res.get("summary") or {}
        pistes = s.get("pistes") or {}
        lifts_sum = s.get("lifts") or {}
        peak_snow = s.get("peakSnow") or {}
        aval = (s.get("avalancheRisk") or {}).get("level")
        valley_el = ((res.get("resort") or {}).get("valley") or {}).get("elevation")
        peak_el = ((res.get("resort") or {}).get("peak") or {}).get("elevation")
        msgs = [re.sub(r"\*+", "", m).strip() for m in ((s.get("messages") or {}).get("de") or []) if m.strip()]
        rep = ((s.get("pistesReport") or {}).get("de") or "").strip()
        info = " ".join(msgs) or (rep if rep and "www.jungfrau.ch" not in rep else None)

        seen, by_grp = set(), {}
        raw_lifts = sorted(
            (l for l in (res.get("lifts") or []) if l.get("showInReport") and l.get("liftType") != "AVALANCHE_INFO"),
            key=lambda l: (l.get("orderInReport") or 0, l.get("name") or ""),
        )
        for l in raw_lifts:
            name = (l.get("name") or "").strip()
            ltype = l.get("liftType") or ""
            if not name or (name, ltype) in seen:
                continue
            seen.add((name, ltype))
            grp, kind = LIFT_GROUP.get(ltype, ("Anlagen", ""))
            item = {"n": name, "s": STATUS_MAP.get(l.get("status"), "c")}
            if kind:
                item["k"] = kind
            by_grp.setdefault(grp, []).append(item)
        groups = [{"g": g, "items": items} for g, items in by_grp.items()]

        sections = {}
        raw_tracks = sorted(
            (t for t in (res.get("tracks") or []) if t.get("showInReport")),
            key=lambda t: (t.get("orderInReport") or 0, t.get("name") or ""),
        )
        for t in raw_tracks:
            sec = TRACK_SEC.get(t.get("trackType"))
            name = (t.get("name") or "").strip()
            if sec and name:
                sections.setdefault(sec, []).append({"n": name, "s": STATUS_MAP.get(t.get("status"), "c")})

        cond = peak_snow.get("condition")
        areas[key] = {
            "km": [round(pistes["metersOpen"] / 1000), round(pistes["metersTotal"] / 1000)]
            if pistes.get("metersTotal") is not None
            else None,
            "lifts": [int(lifts_sum["open"]), int(lifts_sum["total"])]
            if lifts_sum.get("total") is not None
            else None,
            "snow": peak_snow.get("heightInCm"),
            "newsnow": peak_snow.get("last24hInCm"),
            "quality": QUALITY_DE.get(cond) if cond and cond != "UNAVAILABLE" else None,
            "aval": int(aval) if aval else None,
            "alt": f"{valley_el}–{peak_el} m" if valley_el and peak_el else None,
            "info": info,
            "groups": groups,
            "sections": sections,
        }
        n_lifts = sum(len(g["items"]) for g in groups)
        log(key, "lifts", n_lifts, "sections", {sn: len(v) for sn, v in sections.items()})

    if sum(len(g["items"]) for a in areas.values() for g in a["groups"]) == 0:
        raise ValueError("keine Anlagen im Resort-JSON gefunden")
    return {"stamp": stamp, "areas": areas}


# ---------------- SLF ----------------
def nearest_area(lon, lat):
    return min(CENTERS, key=lambda k: math.hypot((lon - CENTERS[k][0]) * 0.69, lat - CENTERS[k][1]))


def _fetch_station(path):
    try:
        return get(f"{SLF}/{path}").json()
    except Exception as e:
        log("slf station fail", path, e)
        return None


def parse_slf():
    st = get(f"{SLF}/imis/stations").json()
    st = [s for s in st if BBOX[0] <= s["lon"] <= BBOX[2] and BBOX[1] <= s["lat"] <= BBOX[3]]
    daily = {}
    try:
        for d in get(f"{SLF}/imis/daily-snow").json():
            daily.setdefault(d["station_code"], []).append(d)
    except Exception as e:
        log("daily-snow fail", e)

    with cf.ThreadPoolExecutor(8) as ex:
        imis_res = list(ex.map(lambda s: _fetch_station(f"imis/station/{s['code']}/measurements"), st))

    snow, wind = [], []
    for s, ms in zip(st, imis_res):
        if not ms:
            continue
        ms = sorted(ms, key=lambda m: m["measure_date"])
        last = ms[-1]
        base = {
            "code": s["code"],
            "name": s["label"],
            "elev": round(s["elevation"]),
            "area": nearest_area(s["lon"], s["lat"]),
            "time": last["measure_date"],
            "ta": last.get("TA_30MIN_MEAN"),
        }
        if s["type"].startswith("SNOW"):
            hs = [m.get("HS") for m in ms]
            vals = [h for h in hs if h is not None]
            dd = sorted(daily.get(s["code"], []), key=lambda d: d["measure_date"])
            base.update({
                "hs": round(vals[-1]) if vals else None,
                "d24": round(vals[-1] - vals[0]) if len(vals) > 1 else None,
                "hn": dd[-1]["HN_1D"] if dd else None,
                "series": [None if h is None else round(h, 1) for h in hs],
            })
            snow.append(base)
        else:
            base.update({
                "vw": last.get("VW_30MIN_MEAN"),
                "vmax": last.get("VW_30MIN_MAX"),
                "dw": last.get("DW_30MIN_MEAN"),
            })
            wind.append(base)

    manual = []
    try:
        sp = get(f"{SLF}/study-plot/stations").json()
        sp = [s for s in sp if BBOX[0] <= s["lon"] <= BBOX[2] and BBOX[1] <= s["lat"] <= BBOX[3]]
        with cf.ThreadPoolExecutor(4) as ex:
            sp_res = list(ex.map(lambda s: _fetch_station(f"study-plot/station/{s['code']}/measurements"), sp))
        for s, ms in zip(sp, sp_res):
            if ms:
                last = sorted(ms, key=lambda m: m["measure_date"])[-1]
                manual.append({
                    "code": s["code"],
                    "name": s["label"],
                    "elev": round(s["elevation"]),
                    "area": nearest_area(s["lon"], s["lat"]),
                    "time": last["measure_date"],
                    "hs": last.get("HS"),
                    "hn": last.get("HN_1D"),
                })
    except Exception as e:
        log("study-plot fail", e)

    snow.sort(key=lambda s: -s["elev"])
    wind.sort(key=lambda s: -s["elev"])
    manual.sort(key=lambda s: -s["elev"])
    log("SLF snow", [(s["code"], s["hs"], s["hn"]) for s in snow])
    log("SLF wind", [(s["code"], s["vw"]) for s in wind])
    log("SLF manual", [(s["code"], s["name"], s["hs"]) for s in manual])
    if not snow and not wind:
        raise ValueError("keine SLF-Stationsdaten")
    return {"snow": snow, "wind": wind, "manual": manual}


# ---------------- MeteoSwiss ----------------
def ms_url(run, p):
    return f"{MS}/{run[:8]}-ch/vnut12.lssw.{run}.{p}.csv"


def ms_latest_run(now):
    """Neuester stündlicher Lauf, für den schon alle benötigten Dateien da sind."""
    def ok(url):
        for i in range(2):
            try:
                return requests.head(url, headers=UA, timeout=20).status_code == 200
            except requests.RequestException as e:
                log("retry head", url, e)
                if i == 0:
                    time.sleep(1)
        return False

    h = now.replace(minute=0, second=0, microsecond=0)
    for k in range(6):
        run = (h - dt.timedelta(hours=k)).strftime("%Y%m%d%H%M")
        if all(ok(ms_url(run, p)) for p in MS_HOURLY.values()):
            return run
    raise RuntimeError("kein MeteoSwiss-Lauf gefunden")


_MS_ORD = {
    "pid": lambda t, p, d: (int(p), d),
    "type_pid": lambda t, p, d: (t, int(p), d),
    "type_str": lambda t, p, d: (t, p, d),
    "time_pid": lambda t, p, d: (d, int(p)),
    "time_type": lambda t, p, d: (d, t, int(p)),
    "time_str": lambda t, p, d: (d, t, p),
}


def _merge_ranges(w):
    w = sorted(w)
    m = []
    for a, b in w:
        if m and a <= m[-1][1] + 1:
            m[-1] = (m[-1][0], max(m[-1][1], b))
        else:
            m.append((a, b))
    return m


def _multi_range(sess, url, ranges):
    out = []
    for i in range(0, len(ranges), 150):
        ch = ranges[i:i + 150]
        r = sess.get(url, headers={**UA, "Range": "bytes=" + ",".join(f"{a}-{b}" for a, b in ch)}, timeout=60)
        if r.status_code != 206:
            raise RuntimeError(f"range status {r.status_code}")
        if len(ch) == 1:
            out.append((ch[0][0], r.content))
            continue
        bd = r.headers["content-type"].split("boundary=")[1].encode()
        for part in r.content.split(b"--" + bd)[1:-1]:
            h, _, body = part.partition(b"\r\n\r\n")
            out.append((int(re.search(rb"bytes (\d+)-", h).group(1)), body.rstrip(b"\r\n")))
    return sorted(out)


def _first_row(buf):
    for l in buf.split(b"\n")[1:-1]:
        f = l.split(b";")
        if len(f) == 4 and f[0].isdigit() and f[1].isdigit() and f[2].isdigit():
            return int(f[1]), f[0].decode(), int(f[2])
    return None


def ms_rows_range(p, run, targets, hours):
    """Extrahiert nur die benötigten Byte-Bereiche aus der ~33 MB CSV (~80x weniger Traffic)."""
    url = ms_url(run, p)
    sess = requests.Session()
    size = int(sess.head(url, headers=UA, timeout=20).headers["content-length"])
    n, W, MAXW = 400, 100, 6000
    P = [(o, k) for o, x in _multi_range(sess, url, [(size * i // n, size * i // n + W) for i in range(n)]) if (k := _first_row(x))]
    order = next((nm for nm, f in _MS_ORD.items() if all(f(*P[i][1]) <= f(*P[i + 1][1]) for i in range(len(P) - 1))), None)
    if not order:
        raise RuntimeError(f"unknown sort order for {p}")
    f = _MS_ORD[order]
    if order.startswith("time"):
        want = [(f(t, str(pid), h), f(t, str(pid), h)) for h in hours for t, pid in targets]
    else:
        want = [(f(t, str(pid), hours[0]), f(t, str(pid), hours[-1])) for t, pid in targets]
    known = [(0, (-1,))] + [(o, f(*k)) for o, k in P] + [(size, (float("inf"),))]
    for _ in range(10):
        known.sort()
        wins = _merge_ranges([(max(o for o, k in known if k < kl), min(o for o, k in known if k > kh)) for kl, kh in want])
        big = [(a, b) for a, b in wins if b - a > MAXW]
        if not big:
            break
        rng = _merge_ranges([(a + (b - a) * i // 16, a + (b - a) * i // 16 + W) for a, b in big for i in range(1, 16)])
        known += [(o, f(*k)) for o, x in _multi_range(sess, url, rng) if (k := _first_row(x))]
    out = {}
    lo_h, hi_h = hours[0], hours[-1]
    for _, buf in _multi_range(sess, url, _merge_ranges([(a, min(b + 120, size - 1)) for a, b in wins])):
        for l in buf.split(b"\n"):
            x = l.split(b";")
            if len(x) == 4 and x[0].isdigit() and x[1].isdigit() and x[2].isdigit() and x[3].strip():
                t_id, pid, h = int(x[1]), int(x[0]), int(x[2])
                if (t_id, pid) in targets and lo_h <= h <= hi_h:
                    out[(pid, str(h))] = float(x[3])
    return out


def ms_rows(p, run, pids, lo, hi):
    """Streaming-Fallback für MeteoSwiss-CSVs."""
    ids, lo_b, hi_b = {str(x).encode() for x in pids}, lo.encode(), hi.encode()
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
                    if by_time is None:
                        if first is None:
                            first = f[ip]
                        else:
                            by_time = f[ip] != first
                    d = f[idt]
                    if by_time and d > hi_b:
                        break
                    if f[ip] in ids and lo_b <= d <= hi_b and f[iv].strip():
                        out[(int(f[ip]), d.decode())] = float(f[iv])
            return out
        except Exception as e:
            log("retry", p, e)
            time.sleep(2 + i * 3)
    raise RuntimeError("failed " + p)


def _fetch_ms_param(p, run, targets, pids, keys, hours):
    try:
        return ms_rows_range(p, run, targets, hours)
    except Exception as e:
        log("range fallback", p, e)
        return ms_rows(p, run, pids, keys[0], keys[-1])


def parse_meteoswiss(now):
    """Stündliche MeteoSwiss-Lokalprognose für heute und morgen an den Punkten in MS_POINTS."""
    run = ms_latest_run(now)
    day0 = now.astimezone(ZURICH).replace(hour=0, minute=0, second=0, microsecond=0)
    t0 = day0.astimezone(dt.timezone.utc) + dt.timedelta(hours=1)
    keys = [(t0 + dt.timedelta(hours=i)).strftime("%Y%m%d%H%M") for i in range(MS_HOURS)]
    hours = [int(k) for k in keys]
    pids = {pid for pid, _, _, _ in MS_POINTS.values()}
    targets = {(pt, pid) for pid, pt, _, _ in MS_POINTS.values()}
    st = {k: {"name": n, "elev": e} for k, (_, _, n, e) in MS_POINTS.items()}
    with cf.ThreadPoolExecutor(len(MS_HOURLY)) as ex:
        got = dict(zip(MS_HOURLY, ex.map(lambda p: _fetch_ms_param(p, run, targets, pids, keys, hours), MS_HOURLY.values())))
    for f in MS_HOURLY:
        for k, (pid, _, _, _) in MS_POINTS.items():
            v = [got[f].get((pid, d)) for d in keys]
            st[k][f] = [None if x is None else round(x, 1) if f in ("t", "r") else int(round(x)) for x in v]
    miss = {k: f for k in st for f in MS_HOURLY if all(x is None for x in st[k][f])}
    if miss:
        log("meteoswiss missing", miss)
    if not any(x is not None for k in st for x in st[k]["t"]):
        raise ValueError("keine MeteoSwiss-Werte")
    log("meteoswiss run", run, "from", t0.isoformat())
    return {"src": "MeteoSwiss", "run": run, "t0": t0.strftime("%Y-%m-%dT%H:%M:%SZ"), "st": st}


def _payload(d):
    return {k: v for k, v in d.items() if k != "fetched"}


def main():
    prev = {}
    if PREV and os.path.exists(PREV):
        try:
            with open(PREV) as f:
                prev = json.load(f)
        except Exception:
            prev = {}
    now = dt.datetime.now(dt.timezone.utc)
    out = {"fetched": now.isoformat(timespec="seconds")}

    try:
        out["lifts"] = parse_resort(get(RESORT_URL).json())
        out["lifts"]["ok"] = True
    except Exception as e:
        log("RESORT FAIL", repr(e))
        out["lifts"] = {**prev.get("lifts", {}), "ok": False}

    try:
        out["slf"] = parse_slf()
        out["slf"]["ok"] = True
    except Exception as e:
        log("SLF FAIL", repr(e))
        out["slf"] = {**prev.get("slf", {}), "ok": False}

    # MeteoSwiss-Prognosen ändern sich stündlich kaum: 3 Stunden lang wiederverwenden (spart ~3x Requests).
    pw = prev.get("weather") or {}
    try:
        run = dt.datetime.strptime(pw.get("run", ""), "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
        t0 = dt.datetime.fromisoformat(pw["t0"].replace("Z", "+00:00"))
        reuse = pw.get("src") == "MeteoSwiss" and now - run < dt.timedelta(minutes=185) and now - t0 < dt.timedelta(hours=23)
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

    # Deploy überspringen, wenn sich nichts geändert hat und der letzte Stand <30 min alt ist.
    changed = True
    if prev and _payload(out) == _payload(prev):
        try:
            prev_t = dt.datetime.fromisoformat(prev["fetched"].replace("Z", "+00:00"))
            if now - prev_t < dt.timedelta(minutes=30):
                changed = False
                log("unchanged (<30 min), skipping deploy")
        except Exception:
            pass

    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    log("wrote", OUT, os.path.getsize(OUT), "bytes")

    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")


if __name__ == "__main__":
    main()
