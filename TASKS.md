# CoreLifts — Tasks & Backlog

Geplante Aufgaben für die Weiterentwicklung von CoreLifts. Jeder Task ist auch als GitHub Issue verlinkt.

## Daten & Features

- [x] **SBB-API: ÖV-Störungswarnung Münsingen ↔ Skigebiet** ([#14](https://github.com/godinezjoel/CoreLifts/issues/14))
  - Serverseitig über `transport.opendata.ch/v1/connections` (Münsingen → Grindelwald Terminal, Grindelwald Firstbahn, Lauterbrunnen, Adelboden Oey; abends umgekehrt) plus `/v1/stationboard?showCancelled=1` der Umsteigebahnhöfe für Ausfälle. Angezeigt nur fürs geöffnete Gebiet, morgens 06:00–10:30 (Hinfahrt) und abends 15:00–19:00 (Rückfahrt).

- [x] **Wetterwarnungen & Prognose-Algorithmus für Lifte / Gebietsschliessungen** ([#15](https://github.com/godinezjoel/CoreLifts/issues/15))
  - Offizielle MeteoSwiss-Wetterwarnungen via MeteoAlarm CAP JSON (Stufe ≥ 2, ohne Lawinen/Tieflagen), automatische Gebietsschliessungs-Erkennung (`areaClosed`) und Windrisiko-Prognose pro Lift sowie Tages-/Morgen-Einschätzung (`liftRisk` / `areaWindForecast`).

- [x] **Snowparks auf der Karte (First, Schilthorn, GMP)** ([#18](https://github.com/godinezjoel/CoreLifts/issues/18))
  - Instagram-Einbindung bewusst verworfen; stattdessen saubere Snowpark-Marker (Freestyle-Skifahrer-Icon) mit Park-Status & Zubringer-Lift für Park Oberjoch (First), Pända Snowpark & Snowpark Birg (Mürren-Schilthorn) und Gran Masta Park (Adelboden-Lenk).

- [x] **Genauere Schneedaten prüfen** ([#19](https://github.com/godinezjoel/CoreLifts/issues/19))
  - Erweiterte Adelboden-Lenk-BBox (`TRU2`, `LAU2`, `ADE2` als Hauptstation, `TRU1` 3088 m Wind übersprungen) und 72-h-Neuschnee (`hn3`) in `scripts/update.py` sowie im Wetter-Tab und Stations-Detailblatt.

## UI & UX

- [x] **Webcam-UI überarbeiten** ([#16](https://github.com/godinezjoel/CoreLifts/issues/16))
  - Bildbetonte 16:9-Karten ohne Text-Overlay, kompakter Glass-Footer und Full-Bleed-Viewer mit Kamera-Umschalter, 360°-Pan-Indikator, Tages-Archiv und Pinch-/Doppeltipp-Zoom.

- [x] **Radar-UI überarbeiten (grösser auf dem Handy)** ([#17](https://github.com/godinezjoel/CoreLifts/issues/17))
  - Grössere mobile Radar-Bühne, voller Desktop-Kartenbereich, «Jetzt»-Schnellsprung und Vollbild-Modal (`<dialog id="radv">`).

## Qualität, Infrastruktur & Doku

- [x] **Security- & Performance-Checks mit Subagents** ([#20](https://github.com/godinezjoel/CoreLifts/issues/20))
  - Strikte CSP mit SHA-256 Script-Hashes (`worker-src 'self'`), XSS-/Redirect-/Prototype-Schutz, gehärtete `sw.js` & CI-Permissions, HTTPS-only + Größenlimits + begrenzte HDF5-Dekomprimierung in `update.py`, Batterie-/Canvas-/Caching-Optimierungen und erweiterte Tests (beide Auditor-Subagents approved).

- [x] **Custom Domain an `joelz.ch` anbinden** ([#22](https://github.com/godinezjoel/CoreLifts/issues/22))
  - `CNAME` (`corelifts.joelz.ch`) angelegt, in `.github/workflows/update.yml` (mit Fallback auf `github.io` für `prev.json`), `index.html` (`canonical`/`og:*`) und `README.md` aktualisiert.

- [x] **GitHub-Repo `README.md` überarbeiten** ([#21](https://github.com/godinezjoel/CoreLifts/issues/21))
  - `README.md` mit neuer URL (`https://corelifts.joelz.ch/`), allen neuen Features, Datenquellen-Tabelle, Architektur und Testbefehlen aktualisiert.
