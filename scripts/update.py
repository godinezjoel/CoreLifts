#!/usr/bin/env python3
"""Baut site/data.json aus drei öffentlichen Quellen:
1. Jungfraubahnen Live-JSON (Status jeder Anlage & Piste, Schnee, Lawinenstufe)
2. SLF Measurement API (IMIS-Stationen, dieselben Daten wie WhiteRisk)
3. MeteoSwiss Open Data, Lokalprognosen (per HTTP-Range-Suche, ~1.7 MB statt ~137 MB)
Fällt eine Quelle aus, bleibt der letzte gute Stand aus der bisherigen data.json erhalten.
"""
import base64
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import struct
import sys
import time
import zlib
import zoneinfo

import requests

OUT = sys.argv[1] if len(sys.argv) > 1 else "site/data.json"
PREV = os.environ.get("PREV_JSON", "")
RESORT_URL = "https://www.jungfrau.ch/api/live-data/resort?locale=de"
JF_SEASON_URL = "https://www.jungfrau.ch/de-ch/jungfrau-ski-region/pistenbericht/"
AD_URL = "https://www.adelboden-lenk.ch/de/Service/Anlagen-Pisten"
SLF = "https://measurement-api.slf.ch/public/api"
SLF_BULLETIN_URL = "https://aws.slf.ch/api/bulletin/caaml/de/json"
SLF_REGIONS = {"gw": "CH-1242", "fi": "CH-1242", "mu": "CH-1234", "ad": "CH-1226"}
AVAL_MAP = {"low": 1, "moderate": 2, "considerable": 3, "high": 4, "very_high": 5}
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
MS_HOURS = 48  # heute und morgen (Schweizer Zeit)
MS_DAYS = 7
RADAR_STAC = "https://data.geo.admin.ch/api/stac/v1/collections/ch.meteoschweiz.ogd-radar-precip/items"
RADAR_META_POINTS = f"{MS}/ogd-local-forecasting_meta_point.csv"
RADAR_CCS4 = (710, 640, 2255000, 1480000)  # (W, H, E0, N1) in LV95 (1 km/px)
RADAR_CROP = (225, 180, 360, 230)  # (c0, r0, w, h) -> E 2480..2840 km, N 1070..1300 km
RADAR_THRESH = (0.08, 0.25, 0.63, 1.6, 4.0, 10.0, 25.0, 63.0)
SNOW_THRESH = (0.08, 0.4, 1.2, 3.5)
RADAR_PAL = (
    (0, 0, 0, 0),
    (147, 197, 253, 165),
    (56, 189, 248, 205),
    (2, 132, 199, 225),
    (34, 197, 94, 235),
    (234, 179, 8, 242),
    (249, 115, 22, 248),
    (239, 68, 68, 252),
    (217, 70, 239, 255),
    # Schnee-Palette (Indizes 9..12): Eisweiss -> Eisblau -> Lavendel -> Violett
    (224, 242, 254, 175),
    (186, 230, 253, 215),
    (196, 181, 253, 235),
    (167, 139, 250, 250),
)
RADAR_DISK = [
    (dx, dy, 1.0 - (dx * dx + dy * dy) / 22.0)
    for dy in range(-4, 5)
    for dx in range(-4, 5)
    if dx * dx + dy * dy <= 18
]
UA = {"User-Agent": "CoreLifts (github.com/godinezjoel/CoreLifts)"}
AREA_MAP = {"grindelwald_wengen": "gw", "grindelwald_first": "fi", "muerren_schilthorn": "mu"}
CENTERS = {"gw": (7.955, 46.595), "fi": (8.055, 46.650), "mu": (7.870, 46.560), "ad": (7.510, 46.463)}
BBOXES = [(7.80, 46.52, 8.12, 46.70), (7.45, 46.42, 7.65, 46.55)]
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


