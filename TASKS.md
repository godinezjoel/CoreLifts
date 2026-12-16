# CoreLifts — Tasks & Backlog

Geplante Aufgaben für die Weiterentwicklung von CoreLifts. Jeder Task ist auch als GitHub Issue verlinkt.

## Daten & Features

- [ ] **SBB-API: ÖV-Störungswarnung am Morgen** ([#14](https://github.com/godinezjoel/CoreLifts/issues/14))
  - Prüfen, ob eine SBB- bzw. Schweizer ÖV-API (z. B. `opentransportdata.swiss`, `transport.opendata.ch`) serverseitig in `scripts/update.py` eingebunden werden kann.
  - Warnung anzeigen, wenn der Zug ab **Interlaken Ost** Richtung **Grindelwald** oder **Lauterbrunnen** (BOB) ausfällt, stark verspätet ist oder eine Störung hat.
  - Nur am Morgen während der Anreisezeit aktivieren/anzeigen.

- [ ] **Wetterwarnungen & Prognose-Algorithmus für Lifte / Gebietsschliessungen** ([#15](https://github.com/godinezjoel/CoreLifts/issues/15))
  - Prüfen, ob offizielle Wetterwarnungen (z. B. MeteoSwiss Naturgefahren / Sturmwarnungen) angezeigt werden können.
  - Klarer Hinweis, falls ein Skigebiet komplett geschlossen ist (z. B. wegen Sturm/Wind).
  - Feingranularen Prognose-Algorithmus entwerfen/evaluieren, der anhand der Wetterdaten (Wind, Böen, Exposition, Niederschlag etc.) berechnet bzw. einschätzt, ob die Lifte heute voraussichtlich öffnen oder geschlossen bleiben.

- [ ] **Instagram Stories der Snowparks (First, Schilthorn, GMP)** ([#18](https://github.com/godinezjoel/CoreLifts/issues/18))
  - Prüfen, ob und wie Instagram Stories der Parks auf **First**, **Schilthorn** und **GMP (Gran Masta Park)** eingebunden oder angesehen werden können (Machbarkeit, API-/ToS-Grenzen im Zero-Server-Setup, ggf. Alternativen wie Deep-Links).

- [ ] **Genauere Schneedaten prüfen** ([#19](https://github.com/godinezjoel/CoreLifts/issues/19))
  - Evaluieren, ob noch genauere/detailliertere Schneedaten verfügbar sind (zusätzliche SLF-/IMIS-Stationen, manuelle Stationen, Neuschnee/Höhenstufen/Schneequalität) und sauber in `scripts/update.py` integriert werden können.

## UI & UX

- [ ] **Webcam-UI überarbeiten** ([#16](https://github.com/godinezjoel/CoreLifts/issues/16))
  - Layout, Übersichtlichkeit, Vollbild-/360°-Ansicht und Touch-Bedienung im Webcams-Tab nach `DESIGN.md` verbessern.

- [ ] **Radar-UI überarbeiten (grösser auf dem Handy)** ([#17](https://github.com/godinezjoel/CoreLifts/issues/17))
  - Niederschlagsradar-Ansicht insbesondere auf mobilen Geräten grösser und übersichtlicher darstellen sowie Bedienung (Timeline/Steuerung) optimieren.

## Qualität, Infrastruktur & Doku

- [ ] **Security- & Performance-Checks mit Swarm-Agents** ([#20](https://github.com/godinezjoel/CoreLifts/issues/20))
  - Umfassende Prüfung von Security (XSS/`esc()`, externe Feeds, CSP, GitHub-Actions-Sicherheit) und Performance (Ladezeit, `data.json`-Grösse, Service Worker, 60fps-Gesten, Batterie) mithilfe von Swarm-Agents.

- [ ] **Custom Domain an `joelz.ch` anbinden** ([#22](https://github.com/godinezjoel/CoreLifts/issues/22))
  - Eigene URL unter `joelz.ch` für GitHub Pages einrichten (DNS-Records, `CNAME`, HTTPS, Pfade in `manifest.json`, `sw.js`, `.github/workflows/update.yml` und `README.md` prüfen).

- [ ] **GitHub-Repo `README.md` überarbeiten** ([#21](https://github.com/godinezjoel/CoreLifts/issues/21))
  - `README.md` aktualisieren und aufwerten (Features, Architektur, neue URL nach Anbindung an `joelz.ch`, ggf. Screenshots).
