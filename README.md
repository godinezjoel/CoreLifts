# CoreLifts

Schnelle Handy-Übersicht, welche Bahnen in **Grindelwald-Wengen**, **Grindelwald-First**, **Mürren-Schilthorn** und **Adelboden-Lenk** offen sind, mit Karte (Zoom mit zwei Fingern), echten Bahn- und Pistenlinien, Wetter mit Vorhersage, gemessenen Schneehöhen und Webcams.

**App:** https://godinezjoel.github.io/CoreLifts/ (auf dem iPhone: Teilen → Zum Home-Bildschirm)

## Wie es funktioniert
- Keine Datenbank, kein Server. Ein GitHub-Actions-Job (`.github/workflows/update.yml`) läuft tagsüber (geplant alle 15 Minuten),
  holt die Daten serverseitig, schreibt `data.json` und deployt sie mit `index.html` auf GitHub Pages.
- **Anlagenstatus:** Live-JSON der Jungfraubahnen sowie Live-Daten von `adelboden-lenk.ch` für das Hauptgebiet Adelboden-Lenk. Den Jungfrau-Status holt die App zusätzlich direkt (beim Öffnen und alle 3 Minuten). Nach Betriebsschluss gelten Anlagen als geschlossen.
- **Schnee/Wind:** SLF Measurement API, automatische IMIS-Stationen (gleiche Messwerte wie WhiteRisk), CC BY 4.0. Stationen im Kartenbild sind als Schneeflocke markiert (Positionen: `python scripts/panorama.py stations`).
- **Wetter:** MeteoSwiss Open Data, Lokalprognosen (`data.geo.admin.ch`, Sammlung `ch.meteoschweiz.ogd-local-forecasting`), dieselben Prognosen wie in der MeteoSwiss-App. Pro Gebiet ein paar Orte von oben am Berg bis unten im Tal (Männlichen hat keinen Prognosepunkt, für First dient Oberläger 2 km daneben). Angezeigt: Werte der laufenden Stunde und der Tagesverlauf in 3-Stunden-Blöcken, ab 16 Uhr für morgen. MeteoSwiss rechnet stündlich neu; der Actions-Job lädt einen neuen Lauf nur einmal pro Stunde (5 Dateien à ~33 MB) und schreibt die Stundenwerte für heute und morgen in `data.json`. Quelle: MeteoSwiss.
- **Webcams:** Bilder der Jungfraubahnen, Schilthornbahn und Adelboden-Lenk über Roundshot (`backend.roundshot.com/cams/<id>/optional`) und Feratel, mit 360°-Vollbildansicht. Werden erst beim Aufklappen geladen.
- Fällt eine Quelle aus, bleibt der letzte gute Stand stehen und die App zeigt eine Warnung. Sind Wetter, Radar oder Lawinenstufe mehrere Stunden alt, steht «Veraltet» mit der Uhrzeit auf der Karte und im Wetter.

Hinweis: GitHub-Cronjobs sind "best effort" (oft stundenlange Verzögerung) und pausieren nach 60 Tagen ohne Commit im Repo.

## Karte
Pro Gebiet ein Panorama aus demselben Blickwinkel wie der offizielle Pistenplan (GW von Nordwesten auf die Eiger-Nordwand, First von Süden, Mürren von Osten, Adelboden-Lenk von Norden auf den Wildstrubel). Bild und Linien sind aus echten Daten gerechnet, nur der Blickwinkel ist übernommen.
- **Linien** (Bahnen, Zahnradbahnen, Pisten mit Schwierigkeit): OpenStreetMap über Overture Maps, gebaut mit `scripts/geo.py` → `data/geo.json`.
- **Karten**: `scripts/panorama.py` rendert flache, gedrehte Reliefkarten (2D, von oben) aus swisstopo-Daten (swissALTI3D-Höhen, Reliefschattierung und SWISSIMAGE für Fels- und Waldstruktur) plus ESA WorldCover (Wald, Gletscher) `assets/pano-*.webp` und legt die Linien exakt darüber in `assets/pano-*.json` (Tunnel werden gestrichelt gezeichnet).
- Diese Skripte laufen nur bei Bedarf lokal (`pip install numpy pillow requests pyarrow shapely networkx rasterio`), nicht im Actions-Job.
  Der Live-Status kommt weiterhin alle paar Minuten aus dem PDF und färbt die Linien ein.
