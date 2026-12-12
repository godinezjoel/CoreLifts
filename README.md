# Jungfrau Lifte

Schnelle Handy-Übersicht, welche Bahnen in **Grindelwald-Wengen**, **Grindelwald-First** und **Mürren-Schilthorn** offen sind, mit schematischer 2D-Karte und gemessenen Schneehöhen.

**App:** https://godinezjoel.github.io/jungfrau-lifte/ (auf dem iPhone: Teilen → Zum Home-Bildschirm)

## Wie es funktioniert
- Keine Datenbank, kein Server. Ein GitHub-Actions-Job (`.github/workflows/update.yml`) läuft alle ~5 Minuten,
  holt die Daten serverseitig, schreibt `data.json` und deployt sie mit `index.html` auf GitHub Pages.
- **Anlagenstatus:** offizielles Pistendaten-PDF der Jungfraubahnen (`scripts/update.py` liest die Statuspunkte grün/gelb/rot aus).
- **Schnee/Wind:** SLF Measurement API, automatische IMIS-Stationen (gleiche Messwerte wie WhiteRisk), CC BY 4.0.
- Fällt eine Quelle aus, bleibt der letzte gute Stand stehen und die App zeigt eine Warnung.

Hinweis: GitHub-Cronjobs sind "best effort" (oft 5–15 min Verzögerung) und pausieren nach 60 Tagen ohne Commit im Repo.