def get(url, **kw):
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=30, **kw)
            r.raise_for_status()
            return r
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 0
            if 400 <= code < 500 and code not in (408, 429):
                raise  # 404 & Co. werden durch Warten nicht besser
            log("retry", url, e)
            time.sleep(2 + i * 3)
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
        valley_el = ((res.get("resort") or {}).get("valley") or {}).get("elevation")
        peak_el = ((res.get("resort") or {}).get("peak") or {}).get("elevation")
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

        sections = {}
        raw_tracks = sorted(
            (t for t in (res.get("tracks") or []) if t.get("showInReport")),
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
            "alt": f"{valley_el}–{peak_el} m" if valley_el and peak_el else None,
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
        "alt": "1260–2330 m",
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


def parse_slf(prev=None, now=None):
    """Holt nur die fälligen Stationsarten, der Rest kommt aus der bisherigen data.json."""
    prev = prev or {}
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {k: prev.get(k) or [] for k in ("snow", "wind", "manual")}
    if slf_auto_due(prev, now):
        snow, wind = parse_slf_auto()
        out["snow"], out["wind"] = _keep_missing(snow, out["snow"], now), _keep_missing(wind, out["wind"], now)
    else:
        log("SLF auto reuse")
    if slf_manual_due(prev, now):
        out["manual"] = _keep_missing(parse_slf_manual(), out["manual"], now)
    else:
        log("SLF manual reuse")
    return out


def parse_slf_auto():
    st = get(f"{SLF}/imis/stations").json()
    st = [s for s in st if in_bboxes(s["lon"], s["lat"])]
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

    log("SLF snow", [(s["code"], s["hs"], s["hn"]) for s in snow])
    log("SLF wind", [(s["code"], s["vw"]) for s in wind])
    if not snow and not wind:
        raise ValueError("keine SLF-Stationsdaten")
    return snow, wind


def parse_slf_manual():
    manual = []
    try:
        sp = get(f"{SLF}/study-plot/stations").json()
        sp = [s for s in sp if in_bboxes(s["lon"], s["lat"])]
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
    log("SLF manual", [(s["code"], s["name"], s["hs"]) for s in manual])
    return manual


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


def _png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _encode_png_indexed(w, h, idx_bytes):
    """Schreibt ein kompaktes indiziertes RGBA-PNG (Pure Stdlib, ohne Pillow)."""
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0)
    plte = b"".join(bytes(c[:3]) for c in RADAR_PAL)
    trns = bytes(c[3] for c in RADAR_PAL)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw.extend(idx_bytes[y * w:(y + 1) * w])
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"PLTE", plte)
        + _png_chunk(b"tRNS", trns)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )


def _radar_bin(v, snow=False):
    if not (v >= RADAR_THRESH[0]):
        return 0
    if snow:
        for idx, th in enumerate(SNOW_THRESH[1:], 9):
            if v < th:
                return idx
        return 12
    for idx, th in enumerate(RADAR_THRESH[1:], 1):
        if v < th:
            return idx
    return len(RADAR_THRESH)


def _extract_rzc_grid(h5_bytes):
    """Entpackt das 710x640 float64-Niederschlagsgitter (mm/h) aus einer MeteoSwiss-rzc-HDF5-Datei."""
    w, h, _, _ = RADAR_CCS4
    need = w * h * 8
    for i in range(len(h5_bytes) - 2):
        if h5_bytes[i] == 0x78 and h5_bytes[i + 1] in (0x01, 0x5E, 0x9C, 0xDA):
            try:
                raw = zlib.decompress(h5_bytes[i:])
            except zlib.error:
                continue
            if len(raw) == need:
                return struct.unpack(f">{w * h}d", raw)
    raise ValueError("kein 710x640 MeteoSwiss-Radargitter in HDF5 gefunden")


