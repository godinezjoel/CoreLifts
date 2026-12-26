// Tests für die Logik in index.html und sw.js. Nur Node-Bordmittel: node --test tests/app.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const read = f => fs.readFileSync(new URL("../" + f, import.meta.url), "utf8").replace(/\r/g, "");
const html = read("index.html");

// Holt benannte Top-Level-Deklarationen aus index.html; fehlt eine, schlägt der Test fehl
function pick(name) {
  const fn = html.match(new RegExp(`^(?:async )?function ${name}\\([\\s\\S]*?\\n}$`, "m"));
  const one = html.match(new RegExp(`^const ${name}=.*;$`, "m"));
  const many = html.match(new RegExp(`^const ${name}=[^\\n]*\\{\\n[\\s\\S]*?\\n};$`, "m"));
  const src = fn || one || many;
  assert.ok(src, `${name} nicht in index.html gefunden`);
  return src[0];
}
const NAMES = ["WORD", "CENTERS", "esc", "st", "clamp01", "smooth", "sunAlt", "HOUR", "zh", "toMin", "nowMin", "hrTag", "old", "timeTxt", "pisteIndex",
  "itemsOf", "JF_API", "JF_ST", "parseLive", "overlay", "isOut", "isDark", "applyHours", "derive", "rainNote", "chkMs", "stMs"];

function app(now, data = {}, live = null, cur = "gw") {
  let t = Date.parse(now);
  class Clock extends Date { constructor(...a) { super(...(a.length ? a : [t])); } static now() { return t; } }
  const ctx = { Date: Clock, Intl, Math, JSON, Object, Number, String, Set, structuredClone, assert };
  vm.createContext(ctx);
  const src = NAMES.map(pick).join("\n").replace(/^const (\w+)=/gm, "var $1=");
  vm.runInContext(`var R=${JSON.stringify(data)},LIVE=${JSON.stringify(live)},D=null,sig="",cur=${JSON.stringify(cur)};const areaD=()=>D?.lifts?.areas?.[cur]||{};${src}`, ctx);
  return ctx;
}
const lift = (n, k, x = {}) => ({ n, k, s: "o", id: n, ...x });
const area = (items, pistes = [], x = {}) => ({ stamp: "2026-12-16T09:20:00Z", km: [30, 102], lifts: [1, 99], hours: ["08:15", "16:15"], groups: [{ g: "x", items }], sections: { Pisten: pistes }, ...x });
const data = (gw, x = {}) => ({ fetched: "2026-12-16T11:00:00+00:00", lifts: { ts: "2026-12-16T11:00:00+00:00", areas: { gw } }, ...x });
const show = (now, a, live, x) => { const c = app(now, data(a, x), live); vm.runInContext("derive()", c); return c.D.lifts.areas.gw; };
const states = a => a.groups[0].items.map(x => x.s).join("");

test("Anlagen schliessen zur letzten Bergfahrt, Pisten eine Stunde nach dem Gebiet", () => {
  const a = () => area([lift("chair", "chair", { from: "09:00", to: "16:00" }), lift("cable", "cable", { from: "08:15", to: "16:30", up: "16:15" }), lift("rail", "rail")], [{ n: "1 A", s: "o" }]);
  const noon = show("2026-12-16T12:00:00+01:00", a());
  assert.equal(states(noon), "ooo");
  assert.deepEqual([...noon.lifts], [3, 3]);
  assert.equal(states(show("2026-12-16T16:10:00+01:00", a())), "coo");
  const late = show("2026-12-16T16:20:00+01:00", a());
  assert.equal(states(late), "cco");
  assert.deepEqual([...late.lifts], [1, 3]);
  assert.equal(late.sections.Pisten[0].s, "o");
  const night = show("2026-12-16T17:20:00+01:00", a());
  assert.equal(night.sections.Pisten[0].s, "c");
  assert.deepEqual([...night.km], [0, 102]);
});

