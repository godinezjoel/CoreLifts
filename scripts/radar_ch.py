#!/usr/bin/env python3
"""Baut assets/radar-ch.json: vereinfachte Landesgrenze der Schweiz (WGS84) für die helle Fläche der Radarkarte.

Quelle: swisstopo swissBOUNDARIES3D (Landesgrenze, OGD). Nur Standardbibliothek; einmalig lokal ausführen:
  python scripts/radar_ch.py
"""
import json, os, urllib.request

URL = ("https://api3.geo.admin.ch/rest/services/api/MapServer/"
       "ch.swisstopo.swissboundaries3d-land-flaeche.fill/CH?geometryFormat=geojson&sr=4326")
OUT = os.path.join(os.path.dirname(__file__), "..", "assets", "radar-ch.json")
TOL = 0.001  # Grad, etwa 75-110 m (das Radar hat 1 km Auflösung)


def simplify(pts, tol=TOL):
    """Douglas-Peucker für einen geschlossenen Ring (erster = letzter Punkt bleibt erhalten)."""
    keep, stack = {0, len(pts) - 1}, [(0, len(pts) - 1)]
    while stack:
        s, e = stack.pop()
        (ax, ay), (bx, by) = pts[s], pts[e]
        dx, dy = bx - ax, by - ay
        ll = (dx * dx + dy * dy) or 1e-18
        best, bk = 0.0, -1
        for k in range(s + 1, e):
            px, py = pts[k]
            d = ((px - ax) * dy - (py - ay) * dx) ** 2 / ll if (dx or dy) else (px - ax) ** 2 + (py - ay) ** 2
            if d > best:
                best, bk = d, k
        if bk > 0 and best > tol * tol:
            keep.add(bk)
            stack += [(s, bk), (bk, e)]
    return [[round(x, 4), round(y, 4)] for x, y in (pts[k] for k in sorted(keep))]


def main():
    req = urllib.request.Request(URL, headers={"User-Agent": "CoreLifts radar_ch.py"})
    with urllib.request.urlopen(req, timeout=60) as r:
        geom = json.load(r)["feature"]["geometry"]
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    out = {"type": "MultiPolygon", "coordinates": [[simplify(ring) for ring in poly] for poly in polys]}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print("rings", [len(r) for p in out["coordinates"] for r in p], "bytes", os.path.getsize(OUT))


if __name__ == "__main__":
    main()
