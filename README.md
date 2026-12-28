# CoreLifts

Schnelle, serverlose Handy-Übersicht für **Grindelwald-Wengen**, **Grindelwald-First**, **Mürren-Schilthorn** und **Adelboden-Lenk** — mit interaktiver 2.5D-Panoramakarte, Live-Lift- und Pistenstatus, MeteoSwiss-Wetter & 1-km-Radar, SLF-Schneedaten, Sturm-/ÖV-Warnungen, Snowparks und 360°-Webcams.

**App:** https://corelifts.joelz.ch/ *(iPhone: Teilen → Zum Home-Bildschirm)*

## Funktionen

- **Interaktive Panoramakarte (Tag & Nacht):** Echte Lift- und Pistenlinien aus OpenStreetMap auf einem gerenderten 2.5D-Terrain-Panorama pro Gebiet. Betriebszeiten überschreiben veraltete Feed-Meldungen nach Betriebsschluss. Markierungen für SLF-Schneestationen, Webcams und Snowparks (Park Oberjoch, Pända Snowpark, Snowpark Birg, Gran Masta Park).
- **Wetter & 1-km-Niederschlagsradar:** MeteoSwiss-Lokalprognosen für mehrere Höhenlagen pro Gebiet (24 h Übersicht/Wind/Regen, 7-Tage-Prognose, Windkompass); wo eine offene Messstation in der Nähe steht (MeteoSwiss, SLF), wird die Temperatur der nächsten Stunden an die aktuelle Messung angeglichen. Dazu interaktives 1-km-Radar im Stil der MeteoSwiss-Niederschlagskarte (-2 h Live + 12 h Prognose, Vollbildmodus): MapLibre mit swisstopo-Vektorkarte und Relief, Niederschlag als scharfe Flächen in den neun MeteoSwiss-Klassen.
- **Warnungen & Lift-Windprognose:**
  - Offizielle **MeteoSwiss-Wetterwarnungen** (via MeteoAlarm CAP, Stufe ≥ 2, ohne Tieflagen-Warnungen) und **SLF-Lawinenbulletin**.
  - Automatische Erkennung bei komplett **geschlossenem Skigebiet** (z. B. Sturmtag) sowie **Windrisiko-Einschätzung** pro Lift und für heute/morgen anhand von Böen, Exposition und Live-Wind.
  - **ÖV-Störungswarnung (06:00–10:30 Hinfahrt, 15:00–19:00 Rückfahrt):** Meldet Ausfälle oder Verspätungen (≥ 10 min) auf der ganzen Reise ab bzw. nach Münsingen, nur für das geöffnete Gebiet: Grindelwald-Wengen → Grindelwald Terminal und Lauterbrunnen, First → Grindelwald Firstbahn, Mürren-Schilthorn → Lauterbrunnen, Adelboden-Lenk → Adelboden Oey (Sillerenbahn).
- **SLF-Schneedaten:** Automatische IMIS-Stationen und Messfelder (gleiche Werte wie WhiteRisk) mit Gesamtschneehöhe, 24 h / 72 h Neuschnee, 24 h Trend-Sparkline und Lufttemperatur. Auf der Radarkarte zeigt «Schneehöhe» das SLF-Schneemodell der ganzen Schweiz als Flächen in den MeteoSchweiz-Klassen; Antippen zeigt die Schneehöhe an dieser Stelle.
- **Webcams:** Bildbetonte Karten und Vollbild-Viewer für Roundshot (360° drehbar + Tages-Archiv mit Zeitregler) und Feratel (Pinch-/Doppeltipp-Zoom).
- **Offline-fähig & gehärtet:** Service Worker (`sw.js`) mit Cache-First für versionierte Karten und Captive-Portal-Schutz, `localStorage`-Fallback für Funklöcher am Berg sowie strikte Content-Security-Policy (SHA-256 Script-Hashes, keine Inline-Event-Handler).

## Architektur & Datenpipeline

CoreLifts kommt komplett ohne Backend-Server, Datenbank oder Frontend-Build-Pipeline aus (`index.html`, `sw.js`, `manifest.json`, `assets/`).

Ein GitHub-Actions-Workflow (`.github/workflows/update.yml`) baut `site/data.json` mit `scripts/update.py` und deployt die statischen Dateien auf GitHub Pages (`corelifts.joelz.ch`):

