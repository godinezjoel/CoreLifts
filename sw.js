const CACHE = "cl-v28";
const SHELL = ["./", "./manifest.json", "./assets/icon-180.png", "./assets/logo.png"];
const scopeOf = () => (self.registration && self.registration.scope) || (location.origin + "/");

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil((async () => {
    // Nur eigene CoreLifts-Caches (cl-*) migrieren und aufräumen — nie fremde Repos auf derselben Origin löschen
    const now = await caches.open(CACHE), assetRoot = new URL("assets/", scopeOf()).href;
    for (const k of (await caches.keys()).filter(k => k.startsWith("cl-") && k !== CACHE)) {
      const old = await caches.open(k);
      for (const q of await old.keys()) {
        if ((q.url.startsWith(assetRoot) || q.url.includes("/assets/")) && !await now.match(q)) {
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

// data.json: Netz zuerst mit Timeout-Fallback bei Berg-Funkloch, nie Fehlerseiten cachen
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

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (!url.href.startsWith(scopeOf())) return;

  if (req.mode === "navigate" && /\/(index\.html)?$/.test(url.pathname)) { e.respondWith(page(e)); return; }
  if (url.pathname.endsWith("/data.json")) { e.respondWith(dataJson(e)); return; }
  if (url.pathname.includes("/assets/") || url.pathname.endsWith("/manifest.json")) { e.respondWith(asset(e)); }
});