test("Status von gestern gilt morgens nicht als offen, der von heute schon", () => {
  const a = stamp => area([lift("chair", "chair", { from: "09:00", to: "16:00" })], [], { stamp });
  assert.equal(states(show("2026-12-17T08:00:00+01:00", a("2026-12-16T15:00:00Z"))), "c");
  assert.equal(states(show("2026-12-17T08:00:00+01:00", a("2026-12-17T06:20:00Z"))), "o");
  assert.equal(states(show("2026-12-17T00:30:00+01:00", a("2026-12-16T23:10:00Z"))), "c");
});

test("Ohne bekannte Zeiten: Lifte und Pisten zu bei Dunkelheit, Bahnen wie gemeldet", () => {
  const a = () => area([lift("chair", "chair"), lift("rail", "rail")], [{ n: "1 A", s: "o" }], { hours: null });
  assert.equal(states(show("2026-12-16T16:00:00+01:00", a())), "oo");
  const dark = show("2026-12-16T18:00:00+01:00", a());
  assert.equal(states(dark), "co");
  assert.equal(dark.sections.Pisten[0].s, "c");
});

test("Direkter Jungfrau-Status zählt nur, wenn er neuer ist und zu den Anlagen passt", () => {
  const items = () => [1, 2, 3, 4, 5].map(i => lift("L" + i, "rail"));
  const live = (t, ids) => ({ gw: { t: Date.parse(t), stamp: "2026-12-16T11:30:00Z", km: [7, 102], ids } });
  const all = { L1: "c", L2: "o", L3: "o", L4: "o", L5: "o" };
  const now = "2026-12-16T12:40:00+01:00";
  assert.equal(states(show(now, area(items()), live("2026-12-16T11:39:00Z", all))), "coooo");
  assert.equal(states(show(now, area(items()), live("2026-12-16T10:00:00Z", all))), "ooooo");
  assert.equal(states(show(now, area(items()), live("2026-12-16T11:39:00Z", { L1: "c", L2: "c", X: "c" }))), "ooooo");
});

test("Behaltener alter Stand gilt mit seiner eigenen Abrufzeit", () => {
  const run = (k, a, live, now, x) => { const c = app(now, { fetched: now, lifts: { ts: now, ad_ts: now, areas: { [k]: a } }, ...x }, live, k); vm.runInContext("derive()", c); return c; };
  const items = () => [lift("chair", "chair", { from: "09:00", to: "16:00" }), lift("L2", "rail")];
  const ad = chk => run("ad", area(items(), [], { chk }), null, "2026-12-17T07:35:00+01:00");
  assert.equal(states(ad("2026-12-16T15:00:00Z").D.lifts.areas.ad), "co");
  assert.equal(states(ad(undefined).D.lifts.areas.ad), "oo");
  // Jungfrau: der direkte Status ist neuer als chk, obwohl die Datei noch neuer ist
  const live = { gw: { t: Date.parse("2026-12-16T11:30:00Z"), km: null, ids: { chair: "c", L2: "o" } } };
  const gw = chk => run("gw", area(items(), [], { chk }), live, "2026-12-16T12:45:00+01:00");
  const kept = gw("2026-12-16T08:00:00Z");
  assert.equal(states(kept.D.lifts.areas.gw), "co");
  assert.equal(kept.chkMs("gw"), Date.parse("2026-12-16T11:30:00Z"));
  const fresh = gw(undefined);
  assert.equal(states(fresh.D.lifts.areas.gw), "oo");
  assert.equal(run("gw", area(items(), [], { chk: "2026-12-16T08:00:00Z" }), null, "2026-12-16T12:45:00+01:00").chkMs("gw"), Date.parse("2026-12-16T08:00:00Z"));
});

test("Späte Bahnen über Mitternacht und die 9-Uhr-Regel", () => {
  const c = t => app(t);
  assert.equal(c("2026-12-16T23:30:00+01:00").isOut("06:30", "00:04", true), false);
  assert.equal(c("2026-12-17T00:30:00+01:00").isOut("06:30", "00:04", false), true);
  assert.equal(c("2026-12-17T07:00:00+01:00").isOut("06:30", "00:04", false), false);
  assert.equal(c("2026-12-17T08:30:00+01:00").isDark("mu", false), true);
  assert.equal(c("2026-12-17T08:30:00+01:00").isDark("mu", true), false);
  assert.equal(c("2026-12-17T09:30:00+01:00").isDark("mu", false), false);
});

