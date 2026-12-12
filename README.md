# Jungfrau Lifte

Schnelle Handy-Übersicht, welche Bahnen in **Grindelwald-Wengen**, **Grindelwald-First** und **Mürren-Schilthorn** offen sind, mit 3D-Panorama (und 2D-Karte), echten Bahn- und Pistenlinien und gemessenen Schneehöhen.

**App:** https://godinezjoel.github.io/jungfrau-lifte/ (auf dem iPhone: Teilen → Zum Home-Bildschirm)

## Wie es funktioniert
- Keine Datenbank, kein Server. Ein GitHub-Actions-Job (`.github/workflows/update.yml`) läuft alle ~5 Minuten,
  holt die Daten serverseitig, schreibt `data.json` und deployt sie mit `index.html` auf GitHub Pages.
- **Anlagenstatus:** offizielles Pistendaten-PDF der Jungfraubahnen (`scripts/update.py` liest die Statuspunkte grün/gelb/rot aus).
- **Schnee/Wind:** SLF Measurement API, automatische IMIS-Stationen (gleiche Messwerte wie WhiteRisk), CC BY 4.0.
- Fällt eine Quelle aus, bleibt der letzte gute Stand stehen und die App zeigt eine Warnung.

Hinweis: GitHub-Cronjobs sind "best effort" (oft 5–15 min Verzögerung) und pausieren nach 60 Tagen ohne Commit im Repo.

## Karte
- **Linien** (Bahnen, Zahnradbahnen, Pisten mit Schwierigkeit): OpenStreetMap über Overture Maps, gebaut mit `scripts/geo.py` → `assets/geo.json`.
- **3D-Panoramen** pro Gebiet: `scripts/panorama.py` rendert aus Höhendaten (Terrain Tiles) und Landbedeckung (ESA WorldCover) ein Bild pro Ansicht
  und projiziert die echten Linien in dieselbe Kamera (`assets/pano-*.webp`, `assets/pano.json`). Verdeckte Stücke und Tunnel werden gestrichelt gezeichnet.
- **2D-Relief**: `scripts/relief.py` → `assets/relief-*.webp`.
- Diese Skripte laufen nur bei Bedarf lokal (`pip install numpy pillow requests pyarrow shapely networkx rasterio`), nicht im Actions-Job.
  Der Live-Status kommt weiterhin alle paar Minuten aus dem PDF und färbt die Linien ein.
