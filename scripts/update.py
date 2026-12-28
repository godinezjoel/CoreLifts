#!/usr/bin/env python3
"""Baut site/data.json aus drei öffentlichen Quellen:
1. Jungfraubahnen Live-JSON (Status jeder Anlage & Piste, Schnee, Lawinenstufe)
2. SLF Measurement API (IMIS-Stationen, dieselben Daten wie WhiteRisk)
3. MeteoSwiss Open Data, Lokalprognosen (per HTTP-Range-Suche, ~1.7 MB statt ~137 MB)
Fällt eine Quelle aus, bleibt der letzte gute Stand aus der bisherigen data.json erhalten.
"""
import bisect
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import struct
import sys
import tempfile
import time
from urllib.parse import urlparse
import zlib
import zoneinfo

import requests
from requests.adapters import HTTPAdapter

OUT = sys.argv[1] if len(sys.argv) > 1 else "site/data.json"
PREV = os.environ.get("PREV_JSON", "")
PREV_SNOW = os.environ.get("PREV_SNOW", "")
RESORT_URL = "https://www.jungfrau.ch/api/live-data/resort?locale=de"
JF_SEASON_URL = "https://www.jungfrau.ch/de-ch/jungfrau-ski-region/pistenbericht/"
AD_URL = "https://www.adelboden-lenk.ch/de/Service/Anlagen-Pisten"
SLF = "https://measurement-api.slf.ch/public/api"
# Schneehöhenkarte (SLF-Modell, Flächen von der MeteoSchweiz-Website; kein dokumentiertes Open-Data-Angebot).
# Auf False setzen, um sie ganz abzuschalten: «Schneehöhe» verschwindet dann aus der App.
SNOWMAP_ON = True
SNOWMAP_URL = "https://www.meteoschweiz.admin.ch/product/output"
SNOWMAP_KEY = "snow/maps/heights"
SNOWMAP_MIN = (5, 20, 50, 80, 120, 200, 300, 400)  # cm: Klasse k beginnt bei SNOWMAP_MIN[k-1]
SNOWMAP_NONE = 9  # weisse Inseln unter 5 cm, liegen über den anderen Flächen
SLF_SKIP = {"TRU1"}  # Schwarzhorn 3088 m (Walliser Grenze): zu hoch für 1900–2330 m Lifte in Adelboden-Lenk
SLF_BULLETIN_URL = "https://aws.slf.ch/api/bulletin/caaml/de/json"
SLF_REGIONS = {"gw": "CH-1242", "fi": "CH-1242", "mu": "CH-1234", "ad": "CH-1226"}
AVAL_MAP = {"low": 1, "moderate": 2, "considerable": 3, "high": 4, "very_high": 5}
TRANSIT_URL = "https://transport.opendata.ch/v1/stationboard"
TRANSIT_CONN_URL = "https://transport.opendata.ch/v1/connections"
WARNINGS_URL = "https://feeds.meteoalarm.org/api/v1/warnings/feeds-switzerland"
WARN_TYPES = {"1": "wind", "2": "snow", "3": "thunder", "4": "fog", "5": "heat", "6": "cold", "8": "fire", "10": "rain", "11": "flood", "12": "rain"}
WARN_MIN_CEIL = 950.0  # Warnungen nur für Tieflagen (<950 m, z. B. Strassenglätte) ignorieren
MS = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-local-forecasting"
# (point_id, point_type_id, Anzeige, Höhe m) aus ogd-local-forecasting_meta_point.csv
MS_POINTS = {
    "eigergletscher": (382302, 2, "Eigergletscher", 2311),
    "kleinescheidegg": (4270, 1, "Kleine Scheidegg", 2060),
    "wengen": (382300, 2, "Wengen", 1277),
    "grindelwald": (381800, 2, "Grindelwald", 1038),
    "schwarzhoren": (722, 3, "Schwarzhoren", 2928),  # Gipfel 2.2 km von Oberjoch: Wind für exponierte First-Bahnen
    "oberlaeger": (4271, 1, "First (Oberläger)", 1980),
    "schilthorn": (1028, 3, "Schilthorn", 2969),
    "muerren": (4824, 1, "Mürren", 1660),
    "lauterbrunnen": (233, 1, "Lauterbrunnen", 815),
    "albristhorn": (736, 3, "Albristhorn", 2762),
    "lohnerhuette": (464, 3, "Lohnerhütte", 2171),
    "adelboden": (63, 1, "Adelboden", 1321),
    "lenk": (4473, 1, "Lenk", 1075),
}
MS_HOURLY = {
    "t": "tre200h0",
    "c": "jww003i0",
    "w": "fu3010h0",
    "g": "fu3010h1",
    "d": "dkl010h0",
    "r": "rre150h0",
    "p": "rp0003i0",
}
MS_DAILY = {"c": "jp2000d0", "mn": "tre200pn", "mx": "tre200px", "r": "rka150p0"}
# Gemessene Temperatur je Prognosepunkt, nur wo eine offene Station nah und auf ähnlicher Höhe (< 200 m) steht.
# ("smn", Kürzel, Name, Höhe m) = MeteoSwiss-Station, ("slf", Code) = SLF-IMIS-Station (Name/Höhe aus data.json).
# Ohne Station (Lenk, Mürren, Lauterbrunnen, Grindelwald, Wengen, Lohnerhütte) bleibt es bei der Prognose.
WX_OBS = {
    "adelboden": ("smn", "ABO", "Adelboden", 1324),
    "schilthorn": ("slf", "SCH1"),
    "albristhorn": ("slf", "FAE1"),
    "eigergletscher": ("slf", "MAN1"),
    "kleinescheidegg": ("slf", "LHO2"),
    "oberlaeger": ("slf", "FIR2"),
}
SMN_T_URL = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-smn/{s}/ogd-smn_{s}_t_now.csv"
LAPSE = 0.0065  # °C pro m (Standardatmosphäre), nur für die kleinen Höhenunterschiede oben
OBS_MAX_AGE = dt.timedelta(hours=3)
MS_HOURS = 48  # heute und morgen (Schweizer Zeit)
MS_DAYS = 7
RADAR_STAC = "https://data.geo.admin.ch/api/stac/v1/collections/ch.meteoschweiz.ogd-radar-precip/items"
RADAR_META_POINTS = f"{MS}/ogd-local-forecasting_meta_point.csv"
RADAR_CCS4 = (710, 640, 2255000, 1480000)  # (W, H, E0, N1) in LV95 (1 km/px)
RADAR_CROP = (225, 180, 360, 230)  # (c0, r0, w, h) -> E 2480..2840 km, N 1070..1300 km
# Klassengrenzen der MeteoSwiss-Niederschlagskarte (mm/h): Klasse k = THRESH[k-1] .. THRESH[k]
RADAR_THRESH = (0.2, 1.0, 2.0, 4.0, 6.0, 10.0, 20.0, 40.0, 60.0)
# Werte genau auf (oder durch Rundung knapp unter) einer Schwelle gehören zur Klasse (MeteoSwiss: «0.2 bis 1»)
RADAR_EPS = 1e-6
RADAR_SIMPLIFY = 0.15  # km Toleranz beim Vereinfachen der Konturen (Gitter: 1 km)
# Obergrenze je Frame (JSON-Bytes), damit data.json auf dem Handy klein bleibt. Reicht stärkeres Vereinfachen nicht,
# wird auf einem gröberen Raster nachgezeichnet (km je Zelle, Maximum der Zellen: starke Gewitterkerne bleiben).
# Raster mit mehr als RADAR_MAX_CROSSINGS Konturschnitten werden gar nicht erst versucht (zu gross, zu langsam).
RADAR_MAX_BYTES = 45_000
RADAR_GRIDS = (1, 2, 4, 8, 16)
RADAR_MAX_CROSSINGS = 20_000
RADAR_DISK = [
    (dx, dy, 1.0 - (dx * dx + dy * dy) / 22.0)
    for dy in range(-4, 5)
    for dx in range(-4, 5)
    if dx * dx + dy * dy <= 18
]
UA = {"User-Agent": "CoreLifts (github.com/godinezjoel/CoreLifts)"}
SESSION = requests.Session()
SESSION.headers.update(UA)
_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16)
SESSION.mount("https://", _ADAPTER)
_SLF_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,20}$")
MAX_HTTP_BYTES = 10_000_000
MAX_CSV_BYTES = 60_000_000
AREA_MAP = {"grindelwald_wengen": "gw", "grindelwald_first": "fi", "muerren_schilthorn": "mu"}
CENTERS = {"gw": (7.955, 46.595), "fi": (8.055, 46.650), "mu": (7.870, 46.560), "ad": (7.510, 46.463)}
BBOXES = [(7.80, 46.52, 8.12, 46.70), (7.37, 46.36, 7.65, 46.55)]
HY = str.maketrans({"‑": "-", "‐": "-", "–": "–", "\u00a0": " "})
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
    "FUN": "Parks",
}
TRACK_DIFF = {"PISTE_EASY": "easy", "PISTE_MEDIUM": "intermediate", "PISTE_HARD": "advanced"}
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


def _finite(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _parse_finite(s):
    v = float(s)
    if not math.isfinite(v):
        raise ValueError("non-finite float")
    return v


def _valid_geo_href(href):
    if not isinstance(href, str) or not href:
        return False
    u = urlparse(href)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host == "geo.admin.ch" or host.endswith(".geo.admin.ch")) and u.username is None and u.password is None


def _check_https(r):
    u = getattr(r, "url", None)
    if isinstance(u, str) and u and not u.startswith("https://"):
        raise ValueError("non-https redirect: " + u)


def get(url, max_bytes=MAX_HTTP_BYTES, **kw):
    if not str(url).startswith("https://"):
        raise ValueError("non-https url: " + str(url))
    for i in range(3):
        try:
            r = SESSION.get(url, timeout=30, stream=True, **kw)
            try:
                r.raise_for_status()
                _check_https(r)
                chunks, total = [], 0
                for ch in r.iter_content(chunk_size=65536):
                    if not ch:
                        continue
                    total += len(ch)
                    if total > max_bytes:
                        raise ValueError(f"response too large (>{max_bytes} B): {url}")
                    chunks.append(ch)
                r._content = b"".join(chunks)
                return r
            finally:
                r.close()
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 0
            if 400 <= code < 500 and code not in (408, 429):
                raise  # 404 & Co. werden durch Warten nicht besser
            log("retry", url, e)
            time.sleep(2 + i * 3)
        except ValueError:
            raise
        except Exception as e:
            log("retry", url, e)
            time.sleep(2 + i * 3)
    raise RuntimeError("failed " + url)


def _ts(v):
    """ISO-Zeit -> datetime (UTC-bewusst) oder None."""
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def fresh(ts, now, **age):
    """True, wenn der Zeitstempel jünger als die angegebene Dauer ist."""
    t = _ts(ts)
    return t is not None and now - t < dt.timedelta(**age)


MONTHS = ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"]
_MON = "(" + "|".join(MONTHS) + ")"
_DATE = r"(\d{1,2}\.\d{1,2}\.\d{4})"
_TIME = r"(?<![\d.:])(\d{1,2})[:.](\d{2})(?!\.?\d)"
_RANGE = re.compile(_TIME + r"\s*[-–]\s*" + _TIME)
_CHANGE = re.compile(r"\s*(?:Uhr|hr)?\s*[/,;|]?\s*ab\s+" + _DATE + r"\s*:?\s*(?:bis\s+)?(?:" + _TIME + r"\s*[-–]\s*)?" + _TIME, re.I)


def _date(s):
    try:
        return dt.datetime.strptime(s, "%d.%m.%Y").date()
    except ValueError:
        return None


def _hm(h, m):
    return f"{int(h):02d}:{m}"


def _numeric_dates(text):
    """Schreibt «7. Dezember 2026» als 7.12.2026; fehlt beim Beginn das Jahr, folgt es aus dem Ende."""
    num = lambda name: MONTHS.index(name.lower()) + 1

    def both(m):
        m0, m1, y1 = num(m.group(2)), num(m.group(4)), int(m.group(5))
        return f"{m.group(1)}.{m0}.{y1 if m0 <= m1 else y1 - 1} bis {m.group(3)}.{m1}.{y1}"

    d = r"(\d{1,2})\s*\.\s*"
    text = re.sub(d + _MON + r"\s+bis\s+" + d + _MON + r"\s+(\d{4})", both, text, flags=re.I)
    return re.sub(d + _MON + r"\s+(\d{4})", lambda m: f"{m.group(1)}.{num(m.group(2))}.{m.group(3)}", text, flags=re.I)