test("Messwerte gelten nach 2,5 h als alt, Messfelder nach 30 h", () => {
  const c = app("2026-12-16T12:00:00Z");
  assert.equal(c.stOld({ time: "2026-12-16T10:00:00Z", ta: 1 }), false);
  assert.equal(c.stOld({ time: "2026-12-16T09:00:00Z", ta: 1 }), true);
  assert.equal(c.stOld({ time: "2026-12-15T07:00:00Z" }), false);
  assert.equal(c.stOld({ time: "2026-12-15T05:00:00Z" }), true);
});

test("Beschriftungen hängen nur vom Zoom ab, nicht vom Ausschnitt", () => {
  const mk = (kind, x, y, w = 60) => ({ kind, i: x, x, y, w, h: 20, el: { classList: { s: new Set(), toggle(c, v) { v ? this.s.add(c) : this.s.delete(c); } } } });
  const LABS = [mk("l", 100, 100), mk("l", 140, 100), mk("l", 2000, 900), mk("cm", 600, 300, 28)];
  const ctx = vm.createContext({ LABS, T: { s: 1, tx: 0, ty: 0 }, tab: "map", sel: null, snSel: "", placed: 0, detail: () => ({ l: true, p: true }), Set, Math });
  vm.runInContext(pick("placeLabels"), ctx);
  const on = (s, tx, ty) => { ctx.T = { s, tx, ty }; ctx.placeLabels(); return LABS.map(L => +L.el.classList.s.has("on")).join(""); };
  assert.equal(on(1, 0, 0), "1011");
  assert.equal(on(1, -900, -400), "1011");
  assert.equal(on(1, 500, 50), "1011");
  assert.equal(on(2, -100, 0), "1111");
});

test("Unbekannter Status im Feed ändert nichts", () => {
  const c = app("2026-12-16T12:00:00+01:00");
  const v = c.parseLive({ resorts: [{ resort: { id: "grindelwald_wengen" }, lifts: [{ id: "a", status: "OPEN" }, { id: "b", status: "NEU" }], tracks: [], summary: {} }, { resort: { id: "fremd" } }] }, 1);
  assert.deepEqual(Object.keys(v), ["gw"]);
  assert.deepEqual({ ...v.gw.ids }, { a: "o", b: "" });
});

test("Nie eine geschlossene Piste als offen zeigen", () => {
  const pistes = [
    { n: "31 Schwarzen", s: "o", d: "easy" }, { n: "31 Schwarzen", s: "c", d: "advanced" },
    { n: "21 A", s: "o", d: "intermediate" }, { n: "21 B", s: "c", d: "intermediate" },
    { n: "22 Grindel", s: "o", d: "intermediate" }, { n: "22 Mühlebach", s: "c", d: "easy" },
    { n: "Brenggen, Nr. 40", s: "o" }, { n: "5 X", s: "p" },
  ];
  const c = app("2026-12-16T12:00:00+01:00", data(area([lift("rail", "rail")], pistes)));
  vm.runInContext("derive()", c);
  const s = c.pisteIndex([{ r: "31", d: "easy" }, { r: "31", d: "advanced" }, { r: "21", d: "intermediate" }, { r: "22", d: "intermediate" }, { r: "40", d: "easy" }]);
  assert.equal(s("31", "easy"), "o");
  assert.equal(s("31", "advanced"), "c");
  assert.equal(s("21", "intermediate"), "m");
  assert.equal(s("22", "intermediate"), "m"); // die blaue 22 fehlt in der Karte
  assert.equal(s("40", "easy"), "o");
  assert.equal(s("5", "easy"), "c");
  const valley = app("2026-12-16T12:00:00+01:00", data(area([lift("rail", "rail")], [{ n: "3 A", s: "o", d: "intermediate" }, { n: "3 Talabfahrt", s: "c" }])));
  vm.runInContext("derive()", valley);
  assert.equal(valley.pisteIndex([{ r: "3", d: "intermediate" }])("3", "intermediate"), "m"); // Talabfahrt ohne Schwierigkeit zählt mit
  assert.equal(s("99", "easy"), "c");
});