| Quelle | Daten | Abruf-Takt |
|---|---|---|
| **Jungfraubahnen Live-JSON** & **adelboden-lenk.ch** | Anlagen, Pisten, Parks, Betriebszeiten, Schneehöhe | jeder Lauf (+ Jungfrau direkt im Browser alle 3 min) |
| **MeteoSwiss Open Data** (`data.geo.admin.ch`) | Lokalprognosen 48 h / 7 Tage (HTTP-Range auf ~33 MB CSVs) | alle ~3 h |
| **MeteoSwiss SwissMetNet** (`ogd-smn`) | Gemessene Temperatur Adelboden (10 min) für die "Jetzt"-Temperatur | jeden Lauf |
| **MeteoSwiss PRECIP Radar** (`rzc` 1 km HDF5 + Prognose) | Radarframes (-2 h) & Prognose (+12 h) als Flächen je MeteoSwiss-Klasse (Konturen, 0.1 km) | neue Frames jeden Lauf |
| **SLF Measurement API & Bulletin** (CC BY 4.0) | IMIS-Schnee-/Windstationen (ganze Schweiz in einer Abfrage), Messfelder, Lawinenstufe | Auto 30 min · Messfelder morgens · Bulletin bei `nextUpdate` |
| **Schneehöhenkarte** (SLF-Modell, MeteoSchweiz-Website; kein Open-Data-Angebot, abschaltbar mit `SNOWMAP_ON`) | Flächen je Tiefenklasse (1 km) in `snow.json` | einmal täglich, November bis Juni |
| **MeteoAlarm CAP** (MeteoSwiss) | Offizielle Naturgefahren-/Sturmwarnungen | alle 30 min |
| **transport.opendata.ch** (`/v1/connections`, `/v1/stationboard`) | Verbindungen Münsingen ↔ Skigebiet (Echtzeit-Verspätung je Teilstrecke) und Abfahrten der Umsteigebahnhöfe inkl. Ausfälle | 05:45–10:35 und 14:45–19:05 Schweizer Zeit |
| **Roundshot & Feratel** | Webcam-Bilder & 360°-Tagesarchiv | im Browser erst bei Bedarf |

**Ausfallsicherheit:**
- Scheitert eine Quelle oder liefert sie leere/fehlerhafte Daten, bleibt der letzte gute Stand aus `prev.json` erhalten und die App zeigt einen Hinweis («Veraltet»).
- Verliert ein Gebiet plötzlich mehr als die Hälfte seiner Anlagen oder Pisten, gilt bis zu 24 h der letzte vollständige Stand.
- Bleibt der Dateninhalt unverändert (< 30 min seit letztem Lauf), überspringt CI den GitHub-Pages-Deploy.
- **Lift-Zähler:** Zählt exakt die Anlagen in der Liste und kann daher leicht von der offiziellen Zahl der Jungfraubahnen abweichen.

> **Zeitplan-Hinweis:** Ein externer Timer (`cron-job.org`, `workflow_dispatch`, alle 15 min von 05:07 bis 21:52) startet den Job zuverlässig; der GitHub-Cron in `update.yml` dient als Reserve.

## Karte & Offline-Generatoren

Pro Gebiet wird ein 2.5D-Panorama aus demselben Blickwinkel wie der offizielle Pistenplan aus offenen Geodaten gerechnet:
- **Vektordaten (`scripts/geo.py` → `data/geo.json`):** Bahnen, Zahnradbahnen und Pisten (mit Schwierigkeit) aus OpenStreetMap / Overture Maps.
- **Radar-Landesgrenze (`scripts/radar_ch.py` → `assets/radar-ch.json`):** vereinfachte Schweizer Grenze aus swisstopo swissBOUNDARIES3D (nur Standardbibliothek). Karte & Relief der Radarkarte kommen live als swisstopo-Vektorkacheln, MapLibre GL liegt unter `assets/maplibre/` (BSD-3).
- **Panoramen (`scripts/panorama.py` → `assets/pano-*.webp` & `assets/pano-*.json`):** Tag-/Nacht-Renderings aus Terrarium Terrain Tiles & ESA WorldCover sowie projizierte Koordinaten für Linien, Orte, Gipfel, Webcams und SLF-Stationen (`python scripts/panorama.py stations`).
- Die Generatoren laufen nur lokal bei Bedarf (`pip install numpy scipy pillow requests pyarrow shapely networkx rasterio`) — niemals in CI (`requirements.txt` enthält nur `requests`).

## Entwicklung & Tests

```bash
# Python-Tests (Datenpipeline, Parser, Sicherheits- & Fallback-Guards)
python -m unittest discover -s tests -v

# App- & Service-Worker-Tests (reine Node-Bordmittel, keine npm-Pakete)
node --test tests/app.test.mjs
```

Die Python-Tests laufen vor jedem automatischen Deploy, die Node-Tests (inkl. CSP-Hash-Prüfung) bei jedem Push auf `main`.