def _current_part(text, today):
    """Textteil der Zeiten, die heute gelten (sonst die nächsten); "" wenn alle Daten abgelaufen sind."""
    blocks = [(m, _date(m.group(1)), _date(m.group(2))) for m in re.finditer(_DATE + r"\s*(?:[-–]|bis)\s*" + _DATE, text)]
    blocks = [b for b in blocks if b[1] and b[2]]
    if not blocks:
        return text
    parts = []
    for i, (m, d0, d1) in enumerate(blocks):
        part = text[m.end():blocks[i + 1][0].start() if i + 1 < len(blocks) else len(text)]
        if d1 >= today and re.search(_TIME, part):
            parts.append((max(d0, today), part))
    if parts:
        return min(parts, key=lambda p: p[0])[1]
    # Zeiten können auch vor den Saisondaten stehen; abgelaufene Saisons gelten nicht mehr
    return text[:blocks[0][0].start()] if any(d1 >= today for _, _, d1 in blocks) else ""


def _range_on(text, today):
    """Erste Zeitspanne (von, bis) inkl. angekündigter Änderungen («ab 30.01.2027 bis 16:30»)."""
    m = _RANGE.search(text)
    if not m:
        return None, None
    fr, to = _hm(m.group(1), m.group(2)), _hm(m.group(3), m.group(4))
    pos = m.end()
    while True:
        c = _CHANGE.match(text, pos)
        if not c:
            return fr, to
        if _date(c.group(1)) and today >= _date(c.group(1)):
            fr, to = _hm(c.group(2), c.group(3)) if c.group(2) else fr, _hm(c.group(4), c.group(5))
        pos = c.end()


