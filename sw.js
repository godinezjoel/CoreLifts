const CACHE = "cl-v26";
const SHELL = ["./", "./manifest.json", "./assets/icon-180.png", "./assets/logo.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil((async () => {
    // Karten & Bilder aus älteren Caches übernehmen, damit nach einem Update offline nichts fehlt
    const now = await caches.open(CACHE);
    for (const k of (await caches.keys()).filter(k => k !== CACHE)) {
      const old = await caches.open(k);
      for (const q of await old.keys()) {
        if (q.url.includes("/assets/") && !await now.match(q)) await now.put(q, await old.match(q)).catch(() => {});
      }
      await caches.delete(k);
    }
    await self.clients.claim();
  })());
});

const after = (ms, v) => new Promise(r => setTimeout(r, ms, v));

// Seite: Netz zuerst; ist sie nach 2,5 s nicht vollständig da, kommt die gespeicherte Fassung
async function page(e) {
  const c = await caches.open(CACHE), saved = await c.match("./");
  let stored;
  const net = fetch(e.request).then(r => {
    if (r.ok) stored = c.put("./", r.clone()).catch(() => {}); // voller Speicher darf die Seite nicht blockieren
    return r;
  });
  const full = net.then(async r => { await stored; return r.ok ? r : saved || r; });
  e.waitUntil(full.catch(() => {}));
  return saved ? Promise.race([full, after(2500, saved)]).catch(() => saved) : net;
}

// Karten & Bilder: gespeicherte sofort, im Hintergrund erneuern; fehlt die neue Fassung, nach 2,5 s die der Vorversion
async function asset(e) {
  const req = e.request, c = await caches.open(CACHE), hit = await c.match(req);
  let stored;
  const net = fetch(req).then(r => {
    if (r.ok) stored = c.put(req, r.clone()).catch(() => {});
    return r;
  });
  e.waitUntil(net.then(() => stored).catch(() => {}));
  if (hit) return hit;
  const old = await c.match(req, { ignoreSearch: true });
  return old ? Promise.race([net, after(2500, old)]).catch(() => old) : net;
}

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;

  if (req.mode === "navigate" && /\/(index\.html)?$/.test(url.pathname)) { e.respondWith(page(e)); return; }

  // data.json: network-first so updates appear immediately, falling back to cache offline
  if (url.pathname.endsWith("/data.json")) {
    e.respondWith(
      fetch(req).then(r => {
        if (r.ok) { const c = r.clone(); caches.open(CACHE).then(x => x.put(req, c)); }
        return r;
      }).catch(() => caches.match(req))
    );
    return;
  }

  e.respondWith(asset(e));
});
