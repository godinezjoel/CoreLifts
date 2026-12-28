# CoreLifts — Design System & UI Guidelines

CoreLifts is an **Operate-mode**, mobile-first Swiss ski status app readable in bright alpine daylight and at night. Every visual decision favors instant scannability, monochrome restraint, and tactile clarity over decoration.

---

## 1. Visual Direction

- **Dark glass over the sky:** White text on translucent dark glass (`rgba(15,23,42,.38)` to `.82`, blurred) above a full-screen sky that follows the real time of day and the current weather. There is one theme; only the map (day and night image), piste colours and labels change with sunset.
- **Layout (phone `< 900px`, desktop `≥ 900px`):** The map fills the screen. Phone: resort picker + weather button on top, status chips below, zoom controls bottom-right, floating glass tab bar (Karte, Wetter, Webcams) at the bottom, details in a bottom sheet. Desktop: picker top-left, glass tabs top-centre, weather button top-right, details in a 360px right panel. The weather tab shows the moving sky for the current condition; webcams are a 1/2/3-column grid with a large viewer.
- **One accent color:** Ice blue (`#7DD3FC`, lighter `#BAE6FD`) for focus, fresh snow, snow stations and forecast parts. Yellow (`#FDE68A`) for warnings and outdated data, soft coral (`#FCA5A5`) only for severe storm/closure alerts (never for closed lift lines).
- **No emojis:** All weather, snow, wind, and UI indicators use authored monochrome SVG icons on a consistent `24×24` viewBox with `1.75px` rounded strokes.
- **No eyebrows:** Never place uppercase tracked-out kicker/eyebrow labels above headings or groups. Use sentence case and weight/size hierarchy instead.
- **Map:** Clean front-facing 2.5D alpine panorama per resort (looking straight at the mountain skyline against a calm matching sky, zero orthophoto noise) rendered natively for day (bright snow, soft slate rock, muted sage forests) and night (moonlight slate) from real elevation/landcover data and exact `data/geo.json` lift/piste coordinates, plus peak, village, and clickable webcam markers. Desktop (`≥ 900px`) shows lifts, lift names, pistes, numbers, landmarks, and webcam markers immediately; mobile (`< 900px`) shows clean lift lines only in overview and smoothly reveals lift names, pistes, numbers, and webcam markers when zooming in (`≥ 1.35×`). Lifts use green (open), amber (prep), or grey dashed (closed) with `✓`/`✕`/`◐` symbols; red is reserved for intermediate pistes. If sections sharing a piste number differ, the piste is drawn neutral slate with a “teilweise” badge, never in its open colour. SLF snow stations are small round snowflake markers, always visible (also in the phone overview); tapping one opens its snow depth in the sheet.

---

## 2. Color System

| Token | Value | Role |
| --- | --- | --- |
| `--bg` | `#162233` | Page background, splash, theme colour |
| `--glass` | `rgba(15,23,42,.38)` | Cards, navigation, buttons over the sky |
| `--surface-hi` | `rgba(15,23,42,.82)` | Sheet and panel |
| `--tile` | `rgba(255,255,255,.09)` | Tiles inside sheets |
| `--line` / `--line-2` | white at 20 % / 12 % | Borders and dividers |
| `--ink` / `--ink-2` / `--ink-3` | white at 100 / 86 / 72 % | Text, secondary text, hints |
| `--acc` | `#7DD3FC` | Focus ring, accents |
| `--p-easy` / `--p-intermediate` / `--p-advanced` | blue / red / black (lighter at night) | Open pistes only |
| `--p-off` | `#7D8691` | Closed pistes, dashed |
| `--p-mix` | `#64748B` (night `#A3B0C2`) | Pistes with a “teilweise” badge |
| Lift status | `#2E9E5B` / `#D99A1E` / `#8A929C` | Lines on the map: open / in preparation / closed. Badges use the darker `#15803D` / `#B45309` / `#5F6873`, always with `✓` / `◐` / `✕` |

**Rules:**
- Never introduce additional brand or decorative colors.
- Text keeps at least 4.5:1 on every sky; `--scrim-sky` darkens bright skies for this.
- Cards use a `1px` light border and background blur; stronger shadows only on floating elements (menu, sheet, dialog).
- Never use one-sided accent bars (`border-left: 3px solid ...`) on rounded cards.

---

## 3. Typography

- **One font family:** `-apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", system-ui, "Segoe UI", Roboto, sans-serif` (zero external font CDNs).
- **Tabular numerals:** Apply `font-variant-numeric: tabular-nums` on every count, temperature, snow depth, wind speed, and timestamp so columns align vertically.
- **Line height:** `1.45` for body/notes, `1.2` for compact data rows, `1.1` for display metrics.

