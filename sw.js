const CACHE = "cl-v34";
// swisstopo-Kacheln der Radarkarte: eigener Cache, überlebt Versionswechsel, höchstens TILE_BYTES gross (Reliefkacheln
// bis ~600 KB). Nach TILE_AGE wird eine Kachel im Hintergrund erneuert. Ladezeit (x-cl-at), letzte Nutzung (x-cl-used,
// höchstens einmal pro TILE_TOUCH nachgeführt) und Grösse stehen in eigenen Kopfzeilen, weil swisstopo «Date» nicht
// für die Seite freigibt.
const TILES = "cl-tiles", TILE_BYTES = 15e6, TILE_AGE = 30 * 864e5, TILE_HOST = "vectortiles.geo.admin.ch";
const TILE_TOUCH = 864e5, TILE_OVERVIEW = 7; // bis zu dieser Zoomstufe (Übersicht der Schweiz) zuletzt löschen
// Beim Versionswechsel übernommene Dateifamilien; alles andere (z. B. gelöschte Dateien) bleibt zurück
const KEEP = /\/assets\/(pano-|sky-|icon-|logo\.|maplibre\/|radar-ch\.json)/;
const SHELL = ["./", "./manifest.json", "./assets/icon-180.png", "./assets/logo.png"];
const scopeOf = () => (self.registration && self.registration.scope) || (location.origin + "/");

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil((async () => {
    // Nur eigene CoreLifts-Caches (cl-*) migrieren und aufräumen — nie fremde Repos auf derselben Origin löschen
    const now = await caches.open(CACHE), assetRoot = new URL("assets/", scopeOf()).href;
    for (const k of (await caches.keys()).filter(k => k.startsWith("cl-") && k !== CACHE && k !== TILES)) {
      const old = await caches.open(k);
      for (const q of await old.keys()) {
        if ((q.url.startsWith(assetRoot) || q.url.includes("/assets/")) && KEEP.test(q.url) && !await now.match(q)) {
          await now.put(q, await old.match(q)).catch(() => {});
        }
      }
      await caches.delete(k);
    }
    await self.clients.claim();
  })());
});

const after = (ms, v) => new Promise(r => setTimeout(r, ms, v));
// Captive-Portal-Schutz: nur HTTP 200 ohne Weiterleitung und ohne HTML-Fehlerseite für JSON/Bilder cachen
function cacheable(r, kind) {
  if (!r || r.status !== 200 || r.redirected) return false;
  const ct = (r.headers && r.headers.get && r.headers.get("content-type")) || "";
  if (kind === "data" && ct && ct.includes("text/html")) return false;
  if (kind === "asset" && ct && ct.includes("text/html")) return false;
  return true;
}

// Seite: Netz zuerst; ist sie nach 2,5 s nicht vollständig da, kommt die gespeicherte Fassung
async function page(e) {
  const c = await caches.open(CACHE), saved = await c.match("./");
  let stored;
  const net = fetch(e.request).then(r => {
    if (cacheable(r, "page")) stored = c.put("./", r.clone()).catch(() => {}); // voller Speicher darf die Seite nicht blockieren
    return r;
  });
  const full = net.then(async r => { await stored; return cacheable(r, "page") ? r : saved || r; });
  e.waitUntil(full.catch(() => {}));
  return saved ? Promise.race([full, after(2500, saved)]).catch(() => saved) : net;
}

// Karten & Bilder: versionierte (?v=) Dateien direkt aus dem Cache (unveränderlich); übrige im Hintergrund erneuern
async function asset(e) {
  const req = e.request, c = await caches.open(CACHE), hit = await c.match(req);
  if (hit && /[?&]v=/.test(req.url)) return hit;
  const old = hit ? null : await c.match(req, { ignoreSearch: true });
  let stored;
  const net = fetch(req).then(r => {
    if (cacheable(r, "asset")) stored = c.put(req, r.clone()).catch(() => {});
    return r;
  });
  const okNet = net.then(async r => { await stored; return cacheable(r, "asset") ? r : hit || old || r; });
  e.waitUntil(okNet.catch(() => {}));
  if (hit) return hit;
  return old ? Promise.race([okNet, after(2500, old)]).catch(() => old) : net;
}