test("Abgelaufene Lawinenstufe verschwindet", () => {
  const a = () => area([lift("rail", "rail")], [], { aval: 3 });
  assert.equal(show("2026-12-16T12:00:00+01:00", a(), null, { aval: { end: "2026-12-16T16:00:00Z" } }).aval, 3);
  assert.equal(show("2026-12-17T06:00:00+01:00", a(), null, { aval: { end: "2026-12-16T16:00:00Z" } }).aval, null);
});

test("Zeitangaben in der Liste", () => {
  const at = t => app(`2026-12-16T${t}:00+01:00`);
  assert.match(at("15:45").hrTag("o", "09:00", "16:00", 0, ""), /noch 15 min/);
  assert.match(at("12:00").hrTag("o", "08:15", "16:30", 0, "16:15"), /08:15–16:15/);
  assert.match(at("16:20").hrTag("c", "08:15", "16:30", 1, "16:15"), /nur Talfahrt bis 16:30/);
  assert.match(at("15:30").hrTag("c", "", "", 1, "15:10"), /Letzte Bergfahrt war 15:10/);
  assert.equal(at("12:00").hrTag("c", "09:00", "16:00", 0, ""), "");
});

test("Regentext nennt zuerst heute, dann den richtigen Tag", () => {
  const c = app("2026-12-16T12:00:00+01:00");
  const at = k => [k < 12 ? "2026-12-16" : "2026-12-17", (12 + k) % 24], dry = Array(24).fill(0);
  const note = (r, days = []) => c.rainNote(r, 0, at, days, "2026-12-16", "2026-12-17");
  assert.equal(note([.5]), "Gerade fällt Niederschlag.");
  assert.equal(note([0, 0, 0, .4]), "Niederschlag heute ab etwa 15 Uhr.");
  const late = [...dry]; late[12] = .3;
  assert.equal(note(late), "Niederschlag morgen ab etwa 0 Uhr.");
  assert.equal(note(dry, [{ d: "2026-12-17", r: 3 }]), "Nächster Niederschlag: morgen, 3.0 mm.");
  assert.equal(note(dry, [{ d: "2026-12-19", r: 12 }]), "Nächster Niederschlag: am Samstag, 12 mm.");
  assert.equal(note(dry, [{ d: "2026-12-16", r: 5 }]), "");
});

// ---------- Service Worker mit nachgebildetem Cache und Netz
async function sw({ saved, url, page, net, quota }) {
  const root = "http://x/CoreLifts/", store = new Map(Object.entries(saved || {}));
  const abs = q => new URL(typeof q === "string" ? q : q.url, root).href;
  const cache = {
    match: async (q, o) => { const u = abs(q); for (const [k, v] of store) if (k === u || (o?.ignoreSearch && k.split("?")[0] === u.split("?")[0])) return new Response(v); },
    put: async (q, r) => { const body = await r.text(); if (quota) throw new Error("quota"); store.set(abs(q), body); },
  };
  const on = {}, quick = (f, ms, v) => setTimeout(f, ms / 50, v); // 2,5 s -> 50 ms
  vm.runInNewContext(read("sw.js"), { self: { addEventListener: (t, f) => (on[t] = f) }, caches: { open: async () => cache }, location: { origin: "http://x" }, fetch: net, URL, Response, Promise, setTimeout: quick });
  let res;
  on.fetch({ request: { method: "GET", url: root + (url || ""), mode: page ? "navigate" : "no-cors" }, respondWith: r => (res = r), waitUntil() {} });
  return (await res).text();
}
const ROOT = "http://x/CoreLifts/", hang = () => new Promise(() => {}), off = async () => { throw new Error("offline"); };

