# CoreLifts

Schnelle Handy-Übersicht, welche Bahnen in **Grindelwald-Wengen**, **Grindelwald-First**, **Mürren-Schilthorn** und **Adelboden-Lenk** offen sind, mit Karte (Zoom mit zwei Fingern), echten Bahn- und Pistenlinien, Wetter mit Vorhersage, gemessenen Schneehöhen und Webcams.

**App:** https://godinezjoel.github.io/CoreLifts/ (auf dem iPhone: Teilen → Zum Home-Bildschirm)

## Wie es funktioniert
- Keine Datenbank, kein Server. Ein GitHub-Actions-Job (`.github/workflows/update.yml`) läuft tagsüber (geplant alle 15 Minuten),
  holt die Daten serverseitig, schreibt `data.json` und deployt sie mit `index.html` auf GitHub Pages.
- **Anlagenstatus:** Live-JSON der Jungfraubahnen sowie Live-Daten von `adelboden-lenk.ch` für das Hauptgebiet Adelboden-Lenk. Den Jungfrau-Status holt die App zusätzlich direkt (beim Öffnen und alle 3 Minuten). Nach Betriebsschluss gelten Anlagen als geschlossen.
- **Schnee/Wind:** SLF Measurement API, automatische IMIS-Stationen (gleiche Messwerte wie WhiteRisk), CC BY 4.0. Stationen im Kartenbild sind als Schneeflocke markiert (Positionen: `python scripts/panorama.py stations`).
- **Wetter:** MeteoSwiss Open Data, Lokalprognosen (`data.geo.admin.ch`, Sammlung `ch.meteoschweiz.ogd-local-forecasting`), dieselben Prognosen wie in der MeteoSwiss-App. Pro Gebiet ein paar Orte von oben am Berg bis unten im Tal (Männlichen hat keinen Prognosepunkt, für First dient Oberläger 2 km daneben). Angezeigt: laufende Stunde, die nächsten 24 Stunden, 7 Tage, Wind und Niederschlagsradar (letzte 2 Stunden und Prognose). Ein Prognoselauf wird rund 3 Stunden lang wiederverwendet; geladen werden per HTTP-Range nur die nötigen Teile der ~33 MB grossen Dateien. Quelle: MeteoSwiss.
- **Webcams:** Bilder der Jungfraubahnen, Schilthornbahn und Adelboden-Lenk über Roundshot (`backend.roundshot.com/cams/<id>/optional`) und Feratel, mit 360°-Vollbildansicht. Vorschaubilder laden, sobald die Karte steht; der Zeitregler zeigt 360°-Bilder von heute.
- Fällt eine Quelle aus, bleibt der letzte gute Stand stehen und die App zeigt eine Warnung. Sind Wetter oder Lawinenstufe mehrere Stunden alt, steht «Veraltet» mit der Uhrzeit auf der Karte und im Wetter, für Radar und Schneestationen im Wetter. Verliert ein Gebiet plötzlich mehr als die Hälfte seiner Anlagen oder Pisten, gilt bis zu 24 Stunden der letzte vollständige Stand.
- **Lift-Zähler:** zählt dieselben Anlagen wie die Liste und weicht darum leicht von der offiziellen Zahl der Jungfraubahnen ab.

Hinweis: Den Job startet ein externer Timer (cron-job.org, `workflow_dispatch`, alle 15 Minuten von 05:07 bis 21:52) mit einem GitHub-Token, das jährlich erneuert werden muss. Der Zeitplan in GitHub ist nur Reserve: GitHub-Cronjobs sind "best effort" (oft stundenlange Verzögerung) und pausieren nach 60 Tagen ohne Commit im Repo.

## Karte
Pro Gebiet ein Panorama aus demselben Blickwinkel wie der offizielle Pistenplan (GW von Nordwesten auf die Eiger-Nordwand, First von Süden, Mürren von Osten, Adelboden-Lenk von Norden auf den Wildstrubel). Bild und Linien sind aus echten Daten gerechnet, nur der Blickwinkel ist übernommen.
- **Linien** (Bahnen, Zahnradbahnen, Pisten mit Schwierigkeit): OpenStreetMap über Overture Maps, gebaut mit `scripts/geo.py` → `data/geo.json`.
- **Karten**: `scripts/panorama.py` rendert pro Gebiet ein 2.5D-Panorama für Tag und Nacht aus Höhendaten (Terrarium Terrain Tiles) und ESA WorldCover (Wald, Gletscher, Wasser) nach `assets/pano-*.webp` und legt Linien, Orte, Webcams und Schneestationen exakt darüber in `assets/pano-*.json`.
- Diese Skripte laufen nur bei Bedarf lokal (`pip install numpy scipy pillow requests pyarrow shapely networkx rasterio`), nicht im Actions-Job.
- Der Live-Status färbt die Linien ein. Haben Abschnitte mit gleicher Pistennummer verschiedene Stände, steht «teilweise» in neutralem Grau.

## Tests
`python -m unittest discover -s tests` (Datenjob) und `node --test tests/app.test.mjs` (Logik der App und Service Worker, ohne Pakete). Die Python-Tests laufen vor jedem Deploy, die App-Tests bei jeder Codeänderung.