// data.json und snow.json: Netz zuerst mit Timeout-Fallback bei Berg-Funkloch, nie Fehlerseiten cachen
async function dataJson(e) {
  const req = e.request, c = await caches.open(CACHE), saved = await c.match(req);
  let stored;
  const net = fetch(req).then(r => {
    if (cacheable(r, "data")) stored = c.put(req, r.clone()).catch(() => {});
    return r;
  });
  const full = net.then(async r => { await stored; return cacheable(r, "data") ? r : saved || r; });
  e.waitUntil(full.catch(() => {}));
  return saved ? Promise.race([full, after(4500, saved)]).catch(() => saved) : net;
}

// Radar-Kacheln: Cache zuerst (sie ändern sich kaum), alte im Hintergrund erneuern. Über TILE_BYTES fallen zuerst die
// am längsten nicht genutzten Detailkacheln heraus, dann erst die Übersicht; die eben gespeicherte Kachel bleibt.
const tileZoom = u => +(new URL(u).pathname.match(/\/(\d+)\/\d+\/\d+\.pbf$/) || [0, 0])[1];
async function store(c, req, r) {
  if (!cacheable(r, "asset")) return;
  const body = await r.arrayBuffer(), h = new Headers(r.headers);
  h.set("x-cl-at", String(Date.now()));
  h.set("x-cl-used", String(Date.now()));
  h.set("x-cl-size", String(body.byteLength));
  await c.put(req, new Response(body, { status: 200, headers: h }));
  const meta = await Promise.all((await c.keys()).map(async k => {
    const m = await c.match(k), h2 = m && m.headers;
    return { k, z: tileZoom(k.url), at: +(h2 && (h2.get("x-cl-used") || h2.get("x-cl-at"))) || 0, size: +(h2 && h2.get("x-cl-size")) || 150e3 };
  }));
  let total = meta.reduce((n, x) => n + x.size, 0);
  const order = meta.filter(x => x.k.url !== req.url).sort((a, b) => (a.z <= TILE_OVERVIEW) - (b.z <= TILE_OVERVIEW) || a.at - b.at);
  for (const x of order) {
    if (total <= TILE_BYTES) break;
    await c.delete(x.k);
    total -= x.size;
  }
}
// Genutzte Kachel als zuletzt verwendet markieren (gleicher Inhalt, neue x-cl-used)
async function touch(c, req, hit, now) {
  const h = new Headers(hit.headers);
  h.set("x-cl-used", String(now));
  await c.put(req, new Response(await hit.arrayBuffer(), { status: 200, headers: h }));
}
async function tile(e) {
  const req = e.request, c = await caches.open(TILES), hit = await c.match(req);
  if (hit) {
    const now = Date.now();
    if (!(now - +hit.headers.get("x-cl-at") < TILE_AGE)) e.waitUntil(fetch(req).then(r => store(c, req, r)).catch(() => {}));
    else if (!(now - +hit.headers.get("x-cl-used") < TILE_TOUCH)) e.waitUntil(touch(c, req, hit.clone(), now).catch(() => {}));
    return hit;
  }
  const r = await fetch(req);
  e.waitUntil(store(c, req, r.clone()).catch(() => {}));
  return r;
}

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.protocol === "https:" && url.hostname === TILE_HOST && url.pathname.startsWith("/tiles/ch.swisstopo.")) { e.respondWith(tile(e)); return; }
  if (url.origin !== location.origin) return;
  if (!url.href.startsWith(scopeOf())) return;

  if (req.mode === "navigate" && /\/(index\.html)?$/.test(url.pathname)) { e.respondWith(page(e)); return; }
  if (/\/(data|snow)\.json$/.test(url.pathname)) { e.respondWith(dataJson(e)); return; }
  if (url.pathname.includes("/assets/") || url.pathname.endsWith("/manifest.json")) { e.respondWith(asset(e)); }
});
