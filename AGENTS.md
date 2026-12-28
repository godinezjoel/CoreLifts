# CoreLifts — Agent & Architecture Guide

Read this before editing anything. This app is intentionally small, fast, and zero-server. Keep it that way.

## 1. Architecture Boundaries

- **No backend server, no database, no bundler/framework** unless the user explicitly asks to migrate.
- **Static frontend** (`index.html` + `assets/` + `sw.js` + `manifest.json`) deployed to GitHub Pages.
- **Single build script** (`scripts/update.py`) run by GitHub Actions (`.github/workflows/update.yml`) to produce `site/data.json` and `site/snow.json` (snow depth areas).
- **Offline map generators** (`scripts/geo.py`, `scripts/panorama.py`, `scripts/radar_ch.py`) run locally on demand only — never in CI, and never add their heavy deps (`numpy`, `pyarrow`, `shapely`, `rasterio`) to `requirements.txt`.
- **Minimal dependencies:** keep `requirements.txt` as tiny as possible (prefer Python stdlib). Do not add npm packages or build pipelines. The one vendored library is MapLibre GL (`assets/maplibre/`, official dist files, BSD-3), loaded only by the radar; update it by replacing the files and the `?v=` in `RAD_ML`/`RAD_CSS`.

## 2. Data Pipeline Rules (`scripts/update.py` & `.github/workflows/update.yml`)