test("Seite: frisch, sonst gespeichert bei Hänger, Abbruch, Fehler oder vollem Speicher", async () => {
  const saved = { [ROOT]: "alt" }, page = true;
  const half = async () => new Response(new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode("halb")); } }));
  assert.equal(await sw({ saved, page, net: async () => new Response("neu") }), "neu");
  assert.equal(await sw({ saved, page, net: hang }), "alt");
  assert.equal(await sw({ saved, page, net: half }), "alt");
  assert.equal(await sw({ saved, page, net: off }), "alt");
  assert.equal(await sw({ saved, page, net: async () => new Response("x", { status: 503 }) }), "alt");
  assert.equal(await sw({ saved, page, quota: true, net: async () => new Response("neu") }), "neu");
});

test("Update übernimmt Karten aus dem alten Cache und räumt auf", async () => {
  const mk = o => { const m = new Map(Object.entries(o)); return { m, keys: async () => [...m.keys()].map(url => ({ url })), match: async q => m.get(q.url || q), put: async (q, r) => void m.set(q.url || q, r) }; };
  const now = JSON.parse(JSON.stringify(read("sw.js").match(/CACHE = "([^"]+)"/)[1]));
  const all = { "cl-alt": mk({ [ROOT]: "seite", [ROOT + "assets/a.webp"]: "a", [ROOT + "assets/b.webp"]: "alt" }), [now]: mk({ [ROOT + "assets/b.webp"]: "neu" }) };
  const on = {};
  let claimed = 0, done;
  vm.runInNewContext(read("sw.js"), { self: { addEventListener: (t, f) => (on[t] = f), clients: { claim: async () => claimed++ } }, caches: { open: async k => all[k], keys: async () => Object.keys(all), delete: async k => delete all[k] }, location: { origin: "http://x" }, URL, Response, Promise, setTimeout });
  on.activate({ waitUntil: p => (done = p) });
  await done;
  assert.deepEqual(Object.keys(all), [now]);
  assert.deepEqual([...all[now].m.entries()].sort(), [[ROOT + "assets/a.webp", "a"], [ROOT + "assets/b.webp", "neu"]]);
  assert.equal(claimed, 1);
});

test("Karten: gespeicherte sofort, sonst lieber die Vorversion als keine", async () => {
  const url = "assets/pano-gw.json?v=26", old = { [ROOT + "assets/pano-gw.json?v=25"]: "v25" };
  assert.equal(await sw({ url, saved: { [ROOT + url]: "v26" }, net: hang }), "v26");
  assert.equal(await sw({ url, saved: old, net: async () => new Response("neu") }), "neu");
  assert.equal(await sw({ url, saved: old, net: hang }), "v25");
  assert.equal(await sw({ url, saved: old, net: off }), "v25");
});

test("Wischgesten: Blatt schliessen und Tab-Leiste einrasten", () => {
  const c = vm.createContext({ Math });
  vm.runInContext([pick("speedo"), pick("sheetDrops"), html.match(/^const TABS=.*$/m)[0]].join("\n").replace(/^const /gm, "var "), c);
  assert.equal(c.sheetDrops(40, 0, 300), false);
  assert.equal(c.sheetDrops(150, 0, 300), true);
  assert.equal(c.sheetDrops(170, 0, 630), true);
  assert.equal(c.sheetDrops(40, 0.8, 300), true);
  assert.equal(c.sheetDrops(150, -0.6, 300), false);
  assert.equal(c.navSnap(0.4, 0), 0);
  assert.equal(c.navSnap(0.6, 0), 1);
  assert.equal(c.navSnap(0.4, 0.005), 1);
  assert.equal(c.navSnap(2, 0.05), 2);
  const s = c.speedo(0, 0);
  s.add(10, 10); s.add(20, 20);
  assert.ok(s.end(30) > 0.5);
  assert.equal(s.end(200), 0);
});