def parse_hours(text, today=None):
    """Betriebszeiten als {from, to, up, upn}: to = Ende inkl. Talfahrt, up = letzte Bergfahrt, upn = Zusatztext."""
    today = today or dt.datetime.now(ZURICH).date()
    clean = _numeric_dates(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")))
    part = _current_part(clean, today)
    out = {}
    both = re.search(r"Bergfahrt\s*:(.*?)Talfahrt\s*:(.*)", part)
    if both and _RANGE.search(both.group(1)) and _RANGE.search(both.group(2)):
        fr, up = _range_on(both.group(1), today)
        down = _range_on(both.group(2), today)[1]
    else:
        fr, up = _range_on(part, today)
        m = re.search(r"Letzte Talfahrt[^:\d]{0,40}:?\s*" + _TIME, part, re.I)
        down = _hm(*m.groups()) if m else None
    if fr:
        out["from"] = fr
    if up:
        out["to"] = max(up, down) if down else up
        if out["to"] != up:
            out["up"] = up
    last = r"Letzte Bergfahrt[^:\d]{0,40}:?\s*"
    multi = re.search(last + r"((?:" + _TIME + r"\s*Uhr\s+bis\s+[A-ZÄÖÜ][\wäöü]+[\s,]*){2,})", part, re.I)
    m = multi or re.search(last + r"(" + _TIME + ")", part, re.I)
    if m:
        ups = max(_hm(*t) for t in re.findall(_TIME, m.group(1)))
        if ups < out.get("to", "99"):
            out["up"] = ups
        if multi:
            out["upn"] = re.sub(r"\s*Uhr\s+bis", " bis", re.sub(r"\s+(?=\d)", ", ", m.group(1).strip()))
    return out


def _extract_hours(text, today=None):
    h = parse_hours(text, today)
    return h.get("from"), h.get("to")


def _extract_close_time(text, today=None):
    """Extrahiert die aktuelle Schliesszeit (HH:MM) aus Betriebszeiten-Text."""
    return _extract_hours(text, today=today)[1]


def _area_hours(groups):
    """Berechnet reguläre Skibetriebszeiten [von, bis] eines Gebiets (ohne Spät-/Pendelbahnen nach 19:30)."""
    def to_min(t):
        h, m = map(int, t.split(":"))
        return h * 60 + m

    items = [it for g in groups for it in g.get("items", [])]
    for pool in ([it for it in items if it.get("s") == "o"], items):
        opens = [it["from"] for it in pool if it.get("from") and 360 <= to_min(it["from"]) <= 720]
        closes = [it.get("up") or it["to"] for it in pool if it.get("to")]
        closes = [t for t in closes if 780 <= to_min(t) <= 1170]
        if opens or closes:
            return [min(opens, key=to_min) if opens else None, max(closes, key=to_min) if closes else None]
    return None


# ---------------- Jungfrau Live-JSON ----------------
def parse_resort(data, today=None):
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
        msgs = [re.sub(r"\*+", "", m).strip() for m in ((s.get("messages") or {}).get("de") or []) if m.strip()]
        rep = ((s.get("pistesReport") or {}).get("de") or "").strip()
        info = " ".join(msgs) or (rep if rep and "www.jungfrau.ch" not in rep else None)

        EXTRA_MU = {"Lauterbrunnen – Grütschalp", "Gimmelwald – Mürren", "Stechelberg - Mürren"}
        seen, by_grp = set(), {}
        raw_lifts = sorted(
            (
                l for l in (res.get("lifts") or [])
                if (l.get("showInReport") or (key == "mu" and (l.get("name") or "").strip() in EXTRA_MU))
                and l.get("liftType") in LIFT_GROUP
            ),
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
            if l.get("id"):
                item["id"] = l["id"]  # damit das Frontend den Live-Status direkt zuordnen kann
            if kind:
                item["k"] = kind
            item.update(parse_hours(l.get("info"), today))
            by_grp.setdefault(grp, []).append(item)
        groups = [{"g": g, "items": items} for g, items in by_grp.items()]

        EXTRA_PARKS_MU = {"Snowpark Engetal", "Snowpark Maulerhubel", "Pända Snowpark"}
        sections = {}
        raw_tracks = sorted(
            (
                t for t in (res.get("tracks") or [])
                if t.get("showInReport") or (key == "mu" and t.get("trackType") == "FUN" and (t.get("name") or "").strip() in EXTRA_PARKS_MU)
            ),
            key=lambda t: (t.get("orderInReport") or 0, t.get("name") or ""),
        )
        for t in raw_tracks:
            sec = TRACK_SEC.get(t.get("trackType"))
            name = (t.get("name") or "").strip()
            if sec and name:
                item = {"n": name, "s": STATUS_MAP.get(t.get("status"), "c")}
                if t.get("id"):
                    item["id"] = t["id"]
                if t.get("trackType") in TRACK_DIFF:
                    item["d"] = TRACK_DIFF[t["trackType"]]  # trennt z. B. blaue und schwarze Piste 31
                sections.setdefault(sec, []).append(item)

        cond = peak_snow.get("condition")
        areas[key] = {
            "stamp": res.get("lastUpdated") or data.get("lastUpdated"),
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
            "hours": _area_hours(groups),
            "info": info,
            "groups": groups,
            "sections": sections,
        }
        n_lifts = sum(len(g["items"]) for g in groups)
        log(key, "lifts", n_lifts, "sections", {sn: len(v) for sn, v in sections.items()})

    if sum(len(g["items"]) for a in areas.values() for g in a["groups"]) == 0:
        raise ValueError("keine Anlagen im Resort-JSON gefunden")
    return {"areas": areas}


# ---------------- Jungfrau Saisonzeiten (Pistenbericht) ----------------
JF_SEASON_MAP = {
    "grindelwald-wengen": "gw",
    "grindelwald-first": "fi",
    "mürren-schilthorn": "mu",
}


def parse_jf_seasons(html_text):
    """Extrahiert die offiziellen Wintersaison-Daten [von, bis] (DD.MM.YYYY) je Jungfrau-Gebiet."""
    out = {}
    for art in html_text.split('class="ski-report__resort"')[1:]:
        title = re.search(r"<h[23][^>]*>(.*?)</h[23]>", art, re.S)
        if not title:
            continue
        t_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", title.group(1))).translate(HY).strip().lower()
        key = JF_SEASON_MAP.get(t_txt)
        if not key:
            continue
        starts, ends = [], []
        for s0, s1 in re.findall(r"(\d{2}\.\d{2}\.\d{4})\s*[-–]\s*(\d{2}\.\d{2}\.\d{4})", art):
            try:
                starts.append(dt.datetime.strptime(s0, "%d.%m.%Y").date())
                ends.append(dt.datetime.strptime(s1, "%d.%m.%Y").date())
            except ValueError:
                continue
        if starts and ends:
            out[key] = [min(starts).strftime("%d.%m.%Y"), max(ends).strftime("%d.%m.%Y")]
    if not out:
        raise ValueError("keine Saisonzeiten im Jungfrau-Pistenbericht gefunden")
    log("JF seasons", out)
    return out


# ---------------- Adelboden-Lenk ----------------
AD_GRP = {
    "9": ("Gondelbahnen", "gondola"),
    "41": ("Luftseilbahnen", "cable"),
    "6": ("Sesselbahnen", "chair"),
    "7": ("Sesselbahnen", "chair"),
}


def _parse_adelboden_items(block, today=None):
    out = []
    for p in block.split('class="facilities-item ')[1:]:
        nm = re.search(r'facilities-item__title[^>]*>(.*?)</(?:span|div)>', p, re.S)
        st = re.search(r'facilities-item__state-icon\s+bg-(\w+)', p)
        ic = re.search(r'icon-facility-(\d+)', p)
        if not nm:
            continue
        name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", nm.group(1))).translate(HY).strip()
        if not name:
            continue
        code = {"success": "o", "warning": "p"}.get(st.group(1) if st else "", "c")
        item = {"n": name, "s": code}
        if today is not None:
            item.update(parse_hours(p, today))
        out.append((ic.group(1) if ic else "", item))
    return out


def _extract_ad_season(blk, today):
    """Extrahiert die aktuelle/kommende Wintersaison [von, bis] (DD.MM.YYYY) aus dem Adelboden-HTML."""
    wy = today.year if today.month >= 8 else today.year - 1
    w_start_lo, w_start_hi = dt.date(wy, 10, 15), dt.date(wy + 1, 2, 28)
    w_end_lo, w_end_hi = dt.date(wy, 12, 1), dt.date(wy + 1, 5, 31)
    starts, ends = [], []
    for s0, s1 in re.findall(r"(\d{2}\.\d{2}\.\d{4})\s*[-–]\s*(\d{2}\.\d{2}\.\d{4})", blk):
        try:
            d0 = dt.datetime.strptime(s0, "%d.%m.%Y").date()
            d1 = dt.datetime.strptime(s1, "%d.%m.%Y").date()
        except ValueError:
            continue
        if w_start_lo <= d0 <= w_start_hi and w_end_lo <= d1 <= w_end_hi and d0 <= d1:
            starts.append(d0)
            ends.append(d1)
    if not starts:
        return None
    return [min(starts).strftime("%d.%m.%Y"), max(ends).strftime("%d.%m.%Y")]


def parse_adelboden(html_text, today=None):
    """Parst das Hauptgebiet Adelboden-Lenk (tab-accordion-46) aus adelboden-lenk.ch."""
    if today is None:
        today = dt.datetime.now(ZURICH).date()

    def section_block(sec_id):
        m = re.search(
            rf'id="tab-accordion-46Collapse{sec_id}"(.*?)(?:id="tab-accordion-46Heading|id="tab-content-)',
            html_text,
            re.S,
        )
        return m.group(1) if m else ""

    lifts_blk = section_block("lifts")
    lift_rows = _parse_adelboden_items(lifts_blk, today=today)
    if not lift_rows:
        raise ValueError("keine Adelboden-Anlagen gefunden")
    by_grp = {}
    for ic, item in lift_rows:
        grp, kind = AD_GRP.get(ic, ("Skilifte", "drag"))
        entry = {**item, "k": kind}
        by_grp.setdefault(grp, []).append(entry)
    order = ["Gondelbahnen", "Luftseilbahnen", "Sesselbahnen", "Skilifte"]
    groups = [{"g": g, "items": by_grp[g]} for g in order if g in by_grp]
    n_open = sum(1 for _, it in lift_rows if it["s"] == "o")

    sections = {}
    for sec_id, label in [("slopes", "Pisten"), ("snowparks", "Parks"), ("sledgingTrails", "Schlittelwege")]:
        items = [it for _, it in _parse_adelboden_items(section_block(sec_id))]
        if items:
            sections[label] = items

    a = {
        "km": None,
        "lifts": [n_open, len(lift_rows)],
        "snow": None,
        "newsnow": None,
        "quality": None,
        "aval": None,
        "info": None,
        "hours": _area_hours(groups),
        "season": _extract_ad_season(lifts_blk, today),
        "groups": groups,
        "sections": sections,
    }
    log("ad lifts", len(lift_rows), f"({n_open} open)", "sections", {s: len(v) for s, v in sections.items()})
    return a


# ---------------- SLF Lawinenbulletin ----------------
def parse_avalanche(data):
    """Extrahiert die aktuelle Lawinenwarnstufe (1-5) je Skigebiet aus dem SLF CAAML-JSON."""
    by_reg = {}
    for b in data.get("bulletins") or []:
        levels = [AVAL_MAP.get(r.get("mainValue")) for r in (b.get("dangerRatings") or [])]
        levels = [x for x in levels if x]
        if not levels:
            continue
        lvl = max(levels)
        for reg in b.get("regions") or []:
            rid = reg.get("regionID")
            if rid:
                by_reg[rid] = max(by_reg.get(rid, 0), lvl)
    out = {k: by_reg[rid] for k, rid in SLF_REGIONS.items() if rid in by_reg}
    if not out:
        raise ValueError("keine Lawinenstufen im SLF-Bulletin")
    log("SLF avalanche", out)
    return out


def bulletin_next(data):
    """Frühester angekündigter Zeitpunkt des nächsten Bulletins (ISO) oder None."""
    ts = [b["nextUpdate"] for b in data.get("bulletins") or [] if _ts(b.get("nextUpdate"))]
    return min(ts, key=_ts) if ts else None


def bulletin_end(data):
    """Ende der Gültigkeit (ISO) der Bulletins unserer Regionen oder None."""
    ours = set(SLF_REGIONS.values())
    ts = [
        b["validTime"]["endTime"] for b in data.get("bulletins") or []
        if any(x.get("regionID") in ours for x in b.get("regions") or []) and _ts((b.get("validTime") or {}).get("endTime"))
    ]
    return max(ts, key=_ts) if ts else None


def aval_due(prev, now):
    """Bulletin neu holen: sobald das nächste angekündigt war, sonst alle 2 h (ausserordentliche Ausgaben)."""
    nxt = _ts(prev.get("next"))
    return not prev.get("levels") or not fresh(prev.get("ts"), now, hours=2) or (nxt is not None and now >= nxt)


# ---------------- SLF ----------------
def in_bboxes(lon, lat):
    return any(b[0] <= lon <= b[2] and b[1] <= lat <= b[3] for b in BBOXES)


def nearest_area(lon, lat):
    return min(CENTERS, key=lambda k: math.hypot((lon - CENTERS[k][0]) * 0.69, lat - CENTERS[k][1]))


def _fetch_station(path):
    try:
        return get(f"{SLF}/{path}").json()
    except Exception as e:
        log("slf station fail", path, e)
        return None


def _keep_missing(new, old, now):
    """Stationen, deren Abruf scheiterte, behalten bis zu 3 Tage ihren letzten Wert (mit alter Messzeit)."""
    have = {s["code"] for s in new}
    kept = [s for s in old or [] if s["code"] not in have and fresh(s.get("time"), now, days=3)]
    return sorted(new + kept, key=lambda s: -s["elev"])


def slf_auto_due(prev, now):
    """Automatische Stationen messen alle 30 min."""
    times = [s.get("time") for s in (prev.get("snow") or []) + (prev.get("wind") or [])]
    times = [t for t in times if _ts(t)]
    return not times or not fresh(max(times, key=_ts), now, minutes=35)


def slf_manual_due(prev, now):
    """Messfelder melden einmal am Morgen: ab 7 Uhr bis alle den heutigen Wert haben, längstens bis Mittag."""
    man = prev.get("manual") or []
    if not man:
        return True
    loc = now.astimezone(ZURICH)
    return 7 <= loc.hour < 12 and any(
        _ts(s.get("time")) is None or _ts(s["time"]).astimezone(ZURICH).date() < loc.date() for s in man
    )


def _merge_hn3(new, old, now):
    """Führt bis zu 3 Tage Tages-Neuschnee (hn_d) pro Station zusammen und berechnet hn3 (72 h)."""
    prev_by = {s["code"]: s.get("hn_d") or {} for s in (old or [])}
    cutoff = (now.astimezone(ZURICH).date() - dt.timedelta(days=3)).isoformat()
    for s in new:
        merged = {k: v for k, v in prev_by.get(s["code"], {}).items() if k >= cutoff and v is not None}
        for k, v in (s.get("hn_d") or {}).items():
            fv = _finite(v)
            if k >= cutoff and fv is not None:
                merged[k] = round(fv, 1)
        if merged:
            s["hn_d"] = dict(sorted(merged.items())[-3:])
            s["hn3"] = round(sum(s["hn_d"].values())) if len(s["hn_d"]) >= 2 else None
        else:
            s.pop("hn_d", None)
            s["hn3"] = None
    return new


def _in_ch(s):
    """Station mit gültiger Lage im Kartenausschnitt der Schweiz (samt Liechtenstein)."""
    lon, lat = _finite(s.get("lon")), _finite(s.get("lat"))
    return lon is not None and lat is not None and 5.9 <= lon <= 10.6 and 45.8 <= lat <= 47.9


def parse_slf(prev=None, now=None):
    """Holt nur die fälligen Stationsarten, der Rest kommt aus der bisherigen data.json."""
    prev = prev or {}
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {k: prev.get(k) or [] for k in ("snow", "wind", "manual")}
    if slf_auto_due(prev, now):
        snow, wind = parse_slf_auto()
        _merge_hn3(snow, out["snow"], now)
        out["snow"], out["wind"] = _keep_missing(snow, out["snow"], now), _keep_missing(wind, out["wind"], now)
    else:
        log("SLF auto reuse")
    if slf_manual_due(prev, now):
        man = parse_slf_manual()
        _merge_hn3(man, out["manual"], now)
        out["manual"] = _keep_missing(man, out["manual"], now)
    else:
        log("SLF manual reuse")
    return out


def parse_slf_auto():
    """Alle IMIS-Stationen mit einer einzigen Abfrage (letzte 24 h); Details nur für die eigenen Gebiete."""
    st_all = [
        s for s in get(f"{SLF}/imis/stations").json()
        if _SLF_CODE_RE.match(str(s.get("code") or "")) and s.get("code") not in SLF_SKIP and _in_ch(s) and in_bboxes(s["lon"], s["lat"])
    ]
    daily = {}
    try:
        for d in get(f"{SLF}/imis/daily-snow", params={"period_in_days": 3}).json():
            daily.setdefault(d["station_code"], []).append(d)
    except Exception as e:
        log("daily-snow fail", e)
    by_code = {}
    for m in get(f"{SLF}/imis/measurements").json():
        if isinstance(m, dict) and m.get("station_code") and m.get("measure_date"):
            by_code.setdefault(m["station_code"], []).append(m)

    snow, wind = [], []
    for s in st_all:
        ms = by_code.get(s["code"])
        if not ms:
            continue
        ms = sorted(ms, key=lambda m: m["measure_date"])
        is_snow = s["type"].startswith("SNOW")
        dd = sorted(daily.get(s["code"], []), key=lambda d: d["measure_date"])
        last = ms[-1]
        base = {
            "code": s["code"],
            "name": s["label"],
            "elev": round(s["elevation"]),
            "area": nearest_area(s["lon"], s["lat"]),
            "time": last["measure_date"],
            "ta": _finite(last.get("TA_30MIN_MEAN")),
        }
        if is_snow:
            hs = [_finite(m.get("HS")) for m in ms]
            vals = [h for h in hs if h is not None]
            hn_d = {
                str(d["measure_date"])[:10]: round(fv, 1)
                for d in dd
                if (fv := _finite(d.get("HN_1D"))) is not None and len(str(d.get("measure_date") or "")) >= 10
            }
            base.update({
                "hs": round(vals[-1]) if vals else None,
                "d24": round(vals[-1] - vals[0]) if len(vals) > 1 else None,
                "hn": _finite(dd[-1]["HN_1D"]) if dd else None,
                "hn_d": hn_d,
                "series": [None if h is None else round(h, 1) for h in hs],
            })
            snow.append(base)
        else:
            base.update({
                "vw": _finite(last.get("VW_30MIN_MEAN")),
                "vmax": _finite(last.get("VW_30MIN_MAX")),
                "dw": _finite(last.get("DW_30MIN_MEAN")),
            })
            wind.append(base)

    log("SLF snow", [(s["code"], s["hs"], s["hn"]) for s in snow])
    log("SLF wind", [(s["code"], s["vw"]) for s in wind])
    if not snow and not wind:
        raise ValueError("keine SLF-Stationsdaten")
    return snow, wind


def parse_slf_manual():
    """Messfelder der eigenen Gebiete mit Verlauf."""
    manual = []
    try:
        sp = [
            s for s in get(f"{SLF}/study-plot/stations").json()
            if _SLF_CODE_RE.match(str(s.get("code") or "")) and _in_ch(s) and in_bboxes(s["lon"], s["lat"])
        ]
        with cf.ThreadPoolExecutor(4) as ex:
            sp_res = list(ex.map(lambda s: _fetch_station(f"study-plot/station/{s['code']}/measurements"), sp))
        for s, ms in zip(sp, sp_res):
            if ms:
                ms = sorted(ms, key=lambda m: m["measure_date"])
                last = ms[-1]
                hn_d = {
                    str(m["measure_date"])[:10]: round(fv, 1)
                    for m in ms
                    if (fv := _finite(m.get("HN_1D"))) is not None and len(str(m.get("measure_date") or "")) >= 10
                }
                manual.append({
                    "code": s["code"],
                    "name": s["label"],
                    "elev": round(s["elevation"]),
                    "area": nearest_area(s["lon"], s["lat"]),
                    "time": last["measure_date"],
                    "hs": _finite(last.get("HS")),
                    "hn": _finite(last.get("HN_1D")),
                    "hn_d": hn_d,
                })
    except Exception as e:
        log("study-plot fail", e)
    log("SLF manual", [(s["code"], s["name"], s["hs"]) for s in manual])
    return manual


# ---------------- ÖV-Störungswarnung Münsingen <-> Skigebiet (transport.opendata.ch) ----------------
# Morgens Hinfahrt ab Münsingen, abends Rückfahrt nach Münsingen. Verspätungen kommen aus /v1/connections
# (Echtzeit je Teilstrecke), Ausfälle aus /v1/stationboard?showCancelled=1 der Umsteigebahnhöfe, weil
# ausgefallene Züge in /v1/connections einfach fehlen.
TRANSIT_HOME = "8507006"  # Münsingen
TRANSIT_ROUTES = {
    "gt": "8505226",  # Grindelwald Terminal
    "gf": "8507350",  # Grindelwald (Firstbahn)
    "lb": "8507384",  # Lauterbrunnen
    "ad": "8530309",  # Adelboden Oey (Sillerenbahn)
}
TRANSIT_HORIZON = 90  # Minuten ab jetzt, in denen Abfahrten am Startort geprüft werden


def transit_window(now):
    """'hin' morgens (05:45–10:35), 'rueck' abends (14:45–19:05) Schweizer Zeit, sonst None."""
    loc = now.astimezone(ZURICH)
    m = loc.hour * 60 + loc.minute
    if 345 <= m <= 635:
        return "hin"
    if 885 <= m <= 1145:
        return "rueck"
    return None


def _stop_delay(stop):
    """Verspätung in Minuten aus delay oder strikt gepaarter Prognose-Differenz (departure/arrival)."""
    best = 0
    if not isinstance(stop, dict):
        return 0
    d = stop.get("delay")
    if isinstance(d, (int, float)) and d > best:
        best = int(round(d))
    prog = stop.get("prognosis") or {}
    for k in ("departure", "arrival"):
        t1, t0 = _ts(prog.get(k)), _ts(stop.get(k))
        if t1 and t0:
            diff = int(round((t1 - t0).total_seconds() / 60.0))
            if diff > best:
                best = diff
    return best


def _sid(stop):
    return str(((stop or {}).get("station") or {}).get("id") or "")


def _sname(stop):
    return str(((stop or {}).get("station") or {}).get("name") or "")


def _line(j):
    return " ".join(x for x in (str(j.get("category") or ""), str(j.get("number") or "")) if x).strip()


def _zh_hm(t):
    return t.astimezone(ZURICH).strftime("%H:%M")


def transit_legs(data, now):
    """Fahrten (Teilstrecken mit Zug/Bus) der Verbindungen, die in den nächsten 90 min am Startort abfahren."""
    conns = data.get("connections") if isinstance(data, dict) else None
    if not isinstance(conns, list):
        raise ValueError("ungültige transport.opendata.ch-Verbindungen")
    out = []
    for c in conns:
        legs = [s for s in (c.get("sections") or []) if isinstance(s, dict) and isinstance(s.get("journey"), dict)]
        if not legs:
            continue
        dep = legs[0].get("departure") or {}
        t0 = _ts(dep.get("departure"))
        if t0 is None:
            continue
        eff = _ts((dep.get("prognosis") or {}).get("departure")) or (t0 + dt.timedelta(minutes=_stop_delay(dep)))
        # Abgefahrene Verbindungen interessieren nicht mehr, verspätete bleiben bis zur echten Abfahrt
        if eff < now - dt.timedelta(minutes=2) or t0 > now + dt.timedelta(minutes=TRANSIT_HORIZON):
            continue
        out.append(legs)
    return out


def parse_transit_route(data, now, boards):
    """Status einer Strecke: Ausfall (stationboard) schlägt Verspätung >= 10 min (connections) schlägt ok."""
    conns = transit_legs(data, now)
    worst = None
    lines = {}
    for legs in conns:
        for s in legs:
            j, dep, arr = s["journey"], s.get("departure") or {}, s.get("arrival") or {}
            t = _ts(dep.get("departure"))
            if t is None:
                continue
            ln, seg = _line(j), f"{_sname(dep)}–{_sname(arr)}"
            key = (_sid(dep), str(j.get("category") or ""), str(j.get("number") or ""), _sid(arr))
            if key not in lines or t > lines[key][0]:
                lines[key] = (t, ln, seg, str(j.get("to") or ""))
            d = max(_stop_delay(dep), _stop_delay(arr))
            if d >= 10 and (worst is None or d > worst["delay"]):
                worst = {"st": "delay", "delay": d, "line": ln, "seg": seg, "dep": _zh_hm(t)}

    # Ausfälle ab demselben Bahnhof Richtung Umsteige-/Zielhalt, geplant zwischen jetzt und der letzten
    # passenden Abfahrt unserer Verbindungen. Jede Linie zählt, die dort hält: fällt z.B. die R 62 ganz aus
    # (Bahnersatz) oder die IC 61 (Verbindung weicht auf IC 81 aus), fehlt sie in /connections.
    # Fernzüge führen im stationboard nur Hauptorte in der passList; bei gleicher Linie mit gleichem
    # Endziel wie unser Zug gilt der Ausfall darum auch ohne unseren Halt in der passList.
    canc = {}
    for (sid, cat, num, to_id), (t_last, ln, seg, jto) in lines.items():
        for e in (boards.get(sid) or []):
            if not e.get("cancelled"):
                continue
            te = _ts((e.get("stop") or {}).get("departure"))
            if te is None or te < now - dt.timedelta(minutes=2) or te > t_last + dt.timedelta(minutes=5):
                continue
            stops = {_sid(p) for p in (e.get("passList") or [])} - {""}
            same = (str(e.get("category") or "") == cat and str(e.get("number") or "") == num
                    and jto and str(e.get("to") or "") == jto)
            if not (to_id in stops or same):
                continue  # Gegenrichtung oder anderer Ast
            eln = _line(e) or ln
            canc.setdefault((te, sid, eln), (te, eln, seg))
    if canc:
        te, ln, seg = min(canc.values())
        return {"st": "cancel", "line": ln, "seg": seg, "dep": _zh_hm(te), "n": len(canc)}
    return worst or {"st": "ok"}


def _transit_board(sid):
    data = get(TRANSIT_URL, params={"id": sid, "showCancelled": 1, "limit": 60}).json()
    board = data.get("stationboard") if isinstance(data, dict) else None
    if not isinstance(board, list):
        raise ValueError("ungültiges transport.opendata.ch-Stationboard")
    return board


def parse_transit(now, prev=None):
    """Prüft alle Strecken Münsingen <-> Skigebiet in Fahrtrichtung der Tageszeit.

    Fällt eine einzelne Strecke aus, bleibt ihr letzter Stand (gleiche Richtung, < 60 min) stehen."""
    way = transit_window(now) or "hin"

    def conn(dest):
        a, b = (TRANSIT_HOME, dest) if way == "hin" else (dest, TRANSIT_HOME)
        data = get(TRANSIT_CONN_URL, params={"from": a, "to": b, "limit": 5}).json()
        # Keine Verbindung in den nächsten 90 min ist kein "alles ok" (z.B. Totalsperre) -> Fehler
        if not transit_legs(data, now):
            raise ValueError("keine Verbindung im Prüfzeitraum")
        return data

    # Nacheinander: parallele /connections-Abfragen beantwortet die API mit 429 (Too Many Requests)
    conns = {}
    for k, dest in TRANSIT_ROUTES.items():
        try:
            conns[k] = conn(dest)
        except Exception as e:
            log("transit route fail", k, repr(e))
    if not conns:
        raise ValueError("keine ÖV-Verbindung abrufbar")

    sids = {_sid(s.get("departure")) for d in conns.values() for legs in transit_legs(d, now) for s in legs} - {""}
    boards = {}
    for sid in sorted(sids):  # ebenfalls nacheinander (429)
        try:
            boards[sid] = _transit_board(sid)
        except Exception as e:
            log("transit board fail", sid, repr(e))

    routes = {k: parse_transit_route(d, now, boards) for k, d in conns.items()}
    prev = prev or {}
    if prev.get("dir") == way and fresh(prev.get("ts"), now, minutes=60):
        for k, r in (prev.get("routes") or {}).items():
            if k in TRANSIT_ROUTES and k not in routes and isinstance(r, dict):
                routes[k] = r
    log("transit", way, len(sids), "boards", routes)
    # ts bleibt der echte Abrufzeitpunkt; übernommene Altstände sind höchstens 60 min alt
    return {"active": True, "dir": way, "ts": now.isoformat(timespec="seconds"), "routes": routes,
            "ok": len(conns) == len(TRANSIT_ROUTES) and len(boards) == len(sids)}


# ---------------- Offizielle Wetterwarnungen (MeteoSwiss via MeteoAlarm CAP JSON) ----------------
def _point_in_poly(lon, lat, poly):
    """Strahltest (Ray-Casting) für (lon, lat) in Polygon [(lon, lat), ...]."""
    inside = False
    n = len(poly)
    if n < 3:
        return False
    x0, y0 = poly[-1]
    for x1, y1 in poly:
        if (y1 > lat) != (y0 > lat) and lon < (x0 - x1) * (lat - y1) / (y0 - y1 + 1e-15) + x1:
            inside = not inside
        x0, y0 = x1, y1
    return inside


def _cap_poly(s):
    """Parst ein CAP-Polygon ('lat,lon lat,lon ...') als Liste von (lon, lat)."""
    pts = []
    for tok in str(s or "").split():
        parts = tok.split(",")
        if len(parts) == 2:
            try:
                pts.append((float(parts[1]), float(parts[0])))
            except ValueError:
                pass
    return pts


def _cap_param(info, name):
    for p in info.get("parameter") or []:
        if p.get("valueName") == name:
            return str(p.get("value") or "")
    return ""


def warnings_due(prev, now):
    return not prev or not fresh(prev.get("ts"), now, minutes=30)


def parse_warnings(data, now):
    """Filtert aktive MeteoSwiss-Wetterwarnungen (Stufe >= 2, ohne Lawinen) auf unsere 4 Skigebiete."""
    items = data.get("warnings") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("ungültiger MeteoAlarm-Feed")
    areas = {k: [] for k in CENTERS}
    seen = {k: {} for k in CENTERS}
    horizon = now + dt.timedelta(hours=24)

    for entry in items:
        al = entry.get("alert") or {}
        if al.get("status") != "Actual" or al.get("msgType") == "Cancel":
            continue
        infos = al.get("info") or []
        if not infos:
            continue
        info = (
            next((x for x in infos if str(x.get("language") or "").lower().startswith("de")), None)
            or next((x for x in infos if str(x.get("language") or "").lower().startswith("en")), None)
            or infos[0]
        )
        exp = _ts(info.get("expires"))
        ons = _ts(info.get("onset")) or _ts(info.get("effective")) or _ts(al.get("sent"))
        if exp is None or exp <= now or (ons is not None and ons > horizon):
            continue

        lvl_s = _cap_param(info, "awareness_level").split(";")[0].strip()
        typ_s = _cap_param(info, "awareness_type").split(";")[0].strip()
        try:
            lvl = int(lvl_s)
        except ValueError:
            continue
        if lvl < 2 or typ_s == "9":  # Lawinen kommen präziser direkt vom SLF-Bulletin
            continue
        kind = WARN_TYPES.get(typ_s, "weather")
        head = (info.get("headline") or info.get("event") or "").strip()
        if not head:
            continue

        polys = []
        for ar in info.get("area") or []:
            ceil_raw = ar.get("ceiling")
            try:
                ceil = float(ceil_raw) if ceil_raw is not None and ceil_raw != "" else None
            except (TypeError, ValueError):
                ceil = None
            if ceil is not None and math.isfinite(ceil) and 0 < ceil < WARN_MIN_CEIL:
                continue
            raw_polys = ar.get("polygon") or []
            if isinstance(raw_polys, str):
                raw_polys = [raw_polys]
            for ps in raw_polys:
                poly = _cap_poly(ps)
                if len(poly) >= 3:
                    polys.append(poly)
        if not polys:
            continue

        ons_iso = ons.isoformat(timespec="seconds") if ons else None
        exp_iso = exp.isoformat(timespec="seconds")
        for ak, (lon, lat) in CENTERS.items():
            if any(_point_in_poly(lon, lat, poly) for poly in polys):
                sig = (kind, lvl, head)
                existing = seen[ak].get(sig)
                if existing is not None:
                    if ons and (existing["from"] is None or (_ts(existing["from"]) and ons < _ts(existing["from"]))):
                        existing["from"] = ons_iso
                    if _ts(existing["to"]) and exp > _ts(existing["to"]):
                        existing["to"] = exp_iso
                    continue
                rec = {
                    "lvl": lvl,
                    "t": kind,
                    "h": head,
                    "from": ons_iso,
                    "to": exp_iso,
                }
                seen[ak][sig] = rec
                areas[ak].append(rec)

    for ak in areas:
        areas[ak].sort(key=lambda w: (-w["lvl"], w["t"]))
    out = {k: v for k, v in areas.items() if v}
    log("warnings", {k: [(w["lvl"], w["t"]) for w in v] for k, v in out.items()})
    return {"ts": now.isoformat(timespec="seconds"), "areas": out}


def _wgs_to_lv95(lon, lat):
    """Approximative Umrechnung WGS84 -> Schweizer LV95 (EPSG:2056, Genauigkeit < 1 m)."""
    phi = (lat * 3600.0 - 169028.66) / 10000.0
    lam = (lon * 3600.0 - 26782.5) / 10000.0
    e = (
        2600072.37
        + 211455.93 * lam
        - 10938.51 * lam * phi
        - 0.36 * lam * phi * phi
        - 44.54 * lam * lam * lam
    )
    n = (
        1200147.07
        + 308807.95 * phi
        + 3745.25 * lam * lam
        + 76.63 * phi * phi
        - 194.56 * lam * lam * phi
        + 119.79 * phi * phi * phi
    )
    return e, n


def _contour_rings(pad, pw, ph, cells, t):
    """Marching Squares: geschlossene Konturringe um alle Gitterpunkte >= t.

    pad ist ein mit 0 umrandetes Gitter (pw x ph), Punkt (i, j) liegt bei (i - 0.5, j - 0.5) km im Ausschnitt
    (x nach Osten, y nach Süden). Ringe laufen so, dass das Innere rechts liegt: Aussenringe haben dadurch
    positive, Löcher negative Fläche. Sattelzellen entscheidet der Mittelwert der vier Ecken.
    """
    nxt, pts = {}, {}

    def edge(i0, j0, i1, j1, v0, v1, eid):
        if eid not in pts:
            f = (t - v0) / (v1 - v0)
            pts[eid] = (i0 - 0.5 + (i1 - i0) * f, j0 - 0.5 + (j1 - j0) * f)
        return eid

    for i, j, mn, mx in cells:
        if mx < t or mn >= t:
            continue
        o = j * pw + i
        a, b, c, d = pad[o], pad[o + 1], pad[o + pw + 1], pad[o + pw]
        ins = (a >= t, b >= t, c >= t, d >= t)
        # Kanten im Uhrzeigersinn (y nach unten): oben a->b, rechts b->c, unten c->d, links d->a
        cand = (
            (ins[0], ins[1], lambda: edge(i, j, i + 1, j, a, b, o * 2)),
            (ins[1], ins[2], lambda: edge(i + 1, j, i + 1, j + 1, b, c, (o + 1) * 2 + 1)),
            (ins[2], ins[3], lambda: edge(i, j + 1, i + 1, j + 1, d, c, (o + pw) * 2)),
            (ins[3], ins[0], lambda: edge(i, j, i, j + 1, a, d, o * 2 + 1)),
        )
        cross = [(p, mk()) for p, q, mk in cand if p != q]  # p True: Kante verlässt das Innere
        n = len(cross)
        joined = n == 4 and (a + b + c + d) / 4.0 >= t
        for k, (out, eid) in enumerate(cross):
            if out:
                # Ausgang -> Eingang: getrennte Sattel isolieren die inneren Ecken, verbundene die äusseren
                nxt[eid] = cross[(k + 1) % n][1] if joined else cross[(k - 1) % n][1]
    rings = []
    while nxt:
        start, eid = next(iter(nxt.items()))
        ring = [pts[start]]
        del nxt[start]
        while eid != start:
            ring.append(pts[eid])
            eid = nxt.pop(eid)
        rings.append(ring)
    return rings


def _ring_area(r):
    return sum(r[k - 1][0] * r[k][1] - r[k][0] * r[k - 1][1] for k in range(len(r))) / 2.0


def _simplify_ring(r, tol=RADAR_SIMPLIFY):
    """Douglas-Peucker auf einem geschlossenen Ring (Anker: erster Punkt und der am weitesten entfernte)."""
    n = len(r)
    if n < 6:
        return r
    x0, y0 = r[0]
    far = max(range(n), key=lambda k: (r[k][0] - x0) ** 2 + (r[k][1] - y0) ** 2)
    keep = {0, far}
    stack = [(0, far), (far, n)]
    tol2 = tol * tol
    while stack:
        s, e = stack.pop()
        if e - s < 2:
            continue
        (ax, ay), (bx, by) = r[s], r[e % n]
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy or 1e-12
        best, bk = -1.0, -1
        for k in range(s + 1, e):
            px, py = r[k]
            cr = (px - ax) * dy - (py - ay) * dx
            d2 = cr * cr / ll
            if d2 > best:
                best, bk = d2, k
        if best > tol2:
            keep.add(bk)
            stack += [(s, bk), (bk, e)]
    return [r[k] for k in sorted(keep)]


def _in_ring(x, y, r):
    inside = False
    for k in range(len(r)):
        (x1, y1), (x2, y2) = r[k - 1], r[k]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _encode_ring(r):
    """Ring -> flache Ganzzahlen in 0.1 km: erster Punkt absolut, danach Differenzen (ohne Schlusspunkt)."""
    out, px, py = [], 0, 0
    for x, y in r:
        qx, qy = int(round(x * 10)), int(round(y * 10))
        if out and qx == px and qy == py:
            continue
        out += [qx - px, qy - py]
        px, py = qx, qy
    return out if len(out) >= 6 else None


def _decode_ring(e):
    pts, x, y = [], 0, 0
    for i in range(0, len(e), 2):
        x, y = x + e[i], y + e[i + 1]
        pts.append((x, y))
    return pts


def _encoded_area(e):
    return _ring_area(_decode_ring(e))


def _reverse_encoded(e):
    """Kodierten Ring (siehe _encode_ring) in umgekehrter Richtung, mit exakt denselben Punkten."""
    pts = _decode_ring(e)[::-1]
    out, px, py = [], 0, 0
    for x, y in pts:
        out += [x - px, y - py]
        px, py = x, y
    return out


def _radar_contours(vals, w, h):
    """Exakte Konturen je MeteoSwiss-Schwelle samt Zuordnung der Löcher, unabhängig von der späteren Vereinfachung.

    Ergebnis: (levels, bands) oder None wenn trocken. levels[k] = [(ring, fläche), ...] für Schwelle k.
    bands[k] = (aussen, löcher) für Klasse k+1 = Fläche >= Schwelle k ohne Fläche >= Schwelle k+1; Einträge sind
    (stufe, index) in levels, Ringe der Stufe k+1 gehören umgekehrt dazu. löcher = [((stufe, index), aussen_index)].
    Löcher werden auf den exakten Ringen zugeordnet, weil die Konturen mehrerer Klassen an steilen Kanten nur Meter
    auseinanderliegen.
    """
    # Minimal tiefere Schwelle (RADAR_EPS), damit Werte auf der Schwelle einen kleinen, aber echten Ring bekommen.
    # Auch die Zellauswahl braucht sie, sonst fehlen Zellen knapp darunter (z. B. 0.19999999) und Ringe bleiben offen.
    eps = RADAR_EPS
    pw, ph = w + 2, h + 2
    pad = [0.0] * (pw * ph)
    for y in range(h):
        row = vals[y * w:(y + 1) * w]
        o = (y + 1) * pw + 1
        pad[o:o + w] = [v if math.isfinite(v) else 0.0 for v in row]
    cells = []
    for j in range(ph - 1):
        o = j * pw
        for i in range(pw - 1):
            a, b, c, d = pad[o + i], pad[o + i + 1], pad[o + pw + i + 1], pad[o + pw + i]
            mx = max(a, b, c, d)
            if mx >= RADAR_THRESH[0] - eps:
                cells.append((i, j, min(a, b, c, d), mx))
    if not cells:
        return None
    levels = []
    for t in RADAR_THRESH:
        lv = []
        for r in _contour_rings(pad, pw, ph, cells, t - eps):
            a = _ring_area(r) if len(r) >= 3 else 0.0
            if a:
                lv.append((r, a))
        levels.append(lv)
    bands, cell = [], 8.0  # km je Feld des groben Suchgitters
    for k in range(len(levels)):
        members = [(k, i) for i in range(len(levels[k]))] + [(k + 1, i) for i in range(len(levels[k + 1]) if k + 1 < len(levels) else 0)]
        outers, holes = [], []
        for ref in members:
            a = levels[ref[0]][ref[1]][1] * (1 if ref[0] == k else -1)
            (outers if a > 0 else holes).append((abs(a), ref))
        outers.sort()
        grid = {}
        for n, (_, (lv, i)) in enumerate(outers):
            r = levels[lv][i][0]
            xs, ys = [p[0] for p in r], [p[1] for p in r]
            for gy in range(int(min(ys) // cell), int(max(ys) // cell) + 1):
                for gx in range(int(min(xs) // cell), int(max(xs) // cell) + 1):
                    grid.setdefault((gx, gy), []).append(n)
        pairs = []
        for _, ref in holes:
            x, y = levels[ref[0]][ref[1]][0][0]
            for n in grid.get((int(x // cell), int(y // cell)), ()):  # kleinste umschliessende Aussenfläche zuerst
                lv, i = outers[n][1]
                if _in_ring(x, y, levels[lv][i][0]):
                    pairs.append((ref, n))
                    break
        bands.append(([ref for _, ref in outers], pairs))
    return levels, bands


def _radar_bands(contours, tol=RADAR_SIMPLIFY):
    """Klassenflächen aus _radar_contours, vereinfacht mit tol (km).

    Jede Kontur wird genau einmal vereinfacht und kodiert: als Rand der Klasse darüber und umgekehrt als Loch der
    Klasse darunter ist sie so dieselbe Linie. Weil benachbarte Konturen einzeln vereinfacht werden, können sie
    sich um höchstens etwa tol schneiden; grössere Spalten oder Überlappungen gibt es nicht.
    """
    if not contours:
        return []
    levels, bands = contours
    enc = []
    for lv in levels:
        row = []
        for r, a in lv:
            e = _encode_ring(_simplify_ring(r, tol))
            if not (e and _encoded_area(e) * a > 0):
                # Zu klein für 0.1 km: Regenflächen bleiben als kleine Raute sichtbar (Gewitterkerne!), trockene Löcher
                # und gerundete Splitter mit Richtungswechsel fallen weg
                e = _radar_dot(r) if a > 0 else None
            row.append(e)
        enc.append(row)
    ring = lambda k, ref: enc[ref[0]][ref[1]] if ref[0] == k else (enc[ref[0]][ref[1]] and _reverse_encoded(enc[ref[0]][ref[1]]))
    out = []
    for k, (outers, pairs) in enumerate(bands):
        polys = [[ring(k, ref)] for ref in outers]
        for ref, n in pairs:
            if polys[n][0]:
                e = ring(k, ref)
                if e:
                    polys[n].append(e)
        polys = [p for p in polys if p[0]]
        if polys:
            out.append([k + 1] + polys)
    return out


def _radar_dot(r, d=0.3):
    """Kleinste sichtbare Fläche um einen zu kleinen Ring: Raute mit 0.6 km Durchmesser, Aussenring-Richtung."""
    cx, cy = sum(p[0] for p in r) / len(r), sum(p[1] for p in r) / len(r)
    return _encode_ring([(cx, cy - d), (cx + d, cy), (cx, cy + d), (cx - d, cy)])


def radar_shapes(vals, w, h, tol=RADAR_SIMPLIFY):
    """Zeichnet das Gitter (w x h, Zeile 0 = Norden, mm/h) als Flächen je MeteoSwiss-Klasse nach.

    Ergebnis: [[klasse, polygon, ...], ...] mit polygon = [aussenring, loch, ...] (siehe _encode_ring).
    Die Klassen überlappen sich nicht: Klasse k ist die Fläche >= THRESH[k-1] ohne die Fläche >= THRESH[k].
    """
    return _radar_bands(_radar_contours(vals, w, h), tol)


def _radar_coarse(vals, w, h, f):
    """Gitter auf f x f km zusammengefasst (Maximum je Block, ungültige Werte gelten als trocken)."""
    if f == 1:
        return vals, w, h
    w2, h2 = -(-w // f), -(-h // f)
    out = [0.0] * (w2 * h2)
    for y in range(h):
        o, r = (y // f) * w2, y * w
        for x in range(w):
            v = vals[r + x]
            if math.isfinite(v) and v > out[o + x // f]:
                out[o + x // f] = v
    return out, w2, h2


def _radar_crossings(vals, w, h):
    """Anzahl Konturschnitte zwischen Nachbarzellen über alle Klassen (Mass für Grösse und Rechenzeit)."""
    b = [bisect.bisect_right(RADAR_THRESH, v) if math.isfinite(v) else 0 for v in vals]
    n = 0
    for y in range(h):
        r = y * w
        n += sum(abs(b[r + x] - b[r + x + 1]) for x in range(w - 1))
        if y < h - 1:
            n += sum(abs(b[r + x] - b[r + w + x]) for x in range(w))
    return n


def radar_frame_shapes(vals, w, h):
    """radar_shapes mit höchstens RADAR_MAX_BYTES: erst fein, dann stärker vereinfacht, dann auf gröberem Raster."""
    size = lambda v: len(json.dumps(v, separators=(",", ":")))
    for f in RADAR_GRIDS:
        g, gw, gh = _radar_coarse(vals, w, h, f)
        if f < RADAR_GRIDS[-1] and _radar_crossings(g, gw, gh) > RADAR_MAX_CROSSINGS:
            continue
        c = _radar_contours(g, gw, gh)
        if c and f > 1:  # Koordinaten in km: Zellmitte X+0.5 des groben Rasters liegt bei f*(X+0.5)
            c = ([[([(x * f, y * f) for x, y in r], a * f * f) for r, a in lv] for lv in c[0]], c[1])
        for k in (1, 2, 3.3):  # nur vereinfachen, nie Flecken weglassen: kleine starke Zellen sind die wichtigsten
            v = _radar_bands(c, k * RADAR_SIMPLIFY * f)
            if size(v) <= RADAR_MAX_BYTES:
                return v
    log("radar frame über RADAR_MAX_BYTES auch auf", RADAR_GRIDS[-1], "km")
    return []


def radar_fallback(prev_rad):
    """Letzter Radarstand bei Fehler (ok: False), nur Frames im aktuellen Format (frühere Versionen hatten PNGs)."""
    keep = [f for f in (prev_rad.get("frames") or []) if isinstance(f, dict) and "t" in f and valid_shapes(f.get("v"))]
    return {**prev_rad, "frames": keep, "ok": False} if keep else None


def valid_shapes(v):
    """Prüft das Flächenformat aus radar_shapes (für wiederverwendete Frames aus prev.json)."""
    if not isinstance(v, list):
        return False
    for cls in v:
        if not (isinstance(cls, list) and len(cls) >= 2 and type(cls[0]) is int and 1 <= cls[0] <= len(RADAR_THRESH)):
            return False
        for poly in cls[1:]:
            if not (isinstance(poly, list) and poly):
                return False
            for ring in poly:
                if not (isinstance(ring, list) and len(ring) >= 6 and len(ring) % 2 == 0 and all(type(n) is int for n in ring)):
                    return False
    return True


# ---------------- Schneehöhenkarte (SLF-Modell, 1-km-Flächen von MeteoSchweiz) ----------------
def snowmap_season(now):
    """Das SLF veröffentlicht die Karte vom 1. November bis 30. Juni."""
    return not 7 <= now.astimezone(ZURICH).month <= 10


def snowmap_due(state, now):
    """Einmal täglich: ab 7 Uhr höchstens alle 30 min nachsehen, bis die Karte von heute da ist."""
    if fresh(state.get("ts"), now, minutes=28):
        return False
    t = _ts(state.get("t"))
    if t is None:
        return True
    loc = now.astimezone(ZURICH)
    return loc.hour >= 7 and t.astimezone(ZURICH).date() < loc.date()


def _snowmap_ring(r, c):
    """Kontur (Startzelle i/j in halben Zellen, Schritte d als Buchstaben um «M», Lage o auf der Zellkante in
    Zehnteln) -> Ring wie _encode_ring: 0.1 km ab E 2480 / N 1300 km."""
    i, j, o, d = r["i"], r["j"], r["o"], r["d"]
    if type(i) is not int or type(j) is not int or not re.fullmatch(r"[0-9]+", o) or not re.fullmatch(r"[K-O]*", d) or len(d) != 2 * len(o) - 2:
        raise ValueError("Schneekarte: unbekanntes Konturformat")
    x0, y0 = round((c["x_min"] - 480) * 10), round((300 - c["y_min"]) * 10)
    i0, j0, out, px, py = i, j, [], 0, 0
    for n, digit in enumerate(o):
        if n:
            i += ord(d[2 * n - 2]) - 77
            j += ord(d[2 * n - 1]) - 77
        if (i + j) % 2 != 1 or not (0 <= i <= 2 * c["x_count"] and 0 <= j <= 2 * c["y_count"]):
            raise ValueError("Schneekarte: Punkt nicht auf einer Zellkante")
        x = x0 + (5 * i if i % 2 == 0 else 5 * (i - 1) + int(digit))
        y = y0 - (5 * j if j % 2 == 0 else 5 * (j - 1) + int(digit))
        if out and (x, y) == (px, py):
            continue
        out += [x - px, y - py]
        px, py = x, y
    if abs(i - i0) > 2 or abs(j - j0) > 2:
        raise ValueError("Schneekarte: Kontur nicht geschlossen")
    return out if len(out) >= 6 else None


def snowmap_shapes(data, legend):
    """Flächen je Tiefenklasse im Format von radar_shapes; Farben werden über die mitgelieferte Legende zugeordnet."""
    if data["coords"].get("system") != "LV95":
        raise ValueError("Schneekarte: unbekanntes Koordinatensystem")
    cls = {str(x["color"]).lstrip("#").lower(): SNOWMAP_MIN.index(x["min"]) + 1 for x in legend}
    if len(cls) != len(SNOWMAP_MIN):
        raise ValueError("Schneekarte: Legende geändert")
    cls["ffffff"] = SNOWMAP_NONE
    by = {}
    for a in data["areas"]:
        color = str(a["color"]).lower()
        if color == "333e48":  # Hintergrundfarbe der Website (Ausland)
            continue
        if color not in cls:
            raise ValueError("Schneekarte: unbekannte Farbe " + color)
        for shape in a["shapes"]:
            rings = [_snowmap_ring(r, data["coords"]) for r in shape]
            if rings and rings[0]:
                by.setdefault(cls[color], []).append([r for r in rings if r])
    if not any(k != SNOWMAP_NONE for k in by):
        raise ValueError("Schneekarte: keine Flächen")
    return [[k, *by[k]] for k in sorted(by)]


def parse_snowmap(old_ver=None):
    """Neuste Karte als (Version, Zeitpunkt, Flächen); None, wenn die Version schon bekannt ist."""
    ver = get(f"{SNOWMAP_URL}/versions.json").json()[SNOWMAP_KEY]
    if not re.fullmatch(r"\d{8}_\d{4}", ver):
        raise ValueError("Schneekarte: ungültige Version")
    if ver == old_ver:
        return None
    meta = get(f"{SNOWMAP_URL}/{SNOWMAP_KEY}/version__{ver}/de/animation.json").json()
    pic = meta["map_images"][-1]["pictures"][-1]
    m = re.fullmatch(r"/product/output(/snow/image/heights/version__\d{8}_\d{4}/snow-height_\d{8}_\d{4}\.json)", pic["url"])
    if not m:
        raise ValueError("Schneekarte: ungültige Adresse")
    t = dt.datetime.fromtimestamp(pic["timestamp"], dt.timezone.utc).isoformat(timespec="seconds")
    return ver, t, snowmap_shapes(get(SNOWMAP_URL + m[1]).json(), meta["legend"])


def update_snowmap(prev, prev_file, now):
    """Liefert (Angaben für data.json, Inhalt von snow.json oder None). Bei Fehlern bleibt die letzte Karte bis 3 Tage."""
    if not snowmap_season(now):
        return {"off": True}, None
    state, file = {}, None
    if isinstance(prev_file, dict) and prev.get("t") and prev_file.get("t") == prev["t"] and valid_shapes(prev_file.get("v")) and fresh(prev["t"], now, days=3):
        state, file = dict(prev), {"t": prev["t"], "v": prev_file["v"]}
    if snowmap_due(state, now):
        state["ts"] = now.isoformat(timespec="seconds")
        try:
            got = parse_snowmap(state.get("ver"))
            if got and fresh(got[1], now, days=3):
                state["ver"], state["t"] = got[0], got[1]
                file = {"t": got[1], "v": got[2]}
                log("snowmap", got[0], [(c[0], len(c) - 1) for c in got[2]])
        except Exception as e:
            log("SNOWMAP FAIL", repr(e))
    return state, file


def _extract_rzc_grid(h5_bytes):
    """Entpackt das 710x640 float64-Niederschlagsgitter (mm/h) begrenzt aus einer MeteoSwiss-rzc-HDF5-Datei."""
    w, h, _, _ = RADAR_CCS4
    need = w * h * 8
    mv = memoryview(h5_bytes)
    pos, tries, limit = 0, 0, len(h5_bytes) - 2
    while pos < limit and tries < 64:
        i = h5_bytes.find(b"\x78", pos, limit)
        if i < 0:
            break
        pos = i + 1
        b1 = h5_bytes[i + 1]
        if b1 not in (0x01, 0x5E, 0x9C, 0xDA) or ((0x78 << 8) + b1) % 31 != 0:
            continue
        tries += 1
        try:
            dec = zlib.decompressobj()
            raw = dec.decompress(mv[i:], need + 1)
        except zlib.error:
            continue
        if len(raw) == need and dec.eof:
            return struct.unpack(f">{w * h}d", raw)
    raise ValueError("kein 710x640 MeteoSwiss-Radargitter in HDF5 gefunden")


def decode_rzc_frame(h5_bytes, ts):
    """Zeichnet einen 1-km-MeteoSwiss-Radarframe (LV95-Ausschnitt Schweiz) als Klassenflächen nach + Werte je Gebiet."""
    vals = _extract_rzc_grid(h5_bytes)
    gw, _, e0, n1 = RADAR_CCS4
    c0, r0, cw, ch = RADAR_CROP
    crop = []
    for y in range(ch):
        src_off = (r0 + y) * gw + c0
        crop += vals[src_off:src_off + cw]
    at = {}
    for k, (lon, lat) in CENTERS.items():
        e, n = _wgs_to_lv95(lon, lat)
        rc = int(round((e - e0) / 1000.0))
        rr = int(round((n1 - n) / 1000.0))
        best = 0.0
        for dy in range(-5, 6):
            r = rr + dy
            if 0 <= r < RADAR_CCS4[1]:
                base = r * gw
                for dx in range(-5, 6):
                    c = rc + dx
                    if 0 <= c < gw:
                        v = vals[base + c]
                        if math.isfinite(v) and v > best:
                            best = v
        at[k] = round(best, 1)
    return {"t": int(ts), "fc": False, "v": radar_frame_shapes(crop, cw, ch), "at": at}


def build_forecast_radar_frame(ts, wet_pts, temps):
    """Zeichnet einen stündlichen MeteoSwiss-Prognoseframe auf das 360x230 LV95-Gitter (Schnee nur je Gebiet)."""
    _, _, cw, ch = RADAR_CROP
    grid_v = [0.0] * (cw * ch)
    grid_s = bytearray(cw * ch)
    for key, x, y, v in wet_pts:
        is_snow = 1 if (temps.get(key) is not None and temps[key] <= 1.0) else 0
        for dx, dy, wt in RADAR_DISK:
            nx, ny = x + dx, y + dy
            if 0 <= nx < cw and 0 <= ny < ch:
                val = v * wt
                off = ny * cw + nx
                if val > grid_v[off]:
                    grid_v[off] = val
                    grid_s[off] = is_snow
    at, at_s = {}, {}
    for k, (lon, lat) in CENTERS.items():
        e, n = _wgs_to_lv95(lon, lat)
        cx = int(round((e - 2480000) / 1000.0))
        cy = int(round((1300000 - n) / 1000.0))
        best, sn = 0.0, False
        for dy in range(-5, 6):
            ny = cy + dy
            if 0 <= ny < ch:
                row_off = ny * cw
                for dx in range(-5, 6):
                    nx = cx + dx
                    if 0 <= nx < cw:
                        val = grid_v[row_off + nx]
                        if val > best:
                            best = val
                            sn = bool(grid_s[row_off + nx])
        at[k] = round(best, 1)
        if best >= RADAR_THRESH[0] - RADAR_EPS and sn:
            at_s[k] = 1
    out = {"t": int(ts), "fc": True, "v": radar_frame_shapes(grid_v, cw, ch), "at": at}
    if at_s:
        out["sn"] = at_s
    return out


def parse_radar_forecast(run, start_utc, hours_ahead=12):
    """Erstellt stündliche Niederschlags-Prognoseframes (+1..+12 h) aus MeteoSwiss rre150h0 + tre200h0."""
    meta = {}
    for line in get(RADAR_META_POINTS).text.splitlines()[1:]:
        f = line.split(";")
        if len(f) >= 12 and f[10] and f[11]:
            e, n = _parse_finite(f[10]), _parse_finite(f[11])
            if 2475000 <= e <= 2845000 and 1065000 <= n <= 1305000:
                meta[(f[0].encode(), f[1].encode())] = (
                    int(round((e - 2480000) / 1000.0)),
                    int(round((1300000 - n) / 1000.0)),
                )
    if not meta:
        raise ValueError("keine MeteoSwiss-Punkte in meta_point.csv")
    base_h = start_utc.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
    slots = [base_h + dt.timedelta(hours=h) for h in range(hours_ahead)]
    want = {s.strftime("%Y%m%d%H%M").encode(): int(s.timestamp()) for s in slots}
    max_want = max(want)
    by_ts = {int(s.timestamp()): [] for s in slots}
    need_temp = set()
    with SESSION.get(ms_url(run, "rre150h0"), timeout=60, stream=True) as r:
        r.raise_for_status()
        _check_https(r)
        lines = r.iter_lines(chunk_size=1 << 20)
        next(lines, None)
        by_time, first, seen_b = None, None, 0
        for line in lines:
            seen_b += len(line) + 1
            if seen_b > MAX_CSV_BYTES:
                raise ValueError("rre150h0 stream too large")
            f = line.split(b";")
            if len(f) != 4:
                continue
            if by_time is None:
                if first is None:
                    first = f[0]
                else:
                    by_time = f[0] != first
            if by_time and f[2] > max_want:
                break
            if f[2] in want and f[3] and f[3] != b"0.0":
                xy = meta.get((f[0], f[1]))
                if xy is not None:
                    v = _parse_finite(f[3])
                    if v >= RADAR_THRESH[0]:
                        ts = want[f[2]]
                        key = (ts, f[0], f[1])
                        by_ts[ts].append((key, xy[0], xy[1], v))
                        need_temp.add(key)
    temps = {}
    if need_temp:
        with SESSION.get(ms_url(run, "tre200h0"), timeout=60, stream=True) as r:
            r.raise_for_status()
            _check_https(r)
            lines = r.iter_lines(chunk_size=1 << 20)
            next(lines, None)
            by_time, first, seen_b = None, None, 0
            for line in lines:
                seen_b += len(line) + 1
                if seen_b > MAX_CSV_BYTES:
                    raise ValueError("tre200h0 stream too large")
                f = line.split(b";")
                if len(f) != 4:
                    continue
                if by_time is None:
                    if first is None:
                        first = f[0]
                    else:
                        by_time = f[0] != first
                if by_time and f[2] > max_want:
                    break
                if f[2] in want and f[3]:
                    key = (want[f[2]], f[0], f[1])
                    if key in need_temp:
                        temps[key] = _parse_finite(f[3])
    frames = [build_forecast_radar_frame(int(s.timestamp()), by_ts[int(s.timestamp())], temps) for s in slots]
    log("radar forecast frames", len(frames), "wet_pts", len(need_temp))
    return frames


def _rzc_ts(name):
    m = re.match(r"^rzc(\d{2})(\d{3})(\d{2})(\d{2})vl\.001\.h5$", name)
    if not m:
        return None
    yy, doy, hh, mm = map(int, m.groups())
    t = dt.datetime(2000 + yy, 1, 1, hh, mm, tzinfo=dt.timezone.utc) + dt.timedelta(days=doy - 1)
    return int(t.timestamp())


def parse_radar(now, prev_frames=None):
    """Lädt die letzten 2 Std. (10-min-Schritte) des offiziellen 1-km-MeteoSwiss-Radars (PRECIP/rzc)."""
    days = [now.strftime("%Y%m%d")]
    if now.hour < 3:
        days.insert(0, (now - dt.timedelta(days=1)).strftime("%Y%m%d"))
    cand = []
    for d in days:
        try:
            r = get(f"{RADAR_STAC}/{d}-ch").json()
        except Exception as e:
            log("radar stac fail", d, e)
            continue
        for name, asset in (r.get("assets") or {}).items():
            ts = _rzc_ts(name)
            href = asset.get("href")
            if ts and _valid_geo_href(href):
                cand.append((ts, href))
    if not cand:
        raise ValueError("keine MeteoSwiss-Radar-Dateien gefunden")
    cand.sort()
    # Letzte 2 Stunden auf vollen 10 Minuten (13 Frames): fixes Raster, damit fertige Frames wiederverwendet werden
    latest_ts = cand[-1][0]
    pick = [x for x in cand if x[0] >= latest_ts - 7200 and x[0] % 600 == 0]
    if len(pick) < 2:
        pick = cand[-13:]
    cached = {
        f["t"]: f
        for f in (prev_frames or [])
        if isinstance(f, dict)
        and not f.get("fc")
        and "t" in f
        and "at" in f
        and valid_shapes(f.get("v"))
    }

    def fetch_one(item):
        ts, href = item
        if ts in cached:
            return cached[ts]
        return decode_rzc_frame(get(href).content, ts)

    with cf.ThreadPoolExecutor(6) as ex:
        frames = list(ex.map(fetch_one, pick[-13:]))
    log("radar meteoswiss 1km frames", len(frames), "reused", sum(1 for ts, _ in pick[-13:] if ts in cached))
    return {"src": "MeteoSwiss", "frames": frames}


# ---------------- MeteoSwiss ----------------
def ms_url(run, p):
    return f"{MS}/{run[:8]}-ch/vnut12.lssw.{run}.{p}.csv"


def ms_latest_run(now):
    """Neuester stündlicher Lauf, für den schon alle benötigten Dateien da sind."""
    def ok(url):
        for i in range(2):
            try:
                return SESSION.head(url, timeout=20).status_code == 200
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
        _check_https(r)
        if r.status_code != 206:
            raise RuntimeError(f"range status {r.status_code}")
        if len(r.content) > MAX_HTTP_BYTES:
            raise ValueError("range response too large")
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
    sess = SESSION
    size = int(sess.head(url, timeout=20).headers["content-length"])
    n, W, MAXW = 150, 100, 6000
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
                    out[(pid, str(h))] = _parse_finite(x[3])
    return out


def ms_rows(p, run, pids, lo, hi, targets=None):
    """Streaming-Fallback für MeteoSwiss-CSVs."""
    ids, lo_b, hi_b = {str(x).encode() for x in pids}, lo.encode(), hi.encode()
    for i in range(3):
        out = {}
        try:
            with SESSION.get(ms_url(run, p), timeout=60, stream=True) as r:
                r.raise_for_status()
                _check_https(r)
                lines = r.iter_lines(chunk_size=1 << 20)
                head = next(lines).decode("latin-1").split(";")
                ip, idt, iv = head.index("point_id"), head.index("Date"), len(head) - 1
                ipt = head.index("point_type_id") if "point_type_id" in head else None
                by_time, first, seen_b = None, None, 0
                for line in lines:
                    seen_b += len(line) + 1
                    if seen_b > MAX_CSV_BYTES:
                        raise ValueError(f"{p} stream too large")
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
                        pid = int(f[ip])
                        if targets is not None and ipt is not None and (int(f[ipt]), pid) not in targets:
                            continue
                        out[(pid, d.decode())] = _parse_finite(f[iv])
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
        return ms_rows(p, run, pids, keys[0], keys[-1], targets=targets)


def lift_gusts(vals, t0, dates):
    """Stärkste Böe je Tag während der Liftzeit 08–17 Uhr. vals[i] gilt für die Stunde vor t0 + i h."""
    by_day = {}
    for i, v in enumerate(vals):
        start = (t0 + dt.timedelta(hours=i - 1)).astimezone(ZURICH)
        if 8 <= start.hour <= 16 and v is not None:
            by_day.setdefault(start.strftime("%Y-%m-%d"), []).append(v)
    # Mindestens 5 der 9 Stunden, sonst ist das Maximum nicht aussagekräftig
    return [int(round(max(by_day[d]))) if len(by_day.get(d, [])) >= 5 else None for d in dates]


def parse_meteoswiss(now):
    """Stündliche (48 h) und tägliche (7 Tage) MeteoSwiss-Lokalprognose an den Punkten in MS_POINTS."""
    run = ms_latest_run(now)
    day0 = now.astimezone(ZURICH).replace(hour=0, minute=0, second=0, microsecond=0)
    t0 = day0.astimezone(dt.timezone.utc) + dt.timedelta(hours=1)
    keys = [(t0 + dt.timedelta(hours=i)).strftime("%Y%m%d%H%M") for i in range(MS_HOURS)]
    gkeys = [(t0 + dt.timedelta(hours=i)).strftime("%Y%m%d%H%M") for i in range(MS_DAYS * 24)]  # Böen für alle 7 Tage
    dkeys = [(day0 + dt.timedelta(days=i)).strftime("%Y%m%d0000") for i in range(MS_DAYS)]
    dates = [(day0 + dt.timedelta(days=i)).strftime("%Y-%m-%d") for i in range(MS_DAYS)]
    pids = {pid for pid, _, _, _ in MS_POINTS.values()}
    targets = {(pt, pid) for pid, pt, _, _ in MS_POINTS.values()}
    st = {k: {"name": n, "elev": e} for k, (_, _, n, e) in MS_POINTS.items()}
    with cf.ThreadPoolExecutor(len(MS_HOURLY) + len(MS_DAILY)) as ex:
        f_hr = {}
        for f, p in MS_HOURLY.items():
            kk = gkeys if f == "g" else keys
            f_hr[f] = ex.submit(_fetch_ms_param, p, run, targets, pids, kk, [int(k) for k in kk])
        f_dy = {f: ex.submit(ms_rows, p, run, pids, dkeys[0], dkeys[-1], targets) for f, p in MS_DAILY.items()}
        got = {f: fut.result() for f, fut in f_hr.items()}
        got_d = {}
        for f, fut in f_dy.items():
            try:
                got_d[f] = fut.result()
            except Exception as e:
                log("meteoswiss daily fail", f, e)
                got_d[f] = {}
    def _r1(x):
        if x is None:
            return None
        v = round(x, 1)
        return 0 if v == 0.0 else v

    for f in MS_HOURLY:
        for k, (pid, _, _, _) in MS_POINTS.items():
            v = [got[f].get((pid, d)) for d in keys]
            if f == "r":
                st[k][f] = [_r1(x) for x in v]
            elif f == "t":
                st[k][f] = [None if x is None else round(x, 1) for x in v]
            else:
                st[k][f] = [None if x is None else int(round(x)) for x in v]
    if any(got_d.values()):
        for k, (pid, _, _, _) in MS_POINTS.items():
            gd = lift_gusts([got["g"].get((pid, d)) for d in gkeys], t0, dates)
            st[k]["dy"] = [
                {
                    "d": dates[j],
                    "c": None if got_d["c"].get((pid, dk)) is None else int(round(got_d["c"][(pid, dk)])),
                    "mn": None if got_d["mn"].get((pid, dk)) is None else round(got_d["mn"][(pid, dk)], 1),
                    "mx": None if got_d["mx"].get((pid, dk)) is None else round(got_d["mx"][(pid, dk)], 1),
                    "r": _r1(got_d["r"].get((pid, dk))),
                    "g": gd[j],
                }
                for j, dk in enumerate(dkeys)
            ]
    miss = {k: f for k in st for f in MS_HOURLY if all(x is None for x in st[k][f])}
    if miss:
        log("meteoswiss missing", miss)
    if not any(x is not None for k in st for x in st[k]["t"]):
        raise ValueError("keine MeteoSwiss-Werte")
    log("meteoswiss run", run, "from", t0.isoformat())
    return {"src": "MeteoSwiss", "run": run, "t0": t0.strftime("%Y-%m-%dT%H:%M:%SZ"), "st": st}


def parse_smn_temp(text):
    """Letzter gültiger 10-min-Wert (tre200s0, UTC) aus einer MeteoSwiss-OGD-SMN-Datei *_t_now.csv."""
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        raise ValueError("leere SMN-Datei")
    head = lines[0].split(";")
    try:
        it, iv = head.index("reference_timestamp"), head.index("tre200s0")
    except ValueError:
        raise ValueError("SMN-Spalten fehlen")
    for line in reversed(lines[1:]):
        f = line.split(";")
        if len(f) <= max(it, iv) or not f[iv].strip():
            continue
        try:
            t = _parse_finite(f[iv])
            ts = dt.datetime.strptime(f[it].strip(), "%d.%m.%Y %H:%M").replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        return ts.strftime("%Y-%m-%dT%H:%M:%SZ"), t
    raise ValueError("kein gültiger SMN-Temperaturwert")


def build_wx_obs(slf, smn, now, prev_obs=None):
    """Messwert je Prognosepunkt (auf die Punkthöhe umgerechnet); veraltete oder unplausible Werte fallen weg.
    Fehlt ein Messwert (z. B. Abruf gescheitert), gilt der letzte aus prev_obs weiter, solange er < 3 h alt ist."""
    lists = [x for x in (slf.get("snow"), slf.get("wind")) if isinstance(x, list)]
    st = {s.get("code"): s for x in lists for s in x if isinstance(s, dict)}
    out = {}
    for pt, src in WX_OBS.items():
        if src[0] == "smn":
            ts, t = smn.get(src[1]) or (None, None)
            name, elev = src[2], src[3]
        else:
            s = st.get(src[1]) or {}
            ts, t, name, elev = s.get("time"), _finite(s.get("ta")), s.get("name"), _finite(s.get("elev"))
        o = _obs(pt, t, ts, name, elev, now)
        if not o and isinstance(prev_obs, dict) and isinstance(prev_obs.get(pt), dict):
            p = prev_obs[pt]
            # Schon höhenkorrigiert: für die Prüfung auf die Stationshöhe zurückrechnen
            t0, e0 = _finite(p.get("t")), _finite(p.get("e"))
            if t0 is not None and e0 is not None:
                o = _obs(pt, t0 - (e0 - MS_POINTS[pt][3]) * LAPSE, p.get("ts"), p.get("n"), e0, now)
        if o:
            out[pt] = o
    return out


def _obs(pt, t, ts, name, elev, now):
    when = _ts(ts)
    if t is None or elev is None or not isinstance(name, str) or not name or when is None or when.tzinfo is None:
        return None
    if not -50 <= t <= 40 or now - when > OBS_MAX_AGE or when - now > dt.timedelta(minutes=15):
        return None
    if abs(elev - MS_POINTS[pt][3]) > 200:  # grössere Höhenunterschiede rechnet die Standardatmosphäre nicht sicher um
        return None
    return {"t": round(t + (elev - MS_POINTS[pt][3]) * LAPSE, 1), "ts": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "n": name, "e": round(elev)}


def keep_complete(new, prev, keys, now):
    """Fehlen einem Gebiet plötzlich Anlagen oder Pisten, gilt bis zu 24 h der letzte vollständige Stand (chk = dessen Abrufzeit)."""
    def size(a):
        return sum(len(g.get("items") or []) for g in a.get("groups") or []), len((a.get("sections") or {}).get("Pisten") or [])

    areas, old_areas = new.setdefault("areas", {}), (prev or {}).get("areas") or {}
    for k in keys:
        old = old_areas.get(k)
        if not old:
            continue
        chk = old.get("chk") or prev.get("ad_ts" if k == "ad" else "ts")
        if any(n < o / 2 for n, o in zip(size(areas.get(k) or {}), size(old))) and fresh(chk, now, hours=24):
            log("unvollständig, behalte letzten Stand:", k, size(areas.get(k) or {}), "statt", size(old))
            areas[k] = {**old, "chk": chk}


def _payload(d):
    """Inhalt ohne reine Abrufzeiten (die allein lösen keinen Deploy aus)."""
    p = {k: v for k, v in d.items() if k != "fetched"}
    p["lifts"] = {k: v for k, v in (d.get("lifts") or {}).items() if k not in ("ts", "ad_ts")}
    for sec in ("transit", "warnings", "snowmap"):
        if isinstance(p.get(sec), dict):
            p[sec] = {k: v for k, v in p[sec].items() if k != "ts"}
    return p


def _load_json(path):
    """Objekt aus einer früheren Ausgabe; {} wenn sie fehlt oder kaputt ist."""
    try:
        with open(path, encoding="utf-8") as f:
            loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _write_json(path, data):
    """Schreibt über eine temporäre Datei, damit nie eine halbe Datei liegen bleibt."""
    out_dir = os.path.dirname(path) or "."
    os.makedirs(out_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix=".data.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    log("wrote", path, os.path.getsize(path), "bytes")


def main():
    prev = _load_json(PREV)
    now = dt.datetime.now(dt.timezone.utc)
    out = {"fetched": now.isoformat(timespec="seconds")}

    try:
        out["lifts"] = parse_resort(get(RESORT_URL).json())
        keep_complete(out["lifts"], prev.get("lifts"), AREA_MAP.values(), now)
        out["lifts"]["ok"] = True
        out["lifts"]["ts"] = out["fetched"]
    except Exception as e:
        log("RESORT FAIL", repr(e))
        old = prev.get("lifts") or {}
        out["lifts"] = {**old, "areas": {k: dict(v) for k, v in (old.get("areas") or {}).items() if isinstance(v, dict)}, "ok": False}  # tiefe Bereichs-Kopie: prev bleibt zum Vergleich unverändert

    try:
        out["lifts"].setdefault("areas", {})["ad"] = parse_adelboden(get(AD_URL).text)
        keep_complete(out["lifts"], prev.get("lifts"), ["ad"], now)
        out["lifts"]["ad_ok"] = True
        out["lifts"]["ad_ts"] = out["fetched"]
    except Exception as e:
        log("ADELBODEN FAIL", repr(e))
        prev_ad = (prev.get("lifts") or {}).get("areas", {}).get("ad")
        if prev_ad:
            out["lifts"].setdefault("areas", {})["ad"] = dict(prev_ad)
        out["lifts"]["ad_ok"] = False
        if (prev.get("lifts") or {}).get("ad_ts"):
            out["lifts"]["ad_ts"] = prev["lifts"]["ad_ts"]

    # Jungfrau Saisonzeiten (24 h wiederverwenden; ändern sich praktisch nie)
    ps = prev.get("seasons") or {}
    if ps.get("areas") and fresh(ps.get("ts"), now, hours=24):
        out["seasons"] = ps
    else:
        try:
            out["seasons"] = {"ts": now.isoformat(timespec="seconds"), "areas": parse_jf_seasons(get(JF_SEASON_URL).text)}
        except Exception as e:
            log("SEASON FAIL", repr(e))
            if ps.get("areas"):
                out["seasons"] = ps
    for k, rng in ((out.get("seasons") or {}).get("areas") or {}).items():
        if k in (out["lifts"].get("areas") or {}):
            out["lifts"]["areas"][k]["season"] = rng

    try:
        out["slf"] = parse_slf(prev.get("slf"), now)
        out["slf"]["ok"] = True
    except Exception as e:
        log("SLF FAIL", repr(e))
        out["slf"] = {**prev.get("slf", {}), "ok": False}

    # Schneehöhenkarte: Flächen stehen in snow.json, damit data.json klein bleibt
    snow_file = None
    if SNOWMAP_ON:
        out["snowmap"], snow_file = update_snowmap(prev.get("snowmap") or {}, _load_json(PREV_SNOW), now)

    # SLF-Lawinenbulletin: nur holen, wenn ein neues fällig ist
    pa = prev.get("aval") or {}
    if not aval_due(pa, now):
        out["aval"] = pa
    else:
        try:
            bul = get(SLF_BULLETIN_URL).json()
            out["aval"] = {"ts": now.isoformat(timespec="seconds"), "next": bulletin_next(bul), "end": bulletin_end(bul), "levels": parse_avalanche(bul)}
        except Exception as e:
            log("AVAL FAIL", repr(e))
            if pa.get("levels"):
                out["aval"] = pa
    av = out.get("aval") or {}
    for k, lvl in (av.get("levels") or {}).items():
        if k in (out["lifts"].get("areas") or {}):
            # Abgelaufene Stufe (z. B. nach Saisonende) nicht weiter anzeigen
            out["lifts"]["areas"][k]["aval"] = None if _ts(av.get("end")) and not fresh(av["end"], now, hours=12) else lvl

    # Adelboden: Schneehöhe (Berg) bevorzugt aus Engstligenalp (ADE2), sonst höchster SLF-Station ergänzen
    ad_area = (out["lifts"].get("areas") or {}).get("ad")
    if ad_area and ad_area.get("snow") is None:
        ad_snow = [s for s in (out["slf"].get("snow") or []) if s.get("area") == "ad" and s.get("hs") is not None]
        pick = next((s for s in ad_snow if s.get("code") == "ADE2"), ad_snow[0] if ad_snow else None)
        if pick:
            ad_area["snow"] = pick["hs"]
            if ad_area.get("newsnow") is None and pick.get("hn") is not None:
                ad_area["newsnow"] = round(pick["hn"])

    # MeteoSwiss-Prognosen ändern sich stündlich kaum: 3 Stunden lang wiederverwenden (spart ~3x Requests).
    pw = prev.get("weather") or {}
    try:
        run = dt.datetime.strptime(pw.get("run", ""), "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
        t0 = dt.datetime.fromisoformat(pw["t0"].replace("Z", "+00:00"))
        pst = pw.get("st") or {}
        # Neu holen, sobald sich die Punkte oder Felder geändert haben
        has_new = set(pst) == set(MS_POINTS) and all("d" in x and "p" in x and x.get("dy") and "g" in x["dy"][0] for x in pst.values())
        reuse = pw.get("src") == "MeteoSwiss" and has_new and now - run < dt.timedelta(minutes=185) and now - t0 < dt.timedelta(hours=23)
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

    # Gemessene Temperaturen für "Jetzt" (jeder Lauf; SLF-Werte kommen aus dem SLF-Abruf oben)
    smn = {}
    for code in sorted({s[1] for s in WX_OBS.values() if s[0] == "smn"}):
        try:
            smn[code] = parse_smn_temp(get(SMN_T_URL.format(s=code.lower())).text)
        except Exception as e:
            log("SMN FAIL", code, repr(e))
    try:
        out["weather"]["obs"] = build_wx_obs(out.get("slf") or {}, smn, now, pw.get("obs"))
    except Exception as e:
        log("OBS FAIL", repr(e))
        out["weather"]["obs"] = {}

    # Niederschlagsradar (offizielles 1-km-MeteoSwiss-Radar PRECIP -2h + Prognose +12h)
    prev_rad = prev.get("radar") or {}
    try:
        rad = parse_radar(now, prev_frames=prev_rad.get("frames") if prev_rad.get("src") == "MeteoSwiss" else None)
        ms_run = (out.get("weather") or {}).get("run")
        live_last = rad["frames"][-1]["t"]
        prev_fc = [
            f for f in (prev_rad.get("frames") or [])
            if isinstance(f, dict) and f.get("fc") and f.get("t", 0) > live_last
            and valid_shapes(f.get("v"))
        ]
        if ms_run and prev_rad.get("fc_run") == ms_run and len(prev_fc) >= 8:
            fc_frames = prev_fc
            rad["fc_run"] = ms_run
        elif ms_run:
            try:
                fc_all = parse_radar_forecast(ms_run, now, hours_ahead=12)
                fc_frames = [f for f in fc_all if f["t"] > live_last]
                rad["fc_run"] = ms_run
            except Exception as e:
                log("RADAR FC FAIL", repr(e))
                fc_frames = prev_fc
                if prev_rad.get("fc_run"):
                    rad["fc_run"] = prev_rad["fc_run"]
        else:
            fc_frames = []
        rad["frames"] = rad["frames"] + fc_frames
        rad["ok"] = True
        out["radar"] = rad
    except Exception as e:
        log("RADAR FAIL", repr(e))
        fallback = radar_fallback(prev_rad)
        if fallback:
            out["radar"] = fallback

    # ÖV-Störungswarnung Münsingen <-> Skigebiet: morgens Hinfahrt, abends Rückfahrt
    pt = prev.get("transit") or {}
    if transit_window(now):
        try:
            out["transit"] = parse_transit(now, pt)
        except Exception as e:
            log("TRANSIT FAIL", repr(e))
            if pt.get("routes") and pt.get("dir") == transit_window(now) and fresh(pt.get("ts"), now, minutes=60):
                out["transit"] = {**pt, "ok": False}
            else:
                out["transit"] = {"active": True, "ok": False, "routes": {}}
    else:
        out["transit"] = {"active": False, "ok": True}

    # Offizielle Wetterwarnungen (MeteoSwiss via MeteoAlarm, alle 30 min)
    pwarn = prev.get("warnings") or {}
    if not warnings_due(pwarn, now):
        out["warnings"] = pwarn
    else:
        try:
            out["warnings"] = parse_warnings(get(WARNINGS_URL).json(), now)
            out["warnings"]["ok"] = True
        except Exception as e:
            log("WARNINGS FAIL", repr(e))
            out["warnings"] = {**(pwarn if isinstance(pwarn.get("areas"), dict) else {"areas": {}}), "ok": False}

    total_lifts = sum(
        len(g.get("items") or [])
        for a in (out.get("lifts", {}).get("areas") or {}).values()
        for g in (a.get("groups") or [])
    )
    if not prev and total_lifts == 0:
        raise RuntimeError("Initialer Lauf ohne Anlagedaten — Abbruch")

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

    if snow_file:
        _write_json(os.path.join(os.path.dirname(OUT), "snow.json"), snow_file)
    _write_json(OUT, out)

    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")


if __name__ == "__main__":
    main()