- **Never wipe good cached data:** Every upstream parser (`lifts`, `slf`, `weather`) must raise an error if it gets empty or structurally broken data, so `main()` preserves the previous `prev.json` snapshot and sets `"ok": false`.
- **Server-side fetching, one exception:** The browser may fetch the Jungfrau lift feed directly (`loadLive()`: on open and every 3 min while visible, no retries). It only overlays status, km and the last-change time onto `data.json` by lift/piste `id`; if fewer than 80 % of the ids match, `data.json` wins. Never fetch other lift, snow, or weather APIs from the browser. Webcam images also load from external hosts, and the radar map loads swisstopo vector tiles (`vectortiles.geo.admin.ch`, base map + relief, no key) which `sw.js` keeps in its own cache (`cl-tiles`, at most `TILE_BYTES`; least recently used detail tiles are evicted first, the overview zooms last and the tile just loaded never; tiles are stamped with `x-cl-at` (fetched), `x-cl-used` (updated at most daily) and `x-cl-size` because swisstopo does not expose `Date`, and refreshed after 30 days). Radar data itself always comes from `data.json`.
- **Respect bandwidth & rate limits:**
  - MeteoSwiss CSVs are ~33 MB each. Use HTTP byte-range requests (with streaming fallback) and reuse recent runs instead of downloading 130+ MB every hour.
  - Fetch each source only when it is due: lifts, new radar frames and the MeteoSwiss station reading (Adelboden, ~15 KB) every run, automatic SLF stations every 30 min (one bulk `imis/measurements` request for all of Switzerland, never one request per station; ~370 KB gzip / 3.4 MB raw), manual SLF stations of the own areas in the morning only, the snow depth map once a day (from 7:00 a 2 KB version check at most every 30 min until today's map is there), weather every 3 h, the avalanche bulletin at its `nextUpdate` (else every 2 h), season dates daily.
  - Skip deploying GitHub Pages when the data payload (excluding pure fetch times, see `_payload`) has not changed.
- **No undocumented schema guessing:** Verify live API/feed shapes before changing parsers, and keep fixture/unit tests in `tests/` covering edge cases.

## 3. Frontend & UX Rules (`index.html` & `DESIGN.md`)

- **Follow `DESIGN.md`:** Dark glass surfaces over a day/night sky, single accent (`#7DD3FC`), one system font, restrained radii, no emojis (authored SVG icons only), no uppercase eyebrows, phone-first responsive grid.
- **Measured "now" temperature:** Where an open station sits near a forecast point at a similar height (`WX_OBS` in `update.py`), `wxFix()` replaces the forecast in the hour of the measurement and fades the difference out over 6 h. Readings older than 90 min or more than 8° off are ignored. The weather tab shows no extra label for this.
- **Operating hours win over the feed:** Upstream keeps reporting lifts as open after closing time. `applyHours()` shows them closed after their closing time, and before opening while the status is still from the previous day. Lifts without their own times close with the area's hours; only trains stay as reported. Keep lift times per area (`stamp` = last upstream change, `ts`/`ad_ts` = last check).
- **Lift status comes first:** Full-screen map is the home screen; the lift summary chip (`x/y Lifte offen`) sits directly under the resort picker and opens the full lift list (bottom sheet on phones, right panel on desktop). Weather and Webcams are separate tabs in the floating glass nav. Keep the map clean without a legend, and keep lift labels pinned to fixed map coordinates so they don't jump when panning.
- **Train and bus alert:** A cancellation or delay shows as a slim solid bar (`#tr`: coral = cancelled, yellow = delayed) above the lift summary chip. It says what happened, the planned time and from where to where, never the line name. ✕ shrinks it to a chip; a different disruption opens it again.
- **Color & accessibility (WCAG AA by day and by night):**
  - **Red is reserved for intermediate pistes.** Closed lifts must be **grey / dashed**, never solid red.
  - **Never rely on color alone** for open/closed/prep status — always pair with a symbol (`✓` / `✕` / `◐`) or text label.
  - **Glove-friendly targets:** Interactive rows and buttons must be at least **44 px** tall (small visible buttons get an invisible `::after` hit area).
  - **Valid semantics:** Put `<button>` inside `<li>` (never `<li role="button">` directly inside `<ul>`). Wrap page content in `<main>`. Always give icon/image links accessible names (`aria-label`).
  - **Dark-mode contrast:** Verify text contrast ≥ 4.5:1 (e.g., use `#f87171` rather than `#dc2626` for red text on dark backgrounds).
- **Map gestures & 60fps smoothness:**
  - Never call `setPointerCapture` in `pointerdown` — defer until drag exceeds 6 px so clicks/taps still reach lift targets.
  - Attach `pointerup` and `pointercancel` to `window` (not `svg`), ignore non-left mouse clicks (`e.button > 0`), and guard handlers with `if (!PANO[cur]) return;`.
  - **Battery:** The sky is still on the map; only rain and snow move there (30 fps). It moves in the weather tab (about 15 fps, rain and snow 30 fps), and everything stops behind the webcam viewer.
  - **Labels:** They live in `#labs`, outside the scaled `#world`, so text stays sharp. Which labels show depends only on the zoom level, never on the visible section, so nothing pops in or out while panning.
  - Do not rebuild the entire `svg.innerHTML` just to highlight/unhighlight a selected lift when toggling attributes/classes suffices.
- **Snow depth view:** The radar card switches between «Niederschlag» and «Schneehöhe» (no «Schweiz/Gebiet» switch). Schneehöhe shows the SLF snow model as filled 1 km areas in the MeteoSwiss classes and colours (`SN_BRK`, `SN_COL`), never station dots and never our own interpolation. Tapping an area shows its reported depth («am Berg»), tapping elsewhere the depth class at that spot. With a mouse in fullscreen the cursor itself is the measuring point (`radHover()`) and the panel follows live. The areas live in `snow.json` (same ring format as the radar), loaded only when the view opens; `data.json` carries just `snowmap` (`t` = time of the map, `ver`, `ts` = last check, `off` = out of season, July to October).
- **Radar and snow share one design:** same area labels (`.rad-res`, only the selected one keeps its name below `RAD_FAR`), same panel (`radPanel()`: name left, value right, colour scale with the current class marked) and the same dark surfaces (`--dock`). No resort pill, no «Jetzt» button; zoom buttons on desktop only. The time slider moves continuously (`step="any"`) and snaps to a frame on release; its width and the panel height must not change while dragging. The webcam viewer uses the same panel; cameras without a 360° archive are marked «Nur Bild».
- **Map transitions:** On phones the map and webcams grow out of their tile and shrink back (`showDlg()`/`shutDlg()`). The camera uses the same curve and duration as the frame, and the map moves back into the tile *before* the dialog closes, so no empty frame shows. Switching views fades a still image of the old map (`radSnap()`/`radSwap()`). Pages slide via `slideTab()` (the old view keeps `.out` until it has faded), resorts cross-fade in `switchArea()` (`swapMap()` keeps an inert copy of the old map until the new image is decoded, so no empty sky shows; copies must sit after the originals because they share ids); both must survive fast repeated taps. Everything is skipped with `prefers-reduced-motion`.
- **Snow map source:** `update.py` takes the areas from the MeteoSwiss website (`SNOWMAP_URL`). This is **not** a documented open data product and reuse permission is unresolved: keep the visible SLF / MeteoSchweiz links under the map, never fetch it from the browser, and set `SNOWMAP_ON = False` to remove the view if anyone objects. Unknown colours, legend or contour formats raise; the last good map then stays up to 3 days.
- **Radar (MeteoSwiss look):** MapLibre map with a light Switzerland (`assets/radar-ch.json`) on dark surroundings, swisstopo relief over the rain, area outside the radar crop dimmed. `update.py` traces each 1 km frame into non-overlapping shapes per MeteoSwiss class (`RADAR_THRESH`: 0.2/1/2/4/6/10/20/40/60 mm/h, colours `RAD_COL`); every contour is simplified once and shared by both neighbouring classes, so neighbouring classes meet on the same line (only where two contours lie closer than the simplification tolerance can they cross slightly). Each frame stays under `RADAR_MAX_BYTES`: stronger simplification first, then tracing on coarser grids (`RADAR_GRIDS`, block maximum: heavy cells stay visible but look larger on coarse grids); grids with more than `RADAR_MAX_CROSSINGS` contour crossings are skipped to keep CI fast. Rain areas too small for the 0.1 km encoding are drawn as a 0.6 km diamond (`_radar_dot`), so even a single-pixel storm core stays; only tiny dry holes vanish. Values exactly on a threshold belong to the higher class. Snow is not drawn on the map; for forecast frames the resort line still says «Schnee». Re-rendering the weather tab keeps the shown radar time and playback (`radPick`, `rad.t`; `0` = follow «Jetzt»).
- **Offline & mobile reception:**
  - Use `fetch("data.json", { cache: "no-cache" })` (ETag/304) every 3–5 min, never `cache: "no-store"` with `?t=Date.now()` every 60 s.
  - Keep `localStorage` data caching + Service Worker shell caching working so dead zones on the lift never show a blank page.
  - Remember the user's selected area in `localStorage`.
  - No external render-blocking font CDNs (prefer `system-ui` or self-hosted subsetted fonts).
- **Security:** Escape every upstream string with `esc()` before inserting into HTML. Never inject unescaped text into `innerHTML`.

## 4. Verification Before Finishing

- Run `python3 -m unittest discover -s tests -v` — all tests must pass using only stdlib + `requirements.txt`.
- Run `node --test tests/app.test.mjs` (Node built-ins only, no npm packages). It reads functions straight from `index.html` and `sw.js`; extend it when you change status, piste, closing-time or caching logic.
- Keep diffs small and focused; delete dead code and unused JSON/CSS fields instead of leaving them behind.
