# CoreLifts — Design System & UI Guidelines

CoreLifts is an **Operate-mode**, mobile-first Swiss ski status app designed for bright alpine daylight readability. Every visual decision favors instant scannability, monochrome restraint, and tactile clarity over decoration.

---

## 1. Visual Direction

- **Light-mode monochrome first:** Warm paper background (`#FAFAF8`), map ground `#E9E9E6`, white surfaces, hairline borders (`#E3E3E0`) and charcoal ink (`#1C1C1C`). Dark mode mirrors this (`#121211` / `#1E1E1D` / `#F2F2EF`).
- **Layout (phone `< 900px`, desktop `≥ 900px`):** The map fills the screen. Phone: resort picker + weather button on top, status chips below, zoom controls bottom-right, floating glass tab bar (Karte, Wetter, Webcams) at the bottom, details in a bottom sheet. Desktop: picker top-left, glass tabs top-centre, weather button top-right, details in a 360px right panel. The weather tab uses a flat, condition-coloured sky with white text; webcams are a 1/2/3-column grid with a large viewer.
- **One accent color:** Alpine blue (`#0b66c3`) reserved strictly for interactive focus, fresh-snow highlights, and links — never decorative washes or gradients.
- **No emojis:** All weather, snow, wind, and UI indicators use authored monochrome SVG icons on a consistent `24×24` viewBox with `1.75px` rounded strokes.
- **No eyebrows:** Never place uppercase tracked-out kicker/eyebrow labels above headings or groups. Use sentence case and weight/size hierarchy instead.
- **Map:** Clean front-facing 2.5D alpine panorama per resort (looking straight at the mountain skyline against a calm matching sky, zero orthophoto noise) rendered natively for light (`#F2F4F7` sky, bright snow, soft slate rock, muted sage forests) and dark (`#14171A` sky, moonlight slate) modes from real elevation/landcover data and exact `data/geo.json` lift/piste coordinates, plus peak, village, and clickable webcam markers. Desktop (`≥ 900px`) shows lifts, lift names, pistes, numbers, landmarks, and webcam markers immediately; mobile (`< 900px`) shows clean lift lines only in overview and smoothly reveals lift names, pistes, numbers, and webcam markers when zooming in (`≥ 1.35×`). Lifts use green (open), amber (prep), or grey dashed (closed) with `✓`/`✕`/`◐` symbols; red is reserved for intermediate pistes. If sections sharing a piste number differ, the piste is drawn neutral slate with a “teilweise” badge, never in its open colour. SLF snow stations are small round snowflake markers, always visible (also in the phone overview); tapping one opens its snow depth in the sheet.

---

## 2. Color System

| Token | Hex | Role | Contrast |
| --- | --- | --- | --- |
| `--bg` | `#FAFAF8` | Page canvas | — |
| `--surface` | `#ffffff` | Primary card & active tab thumb | — |
| `--surface-2` | `#eef0f2` | Segmented control track, snow depth track, skeleton | — |
| `--line` | `#e2e5e9` | 1px hairline card borders & internal dividers | — |
| `--ink` | `#111418` | Primary headings, temperatures, lift names | 18.2:1 on white |
| `--ink-2` | `#59616b` | Secondary metadata, elevations, closed lift names | 6.2:1 on white (WCAG AA) |
| `--ink-3` | `#838c96` | Tertiary hints, past forecast slots | Large / muted only |
| `--acc` | `#0b66c3` | Single accent: focus rings, links, fresh snow (`+cm`) | 5.7:1 on white (WCAG AA) |
| `--ok` | `#16a34a` | Open lift/piste status dot & progress bar | Functional status |
| `--no` | `#dc2626` | Severe wind (≥ 80 km/h) and errors only; never lift status (red belongs to intermediate pistes) | 4.8:1 on white |
| `--pre` | `#b45309` | Prep status dot, wind warning (60–79 km/h), < 30 min closing | 5.0:1 on white |

**Rules:**
- Never introduce additional brand or decorative colors.
- Elevation is declared **once**: cards use a crisp `1px solid var(--line)` border (no heavy drop shadows). Only the active segmented-control thumb uses a subtle `0 1px 2px rgba(17,20,24,.08)` lift.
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
- **Restrained border-radius:**
  - `--r-lg: 10px` — map container & top-level cards
  - `--r-md: 6px` — segmented control track, inner stat tiles, webcam thumbnails
  - `--r-sm: 4px` — active tab thumb, avalanche badge, wind pill
- **Touch targets:** All interactive buttons, rows, and `<summary>` headers are at least `44px` tall.
- **Responsive grid (phone-first):**
  - **Phone (`< 900px`):** Full-screen map, top bar (resort picker + weather button), status chips, floating glass tab bar at the bottom, details and the lift list in a bottom sheet. `16px` side margins, iOS safe areas respected.
  - **Desktop (`≥ 900px`):** Full-screen map, resort picker top-left, glass tabs top-centre, weather button top-right, details and the lift list in a `360px` right panel. Weather caps at `920px`, webcams at `1200px` (2–3 columns). `24px` side margins.

---

## 5. Icons & Weather/Snow Presentation

- **Unified SVG icon set:** All weather icons (sun, moon, partly cloudy day/night, overcast, fog, rain, snow, sleet, thunderstorm) and UI icons (chevron, close) are crisp `24×24` inline SVGs with `stroke="currentColor"`, `stroke-width="1.75"`, `fill="none"`.
- **Apple Weather–inspired density:**
  - **Weather:** Compact elevation rows (mountain → valley) with SVG icon, crisp tabular temperature, and wind/gusts; collapsible 3-hour forecast grid (`09–12`, `12–15`, `15–18`, `mm`).
  - **Snow:** Proportional monochrome depth bar per SLF station (scaled to the region's deepest snowpack) paired with total `cm` and accent `+X cm` fresh snow.
  - **Lifts & Pistes:** Status conveyed by a coloured badge with a symbol (green `✓` open, amber `◐` prep, grey `✕` closed; never red), closing time (`bis HH:MM` / `noch X min`) on open lifts, and a 2×2 summary (lifts, piste km, snow, avalanche level).

---

## 6. Motion

- **Fast, purposeful transitions (`150–200ms`, `cubic-bezier(0.22, 1, 0.36, 1)`):**
  - Chevron rotation and subtle card content reveal when expanding `<details>` or the lift card.
  - Active segmented-tab switch and subtle button press feedback (`transform: scale(0.985)`).
  - Shimmer skeleton during cold network load only.
  - First-visit splash (logo, ridge and lift line) covers real map loading only: it leaves as soon as the map is ready, after 2.5 s at the latest, and is skipped on later visits.
- **Respect `prefers-reduced-motion: reduce`** by disabling all animations and transitions.