def decode_rzc_frame(h5_bytes, ts):
    """Rendert einen 1-km-MeteoSwiss-Radarframe (LV95-Ausschnitt Schweiz) als kompaktes PNG + Kennzahlen."""
    vals = _extract_rzc_grid(h5_bytes)
    gw, _, e0, n1 = RADAR_CCS4
    c0, r0, cw, ch = RADAR_CROP
    buf = bytearray(cw * ch)
    mx = 0.0
    wet = 0
    for y in range(ch):
        src_off = (r0 + y) * gw + c0
        dst_off = y * cw
        for x in range(cw):
            v = vals[src_off + x]
            if v >= RADAR_THRESH[0]:
                buf[dst_off + x] = _radar_bin(v)
                wet += 1
                if v > mx:
                    mx = v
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
                        if v > best:
                            best = v
        at[k] = round(best, 1)
    img = "data:image/png;base64," + base64.b64encode(_encode_png_indexed(cw, ch, buf)).decode("ascii") if wet else ""
    return {
        "t": int(ts),
        "fc": False,
        "img": img,
        "max": round(mx, 1),
        "cov": round(wet / (cw * ch) * 100.0, 1),
        "at": at,
    }


def build_forecast_radar_frame(ts, wet_pts, temps):
    """Rendert einen stündlichen MeteoSwiss-Prognoseframe (Regen vs. Schnee) auf das 360x230 LV95-Gitter."""
    _, _, cw, ch = RADAR_CROP
    grid_v = [0.0] * (cw * ch)
    grid_s = bytearray(cw * ch)
    mx = 0.0
    for key, x, y, v in wet_pts:
        is_snow = 1 if (temps.get(key) is not None and temps[key] <= 1.0) else 0
        if v > mx:
            mx = v
        for dx, dy, wt in RADAR_DISK:
            nx, ny = x + dx, y + dy
            if 0 <= nx < cw and 0 <= ny < ch:
                val = v * wt
                off = ny * cw + nx
                if val > grid_v[off]:
                    grid_v[off] = val
                    grid_s[off] = is_snow
    buf = bytearray(cw * ch)
    wet = 0
    for i, val in enumerate(grid_v):
        if val >= RADAR_THRESH[0]:
            buf[i] = _radar_bin(val, snow=bool(grid_s[i]))
            wet += 1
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
        if best >= RADAR_THRESH[0] and sn:
            at_s[k] = 1
    img = "data:image/png;base64," + base64.b64encode(_encode_png_indexed(cw, ch, buf)).decode("ascii") if wet else ""
    out = {
        "t": int(ts),
        "fc": True,
        "img": img,
        "max": round(mx, 1),
        "cov": round(wet / (cw * ch) * 100.0, 1),
        "at": at,
    }
    if at_s:
        out["sn"] = at_s
    return out