| Role | Size | Weight | Tracking |
| --- | --- | --- | --- |
| App title (`h1`) | `19px` | `700` | `-0.02em` |
| Section heading (`h2`) | `16px` | `600` | `-0.015em` |
| Hero metric (open lifts, temp) | `24px` | `700` | `-0.025em` |
| Body / lift row | `14.5px` | `500` | `0` |
| Group label (`h3`) | `13px` | `600` | `0` (sentence case, no uppercase) |
| Meta / elevation / forecast header | `12px` | `500` | `0` |

---

## 4. Spacing, Radii & Layout Grid

- **4px base scale:** `4px`, `8px`, `12px`, `16px`, `20px`.
- **Restrained border-radius:** `6–8px` for tiles, chips and small controls, `10px` for map buttons, `14–16px` for cards and dialogs, fully round only for the navigation, markers and round buttons.
- **Touch targets:** All interactive buttons, rows, and `<summary>` headers are at least `44px` tall; smaller visible buttons get an invisible hit area.
- **Responsive grid (phone-first):**
  - **Phone (`< 900px`):** Full-screen map, top bar (resort picker + weather button), status chips, floating glass tab bar at the bottom, details and the lift list in a bottom sheet. `16px` side margins, iOS safe areas respected.
  - **Desktop (`≥ 900px`):** Full-screen map, resort picker top-left, glass tabs top-centre, weather button top-right, details and the lift list in a `360px` right panel. Weather caps at `920px`, webcams at `1200px` (2–3 columns). `24px` side margins.

---

## 5. Icons & Weather/Snow Presentation

- **Unified SVG icon set:** All weather icons (sun, moon, partly cloudy day/night, overcast, fog, rain, snow, sleet, thunderstorm) and UI icons (chevron, close) are crisp `24×24` inline SVGs with `stroke="currentColor"`, `stroke-width="1.75"`, `fill="none"`.
- **Apple Weather–inspired density:**
  - **Weather:** Compact elevation rows (mountain → valley) with SVG icon, crisp tabular temperature, and wind/gusts; hourly strip for 24 hours, 7-day list and the radar player. The radar map follows the MeteoSwiss precipitation map: light Switzerland with white border on dark surroundings, swisstopo relief, rain in the nine MeteoSwiss classes (`#9E849A` 0.2–1, `#2A00FA` 1–2, `#2A933B` 2–4, `#49FF36` 4–6, `#FCFF2D` 6–10, `#FACA1E` 10–20, `#F87C00` 20–40, `#F70C00` 40–60, `#AC00DB` > 60 mm/h) and a thin stepped scale under the slider with the current class outlined. Radar, snow depth and the webcam viewer share one bottom panel: name and time on the left, the value large on the right. These radar colours are data colours and do not follow the piste rule (red = intermediate).
  - **Snow:** Proportional monochrome depth bar per SLF station (scaled to the region's deepest snowpack) paired with total `cm` and accent `+X cm` fresh snow.
  - **Lifts & Pistes:** Status conveyed by a coloured badge with a symbol (green `✓` open, amber `◐` prep, grey `✕` closed; never red), closing time (`bis HH:MM` / `noch X min`) on open lifts, and a 2×2 summary (lifts, piste km, snow, avalanche level).

---

## 6. Motion

- **Fast, purposeful transitions (`150–200ms`, `cubic-bezier(0.22, 1, 0.36, 1)`):**
  - Chevron rotation and subtle card content reveal when expanding `<details>` or the lift card.
  - Active segmented-tab switch and subtle button press feedback (`transform: scale(0.985)`).
  - Shimmer placeholder only while webcam previews load.
  - First-visit splash (logo, ridge and lift line) covers real map loading only: it leaves as soon as the map is ready, after 2.5 s at the latest, and is skipped on later visits.
- **Map and webcam viewer (phone):** grow out of their tile (`360ms`, `cubic-bezier(.32, .72, 0, 1)`) and shrink back (`420ms`, `cubic-bezier(.4, 0, .1, 1)`); switching radar and snow cross-fades in `360ms` while the switch and panel glide.
- **Pages and resorts:** a new page slides in `24px` from the side of its tab while the old one fades out (`160ms`); webcam ‹ › does the same. Pages arrive in `360ms`, `cubic-bezier(.32, .72, 0, 1)`. Between resorts the old mountains stay until the new image is ready, then both cross-fade in place (`420ms`): lift lines and names leave first and return last. Lists fade through.
- **Sky:** still on the map, about 15 fps in the weather tab (rain and snow 30 fps), stopped behind the webcam viewer and in the background.
- **Direct manipulation:** On phones the bottom sheet follows the finger and closes when swiped down (only while its content is scrolled to the top; otherwise it scrolls). The nav pill follows a sideways drag and opens the nearest tab on release. Taps, the close button and `Escape` keep working.
- **Respect `prefers-reduced-motion: reduce`** by disabling all animations and transitions.