def parse_radar_forecast(run, start_utc, hours_ahead=15):
    """Erstellt stündliche Niederschlags-Prognoseframes (+1..+15 h) aus MeteoSwiss rre150h0 + tre200h0."""
    meta = {}
    for line in get(RADAR_META_POINTS).text.splitlines()[1:]:
        f = line.split(";")
        if len(f) >= 12 and f[10] and f[11]:
            e, n = float(f[10]), float(f[11])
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
    by_ts = {int(s.timestamp()): [] for s in slots}
    need_temp = set()
    with requests.get(ms_url(run, "rre150h0"), headers=UA, timeout=60, stream=True) as r:
        r.raise_for_status()
        for line in r.iter_lines(chunk_size=1 << 20):
            f = line.split(b";")
            if len(f) == 4 and f[2] in want and f[3] and f[3] != b"0.0":
                xy = meta.get((f[0], f[1]))
                if xy is not None:
                    v = float(f[3])
                    if v >= RADAR_THRESH[0]:
                        ts = want[f[2]]
                        key = (ts, f[0], f[1])
                        by_ts[ts].append((key, xy[0], xy[1], v))
                        need_temp.add(key)
    temps = {}
    if need_temp:
        with requests.get(ms_url(run, "tre200h0"), headers=UA, timeout=60, stream=True) as r:
            r.raise_for_status()
            for line in r.iter_lines(chunk_size=1 << 20):
                f = line.split(b";")
                if len(f) == 4 and f[2] in want and f[3]:
                    key = (want[f[2]], f[0], f[1])
                    if key in need_temp:
                        temps[key] = float(f[3])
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
            if ts and href:
                cand.append((ts, href))
    if not cand:
        raise ValueError("keine MeteoSwiss-Radar-Dateien gefunden")
    cand.sort()
    # Letzte 2 Stunden auf vollen 10 Minuten (13 Frames): fixes Raster, damit fertige Frames wiederverwendet werden
    latest_ts = cand[-1][0]
    pick = [x for x in cand if x[0] >= latest_ts - 7200 and x[0] % 600 == 0]
    if len(pick) < 2:
        pick = cand[-13:]
    cached = {f["t"]: f for f in (prev_frames or []) if isinstance(f, dict) and not f.get("fc") and "t" in f and "img" in f and "at" in f}

    def fetch_one(item):
        ts, href = item
        if ts in cached:
            return cached[ts]
        return decode_rzc_frame(get(href).content, ts)

    with cf.ThreadPoolExecutor(6) as ex:
        frames = list(ex.map(fetch_one, pick[-13:]))
    log("radar meteoswiss 1km frames", len(frames), "reused", sum(1 for ts, _ in pick[-13:] if ts in cached))
    return {"src": "MeteoSwiss", "res": "1 km", "bbox": [2480000, 1070000, 2840000, 1300000], "frames": frames}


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


def ms_rows(p, run, pids, lo, hi, targets=None):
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
                ipt = head.index("point_type_id") if "point_type_id" in head else None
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
                        pid = int(f[ip])
                        if targets is not None and ipt is not None and (int(f[ipt]), pid) not in targets:
                            continue
                        out[(pid, d.decode())] = float(f[iv])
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


def parse_meteoswiss(now):
    """Stündliche (48 h) und tägliche (7 Tage) MeteoSwiss-Lokalprognose an den Punkten in MS_POINTS."""
    run = ms_latest_run(now)
    day0 = now.astimezone(ZURICH).replace(hour=0, minute=0, second=0, microsecond=0)
    t0 = day0.astimezone(dt.timezone.utc) + dt.timedelta(hours=1)
    keys = [(t0 + dt.timedelta(hours=i)).strftime("%Y%m%d%H%M") for i in range(MS_HOURS)]
    hours = [int(k) for k in keys]
    dkeys = [(day0 + dt.timedelta(days=i)).strftime("%Y%m%d0000") for i in range(MS_DAYS)]
    dates = [(day0 + dt.timedelta(days=i)).strftime("%Y-%m-%d") for i in range(MS_DAYS)]
    pids = {pid for pid, _, _, _ in MS_POINTS.values()}
    targets = {(pt, pid) for pid, pt, _, _ in MS_POINTS.values()}
    st = {k: {"name": n, "elev": e} for k, (_, _, n, e) in MS_POINTS.items()}
    with cf.ThreadPoolExecutor(len(MS_HOURLY) + len(MS_DAILY)) as ex:
        f_hr = {f: ex.submit(_fetch_ms_param, p, run, targets, pids, keys, hours) for f, p in MS_HOURLY.items()}
        f_dy = {f: ex.submit(ms_rows, p, run, pids, dkeys[0], dkeys[-1], targets) for f, p in MS_DAILY.items()}
        got = {f: fut.result() for f, fut in f_hr.items()}
        got_d = {}
        for f, fut in f_dy.items():
            try:
                got_d[f] = fut.result()
            except Exception as e:
                log("meteoswiss daily fail", f, e)
                got_d[f] = {}
    for f in MS_HOURLY:
        for k, (pid, _, _, _) in MS_POINTS.items():
            v = [got[f].get((pid, d)) for d in keys]
            st[k][f] = [None if x is None else round(x, 1) if f in ("t", "r") else int(round(x)) for x in v]
    if any(got_d.values()):
        for k, (pid, _, _, _) in MS_POINTS.items():
            st[k]["dy"] = [
                {
                    "d": dates[j],
                    "c": None if got_d["c"].get((pid, dk)) is None else int(round(got_d["c"][(pid, dk)])),
                    "mn": None if got_d["mn"].get((pid, dk)) is None else round(got_d["mn"][(pid, dk)], 1),
                    "mx": None if got_d["mx"].get((pid, dk)) is None else round(got_d["mx"][(pid, dk)], 1),
                    "r": None if got_d["r"].get((pid, dk)) is None else round(got_d["r"][(pid, dk)], 1),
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
    return p


def main():
    prev = {}
    if PREV and os.path.exists(PREV):
        try:
            with open(PREV, encoding="utf-8") as f:
                prev = json.load(f)
        except Exception:
            prev = {}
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
        out["lifts"] = {**old, "areas": dict(old.get("areas") or {}), "ok": False}  # Kopie: prev bleibt zum Vergleich unverändert

    try:
        out["lifts"].setdefault("areas", {})["ad"] = parse_adelboden(get(AD_URL).text)
        keep_complete(out["lifts"], prev.get("lifts"), ["ad"], now)
        out["lifts"]["ad_ok"] = True
        out["lifts"]["ad_ts"] = out["fetched"]
    except Exception as e:
        log("ADELBODEN FAIL", repr(e))
        prev_ad = (prev.get("lifts") or {}).get("areas", {}).get("ad")
        if prev_ad:
            out["lifts"].setdefault("areas", {})["ad"] = prev_ad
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

    # Adelboden: Schneehöhe (Berg) aus höchster SLF-Station (z. B. Engstligenalp) ergänzen
    ad_area = (out["lifts"].get("areas") or {}).get("ad")
    if ad_area and ad_area.get("snow") is None:
        ad_snow = [s for s in (out["slf"].get("snow") or []) if s.get("area") == "ad" and s.get("hs") is not None]
        if ad_snow:
            ad_area["snow"] = ad_snow[0]["hs"]
            if ad_area.get("newsnow") is None and ad_snow[0].get("hn") is not None:
                ad_area["newsnow"] = round(ad_snow[0]["hn"])

    # MeteoSwiss-Prognosen ändern sich stündlich kaum: 3 Stunden lang wiederverwenden (spart ~3x Requests).
    pw = prev.get("weather") or {}
    try:
        run = dt.datetime.strptime(pw.get("run", ""), "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
        t0 = dt.datetime.fromisoformat(pw["t0"].replace("Z", "+00:00"))
        has_new = all("d" in x and "p" in x and "dy" in x for x in (pw.get("st") or {}).values())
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

    # Niederschlagsradar (offizielles 1-km-MeteoSwiss-Radar PRECIP -2h + Prognose +12h)
    prev_rad = prev.get("radar") or {}
    try:
        rad = parse_radar(now, prev_frames=prev_rad.get("frames") if prev_rad.get("src") == "MeteoSwiss" else None)
        ms_run = (out.get("weather") or {}).get("run")
        live_last = rad["frames"][-1]["t"]
        prev_fc = [f for f in (prev_rad.get("frames") or []) if f.get("fc") and f["t"] > live_last]
        if ms_run and prev_rad.get("fc_run") == ms_run and len(prev_fc) >= 8:
            fc_frames = prev_fc
            rad["fc_run"] = ms_run
        elif ms_run:
            try:
                fc_all = parse_radar_forecast(ms_run, now, hours_ahead=15)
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
        if prev_rad.get("frames"):
            out["radar"] = {**prev_rad, "ok": False}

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
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    log("wrote", OUT, os.path.getsize(OUT), "bytes")

    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")


if __name__ == "__main__":
    main()
