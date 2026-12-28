// Tests für die Logik in index.html und sw.js. Nur Node-Bordmittel: node --test tests/app.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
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
const NAMES = ["WORD", "CENTERS", "esc", "st", "clamp01", "smooth", "sunAlt", "HOUR", "zh", "toMin", "HM_FMT", "nowMin", "hrTag", "old", "timeTxt", "pisteIndex",
  "itemsOf", "JF_API", "JF_ST", "parseLive", "overlay", "isOut", "isDark", "applyHours", "derive", "rainNote", "chkMs", "stMs", "parseArch",
  "PARKS", "nextDay", "inSeason", "TRANSIT_R", "TRANSIT_N", "transitAlert", "activeWarnings", "warnLive", "COMMUTER_RE", "areaClosed", "EXPOSED_RE", "LIFT_GUST", "liftThresholds", "wxGustWindow", "liftRisk", "areaWindForecast", "wxFix", "WXH", "WXA", "wxCtx", "RAD_COL", "rad", "lv95ToWgs", "radGeo", "radPick"];

function app(now, data = {}, live = null, cur = "gw") {
  let t = Date.parse(now);
  class Clock extends Date { constructor(...a) { super(...(a.length ? a : [t])); } static now() { return t; } }
  const ctx = { Date: Clock, Intl, Math, JSON, Object, Number, String, Set, URL, structuredClone, assert };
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

test("Anlagen und Snowparks schliessen zur letzten Bergfahrt, Pisten eine Stunde nach dem Gebiet", () => {
  const a = () => area(
    [lift("chair", "chair", { from: "09:00", to: "16:00" }), lift("cable", "cable", { from: "08:15", to: "16:30", up: "16:15" }), lift("rail", "rail")],
    [{ n: "1 A", s: "o" }],
    { sections: { Pisten: [{ n: "1 A", s: "o" }], Parks: [{ n: "Park Oberjoch", s: "o" }] } },
  );
  const noon = show("2026-12-16T12:00:00+01:00", a());
  assert.equal(states(noon), "ooo");
  assert.deepEqual([...noon.lifts], [3, 3]);
  assert.equal(noon.sections.Parks[0].s, "o");
  assert.equal(states(show("2026-12-16T16:10:00+01:00", a())), "coo");
  const late = show("2026-12-16T16:20:00+01:00", a());
  assert.equal(states(late), "cco");
  assert.deepEqual([...late.lifts], [1, 3]);
  assert.equal(late.sections.Pisten[0].s, "o");
  assert.equal(late.sections.Parks[0].s, "c");
  const night = show("2026-12-16T17:20:00+01:00", a());
  assert.equal(night.sections.Pisten[0].s, "c");
  assert.equal(night.sections.Parks[0].s, "c");
  assert.deepEqual([...night.km], [0, 102]);
});

test("Gondeln ohne eigene Zeit schliessen mit dem Gebiet, Züge nicht", () => {
  const a = x => area([lift("gondola", "gondola"), lift("cable", "cable"), lift("rail", "rail")], [], x);
  assert.equal(states(show("2026-12-16T16:00:00+01:00", a())), "ooo");
  assert.equal(states(show("2026-12-16T19:05:00+01:00", a())), "cco");
  // Ohne Gebietszeit (z. B. Mürren, Bahnen als ÖV) bleibt alles ausser Sessel- und Skiliften wie gemeldet
  assert.equal(states(show("2026-12-16T19:05:00+01:00", a({ hours: null }))), "ooo");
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

test("ÖV-Störungswarnung Münsingen ↔ Skigebiet: nur fürs offene Gebiet, morgens hin, abends zurück, frisch (<60 min)", () => {
  const T = { active: true, dir: "hin", ts: "2026-12-17T06:50:00Z", routes: {
    gt: { st: "delay", delay: 14, line: "IC 61", seg: "Thun–Interlaken Ost", dep: "07:22" },
    gf: { st: "delay", delay: 11, line: "R 61", seg: "Interlaken Ost–Grindelwald", dep: "08:05" },
    lb: { st: "cancel", line: "R 62", seg: "Interlaken Ost–Lauterbrunnen", dep: "08:04", n: 1 },
    ad: { st: "ok" } } };
  const c8 = app("2026-12-17T08:00:00+01:00");
  // gw prüft Grindelwald Terminal + Lauterbrunnen (Ausfall schlägt Verspätung)
  assert.equal(c8.transitAlert("gw", T).title, "Zug fällt aus");
  assert.equal(c8.transitAlert("gw", T).sub, "08:04 ab Interlaken Ost nach Lauterbrunnen");
  assert.equal(c8.transitAlert("fi", T).title, "Zug 11 min verspätet");
  assert.equal(c8.transitAlert("fi", T).from, "Interlaken Ost");
  // Ohne Teilstrecke gelten Start und Ziel der ganzen Reise
  assert.equal(c8.transitAlert("mu", { ...T, routes: { lb: { st: "cancel" } } }).sub, "ab Münsingen nach Lauterbrunnen");
  assert.equal(c8.transitAlert("gw", { ...T, routes: { ...T.routes, lb: { st: "ok" } } }).delay, 14);
  assert.equal(c8.transitAlert("mu", T).kind, "cancel");
  assert.equal(c8.transitAlert("ad", T), null);
  const bus = c8.transitAlert("ad", { ...T, routes: { ad: { st: "delay", delay: 20, line: "B 230", seg: "Frutigen, Bahnhof–Adelboden, Mineralquelle", dep: "07:40" } } });
  assert.equal(bus.title, "Bus 20 min verspätet");
  assert.equal(bus.sub, "07:40 ab Frutigen, Bahnhof nach Adelboden, Mineralquelle");
  // Abends Rückfahrt, aber nur mit Daten in Rückrichtung
  const R = { ...T, dir: "rueck", ts: "2026-12-17T15:50:00Z" };
  const c17 = app("2026-12-17T17:00:00+01:00");
  assert.equal(c17.transitAlert("fi", { ...R, routes: { gf: { st: "cancel" } } }).sub, "ab Grindelwald Firstbahn nach Münsingen");
  assert.equal(c17.transitAlert("fi", R).kind, "delay");
  assert.equal(c17.transitAlert("fi", { ...R, dir: "hin" }), null);
  assert.equal(c8.transitAlert("fi", { ...T, dir: "rueck" }), null);
  assert.equal(app("2026-12-17T19:05:00+01:00").transitAlert("fi", R), null);
  assert.equal(app("2026-12-17T14:55:00+01:00").transitAlert("fi", { ...R, ts: "2026-12-17T13:50:00Z" }), null);
  // Veralteter Cache vom Vortag oder >60 min darf nie angezeigt werden
  assert.equal(c8.transitAlert("fi", { ...T, ts: "2026-12-16T06:50:00Z" }), null);
  assert.equal(app("2026-12-17T10:45:00+01:00").transitAlert("gw", T), null);
  assert.equal(app("2026-12-17T05:30:00+01:00").transitAlert("mu", T), null);
});

test("Wetterwarnungen filtern abgelaufene Meldungen und Gebietsschliessung ignoriert ÖV-Zubringer & Vorbereitung", () => {
  const c = app("2026-12-17T11:00:00+01:00");
  const W = { areas: { gw: [
    { lvl: 2, t: "snow", h: "Schnee", from: "2026-12-17T14:00:00Z", to: "2026-12-17T18:00:00Z" },
    { lvl: 3, t: "wind", h: "Sturm", from: "2026-12-17T08:00:00Z", to: "2026-12-17T16:00:00Z" },
    { lvl: 4, t: "wind", h: "Alt", to: "2026-12-17T08:00:00Z" },
  ] } };
  const ws = c.activeWarnings("gw", W);
  assert.equal(ws.length, 2);
  assert.equal(ws[0].h, "Sturm");
  assert.equal(c.warnLive(ws[0]), true);
  assert.equal(c.warnLive(ws[1]), false);

  // Skigebiet mit laufender Tal-Bahn (rail/ÖV), aber 0 offenen Skiliften -> geschlossen!
  const stormMu = {
    lifts: [2, 10], hours: ["06:25", "23:00"], season: ["01.12.2026", "15.04.2027"],
    groups: [{ g: "Bahnen", items: [
      { n: "Lauterbrunnen – Grütschalp", k: "cable", s: "o", from: "06:25", to: "22:00" },
      { n: "Grütschalp – Mürren", k: "rail", s: "o", from: "06:35", to: "22:15" },
      { n: "Maulerhubel", k: "chair", s: "c", from: "09:00", to: "16:00" },
      { n: "Kandahar", k: "chair", s: "c", from: "09:00", to: "16:00" },
    ] }],
  };
  assert.equal(c.areaClosed("mu", stormMu), true);
  // 06:50 vor Skibetrieb -> nicht geschlossen melden!
  assert.equal(app("2026-12-17T06:50:00+01:00").areaClosed("mu", stormMu), false);
  // Vorbereitung ("p") -> nicht geschlossen
  const prepMu = structuredClone(stormMu);
  prepMu.groups[0].items[2].s = "p";
  assert.equal(c.areaClosed("mu", prepMu), false);
  // Fehlerhafter/veralteter Feed -> nicht fälschlich als geschlossen melden
  assert.equal(c.areaClosed("mu", stormMu, Date.parse("2026-12-17T11:00:00+01:00"), { fail: true }), false);
  assert.equal(c.areaClosed("mu", stormMu, Date.parse("2026-12-17T11:00:00+01:00"), { chkMs: Date.parse("2026-12-17T06:00:00+01:00") }), false);
  // Vorsaison-Wochenendbetrieb (Lifte offen vor offiziellem Saisonstart) zählt als aktiv für Prognosen, aber nicht als geschlossen wenn zu
  const preOpen = { season: ["19.12.2026", "29.03.2027"], groups: [{ g: "Sessel", items: [{ n: "Oberjoch", k: "chair", s: "o" }] }] };
  const preClosed = { season: ["19.12.2026", "29.03.2027"], groups: [{ g: "Sessel", items: [{ n: "Oberjoch", k: "chair", s: "c" }] }] };
  assert.equal(c.inSeason(preOpen), true);
  assert.equal(c.inSeason(preClosed), false);
  // Sommer ohne Saisondaten -> nicht geschlossen
  assert.equal(app("2026-07-15T11:00:00+02:00").areaClosed("mu", { ...stormMu, season: null }), false);
});

test("Lift-Windprognose nutzt korrekte Sturm-Stunde, Live-Wind, Mittelstation und DST-sicheres nextDay", () => {
  const c = app("2026-12-17T10:00:00+01:00");
  assert.equal(c.nextDay("2026-03-28"), "2026-03-29");
  assert.equal(c.nextDay("2026-03-31"), "2026-04-01");
  const hrs = [];
  for (let h = 0; h < 48; h++) hrs.push([h < 24 ? "2026-12-17" : "2026-12-18", h % 24]);
  const gTop = Array(48).fill(25), gMid = Array(48).fill(20);
  gTop[11] = 56; // 11h moderat (>= mod 50)
  gTop[15] = 80; // 15h Sturm (>= hi 70)
  gTop[24 + 11] = 82; // Morgen 11h Sturm
  const C = { ok: true, n: 48, at: j => hrs[j], S: [{ g: gTop, w: gTop.map(x => x * 0.6) }, { g: gMid, w: gMid.map(x => x * 0.6) }] };
  // Exponierte Gipfelbahn: Sturm erst ab 15h (nicht 11h!)
  const cable = c.liftRisk({ n: "Birg - Schilthorn", k: "cable", s: "o" }, C, null);
  assert.equal(cable.lvl, 2);
  assert.equal(cable.tag, "Sturm ab 15h");
  // Aktiver Live-Sturm (>70 km/h) -> sofort "Betrieb fraglich", nicht "Sturm ab 15h"
  const liveStorm = c.liftRisk({ n: "Birg - Schilthorn", k: "cable", s: "o" }, C, { vmax: 23, elev: 2996 });
  assert.equal(liveStorm.tag, "Betrieb fraglich");
  // Geschützter Tal-Skilift nutzt Mittelstation (gMid=20) -> kein Fehlalarm durch 3000-m-Wind
  assert.equal(c.liftRisk({ n: "Allmiboden", k: "drag", s: "o" }, C, { vmax: 23, elev: 2996 }), null);
  // Geschlossene Anlage nach Betriebsschluss (z=1) -> kein Tag
  assert.equal(c.liftRisk({ n: "Birg - Schilthorn", k: "cable", s: "c", z: 1 }, C, null), null);
  // Bahn (rail) bleibt unkritisch
  assert.equal(c.liftRisk({ n: "Wengernalpbahn", k: "rail", s: "o" }, C, null), null);
  const fc = c.areaWindForecast("mu", C, null);
  assert.equal(fc.today.lvl, 2);
  assert.equal(fc.tomorrow.lvl, 2);
  // Vortag des Saisonstarts: nur Morgen zählt; zwei Tage davor noch nichts
  const opens = d => ({ season: [d, "29.03.2027"], groups: [{ g: "Sessel", items: [{ n: "Oberjoch", k: "chair", s: "c" }] }] });
  const eve = c.areaWindForecast("fi", C, null, undefined, opens("18.12.2026"));
  assert.equal(eve.today, null);
  assert.equal(eve.tomorrow.lvl, 2);
  assert.equal(c.areaWindForecast("fi", C, null, undefined, opens("19.12.2026")), null);

  // Snowpark-Regexes filtern strikt nur echte Snowparks (keine Funslopes/Skicross/Glider)
  const muTracks = ["Snowpark Engetal", "Snowpark Maulerhubel", "Snowpark Winteregg", "Pända Snowpark", "Skicross Maulerhubel"];
  const mh = c.PARKS.mu.find(x => x.id === "mu-mh"), bg = c.PARKS.mu.find(x => x.id === "mu-bg");
  assert.deepEqual(muTracks.filter(n => mh.m.test(n)), ["Snowpark Maulerhubel", "Pända Snowpark"]);
  assert.deepEqual(muTracks.filter(n => bg.m.test(n)), ["Snowpark Engetal"]);
  const fiTracks = ["Park Oberjoch", "Lily Fun Slope (Oberjoch)", "Freestyle-Park Gänsböden", "Skicross-Strecke"];
  assert.deepEqual(fiTracks.filter(n => c.PARKS.fi[0].m.test(n)), ["Park Oberjoch"]);
  const adTracks = ["Gran Masta Park Brenggen", "Funslope Bühlberg", "Speedmessstrecke Hahnenmoos", "Übungspark Geils"];
  assert.deepEqual(adTracks.filter(n => c.PARKS.ad[0].m.test(n)), ["Gran Masta Park Brenggen"]);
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

test("Schneekarte: frisch, im Funkloch die gespeicherte", async () => {
  const saved = { [ROOT + "snow.json"]: "alt" }, url = "snow.json";
  assert.equal(await sw({ saved, url, net: async () => new Response("neu") }), "neu");
  assert.equal(await sw({ saved, url, net: off }), "alt");
});

test("Update übernimmt Karten aus dem alten Cache und räumt auf", async () => {
  const mk = o => { const m = new Map(Object.entries(o)); return { m, keys: async () => [...m.keys()].map(url => ({ url })), match: async q => m.get(q.url || q), put: async (q, r) => void m.set(q.url || q, r) }; };
  const now = JSON.parse(JSON.stringify(read("sw.js").match(/CACHE = "([^"]+)"/)[1]));
  const all = { "cl-alt": mk({ [ROOT]: "seite", [ROOT + "assets/pano-gw.webp?v=3"]: "a", [ROOT + "assets/pano-fi.webp?v=3"]: "alt", [ROOT + "assets/radar-ch.webp?v=1"]: "gelöscht" }), [now]: mk({ [ROOT + "assets/pano-fi.webp?v=3"]: "neu" }) };
  const on = {};
  let claimed = 0, done;
  vm.runInNewContext(read("sw.js"), { self: { addEventListener: (t, f) => (on[t] = f), clients: { claim: async () => claimed++ } }, caches: { open: async k => all[k], keys: async () => Object.keys(all), delete: async k => delete all[k] }, location: { origin: "http://x" }, URL, Response, Promise, setTimeout });
  on.activate({ waitUntil: p => (done = p) });
  await done;
  assert.deepEqual(Object.keys(all), [now]);
  assert.deepEqual([...all[now].m.entries()].sort(), [[ROOT + "assets/pano-fi.webp?v=3", "neu"], [ROOT + "assets/pano-gw.webp?v=3", "a"]]); // gelöschte Dateien bleiben zurück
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

test("CSP-Hashes passen zu allen Script-Blöcken und keine Inline-Event-Handler", () => {
  const csp = html.match(/<meta http-equiv="Content-Security-Policy" content="([^"]+)">/);
  assert.ok(csp, "CSP-Meta-Tag fehlt");
  const expected = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(
    m => `'sha256-${crypto.createHash("sha256").update(m[1], "utf8").digest("base64")}'`
  );
  assert.equal(expected.length, 2);
  for (const h of expected) assert.ok(csp[1].includes(h), `CSP-Hash ${h} fehlt oder veraltet`);
  assert.ok(csp[1].includes("worker-src 'self'"), "CSP muss worker-src 'self' für sw.js erlauben");
  assert.ok(!/\son(?:load|error|click|input|change)=/i.test(html), "Keine Inline-Event-Handler erlaubt");
});

test("Sicherheits-Validierungen: parseArch und Prototype-Schutz", () => {
  const c = app("2026-12-17T10:00:00+01:00");
  assert.ok(c.parseArch("https://storage.roundshot.com/cams/123/2026-12-17/10-20-00/2026-12-17-10-20-00_optional.jpg?k=1"));
  assert.equal(c.parseArch("http://storage.roundshot.com/cams/123/2026-12-17/10-20-00/2026-12-17-10-20-00_optional.jpg"), null);
  assert.equal(c.parseArch("https://roundshot.com.evil.example/cams/123/2026-12-17/10-20-00/2026-12-17-10-20-00_optional.jpg"), null);
  assert.equal(c.parseArch('https://storage.roundshot.com/cams/123/2026-12-17/10-20-00/2026-12-17-10-20-00_optional.jpg?"'), null);
  assert.equal(c.st("__proto__"), "c");
  assert.equal(c.st("constructor"), "c");
  const live = c.parseLive({ resorts: [{ resort: { id: "constructor" }, lifts: [{ id: "x", status: "toString" }] }] }, 1);
  assert.deepEqual(Object.keys(live), []);
});

test("First startet bei Oberläger, der Gipfelwind bleibt vorne", () => {
  const pt = (name, elev) => ({ name, elev, t: Array(48).fill(1), c: Array(48).fill(1), g: Array(48).fill(elev / 50) });
  const st = { schwarzhoren: pt("S", 2928), oberlaeger: pt("O", 1980), grindelwald: pt("G", 1038) };
  const ctx = (cur, x = st) => { const c = app("2026-12-18T12:00:00+01:00", {}, null, cur); c.D = { weather: { src: "MeteoSwiss", t0: "2026-12-17T23:00:00Z", st: x } }; return vm.runInContext("wxCtx()", c); };
  const C = ctx("fi");
  assert.equal(C.S.map(x => x.name).join(), "S,O,G");
  assert.equal(C.S[C.home].name, "O");
  // Alte data.json ohne Gipfel: Oberläger rückt nach vorne und bleibt Startansicht
  const { schwarzhoren, ...old } = st;
  assert.equal(ctx("fi", old).home, 0);
  // Andere Gebiete starten beim höchsten Punkt
  assert.equal(ctx("mu", { schilthorn: pt("Sch", 2969), muerren: pt("M", 1660) }).home, 0);
});

test("Messwert ersetzt die Prognose der laufenden Stunde und klingt über 6 h aus", () => {
  const c = app("2026-12-18T18:28:00+01:00");
  const t0 = Date.parse("2026-12-18T00:00:00Z"), now = Date.parse("2026-12-18T17:28:00Z");
  const t = Array.from({ length: 48 }, (_, k) => k === 30 || k === 20 ? null : 1);
  const x = { name: "Adelboden", t, w: [] };
  const o = (v, ts = "2026-12-18T17:20:00Z") => ({ t: v, ts, n: "Adelboden", e: 1324 });
  const got = c.wxFix(x, o(4), t0, now);
  // 17:20 UTC liegt in der Stunde 17-18 (Index 18): dort gilt der Messwert, danach 5/6, 4/6 ... 0 der Abweichung
  assert.deepEqual(got.t.slice(17, 26), [1, 4, 3.5, null, 2.5, 2, 1.5, 1, 1]);
  assert.equal(got.t[30], null);
  assert.equal(got.obs.n, "Adelboden");
  assert.equal(x.t[18], 1, "Original bleibt unverändert");
  // Messung zur vollen Stunde gehört zur Stunde, die dann endet
  assert.equal(c.wxFix(x, o(2, "2026-12-18T17:00:00Z"), t0, now).t[17], 2);
  // Veraltet, aus der Zukunft, unplausibel weit daneben oder kaputt: Prognose bleibt
  for (const bad of [o(4, "2026-12-18T15:50:00Z"), o(4, "2026-12-18T17:50:00Z"), o(9.5), o(-7.5), o(NaN), o(4, "kaputt"), { ...o(4), t: "4" }, null])
    assert.equal(c.wxFix(x, bad, t0, now), x);
  assert.equal(c.wxFix(x, o(4, "2026-12-16T17:20:00Z"), t0, Date.parse("2026-12-16T17:28:00Z")), x, "Messung vor Prognosebeginn");
  assert.equal(c.wxFix(x, o(8.5), t0, now).t[18], 8.5, "Kaltluftsee & Co.: bis 8° Abweichung gilt die Messung");
  // Messung in der letzten Stunde vor t0 gehört zu Index 0 (diese Stunde endet bei t0)
  assert.equal(c.wxFix(x, o(3, "2026-12-17T23:40:00Z"), t0, Date.parse("2026-12-17T23:50:00Z")).t[0], 3);
  assert.equal(c.wxFix(undefined, o(4), t0, now), undefined);
});

test("Service Worker löscht keine fremden Caches und cached keine Captive-Portal-HTML für data.json", async () => {
  const mk = o => { const m = new Map(Object.entries(o)); return { m, keys: async () => [...m.keys()].map(url => ({ url })), match: async q => m.get(q.url || q), put: async (q, r) => void m.set(q.url || q, r) }; };
  const now = read("sw.js").match(/CACHE = "([^"]+)"/)[1];
  const all = { "cl-old": mk({}), "other-repo-v1": mk({ "http://x/other/a": "keep" }), [now]: mk({}) };
  const on = {};
  let done;
  vm.runInNewContext(read("sw.js"), { self: { addEventListener: (t, f) => (on[t] = f), clients: { claim: async () => {} } }, caches: { open: async k => all[k], keys: async () => Object.keys(all), delete: async k => delete all[k] }, location: { origin: "http://x" }, URL, Response, Promise, setTimeout });
  on.activate({ waitUntil: p => (done = p) });
  await done;
  assert.ok("other-repo-v1" in all, "Fremder Cache auf derselben Origin muss erhalten bleiben");
  assert.ok(!("cl-old" in all));
  // Captive Portal liefert HTTP 200 text/html für data.json -> gespeicherte JSON-Antwort bleibt erhalten
  const portal = async () => new Response("<html>Login</html>", { status: 200, headers: { "content-type": "text/html" } });
  assert.equal(await sw({ url: "data.json", saved: { [ROOT + "data.json"]: '{"ok":true}' }, net: portal }), '{"ok":true}');
});

test("Radarflächen: LV95-Ringe werden zu GeoJSON, ungültige Klassen und Ringe fallen weg", () => {
  const c = app("2026-12-18T10:00:00+01:00");
  const [lon, lat] = c.lv95ToWgs(2600000, 1200000);
  assert.ok(Math.abs(lon - 7.43863) < 1e-4 && Math.abs(lat - 46.95108) < 1e-4, `${lon} ${lat}`);
  const sq = [1000, 1000, 10, 0, 0, 10, -10, 0]; // 1x1 km bei E 2580 / N 1200 km
  const hole = [1002, 1002, 0, 5, 5, 0, 0, -5];
  const f = { v: [[1, [sq]], [9, [sq, hole]], [0, [sq]], [10, [sq]], [2, [[1, 2, "3", 4, 5, 6]]], [3, [[1, 2, 3]], [sq]], [4, [[1, 2, 3, 4], hole]], "x"] };
  const g = c.radGeo(f);
  const j = x => JSON.parse(JSON.stringify(x));
  assert.deepEqual(j(g.features.map(x => x.properties.c)), [1, 9, 3]);
  const ring = g.features[0].geometry.coordinates[0][0];
  assert.equal(ring.length, 5);
  assert.deepEqual(j(ring[0]), j(ring[4]));
  assert.deepEqual(j(ring[0]), j(c.lv95ToWgs(2580000, 1200000)));
  assert.deepEqual(j(ring[1]), j(c.lv95ToWgs(2581000, 1200000)));
  assert.equal(g.features[1].geometry.coordinates[0].length, 2); // Aussenring + Loch
  assert.equal(g.features[2].geometry.coordinates.length, 1); // kaputtes Polygon fällt weg, das gültige bleibt
  assert.equal(c.radGeo(f), g); // je Frame nur einmal umgerechnet
  for (const bad of [null, {}, { v: "x" }, { v: [[1, "x"]] }, { img: "data:image/png;base64,AA" }]) assert.equal(c.radGeo(bad).features.length, 0);
});

test("Radar-Kacheln: einmal laden, frisch aus dem Cache, Byte-Grenze schont die Übersicht, alte werden erneuert", async () => {
  // Cache-Nachbau mit Kopfzeilen, damit x-cl-at / x-cl-size wie im Browser erhalten bleiben
  const mk = () => { const m = new Map(); return { m, keys: async () => [...m.keys()].map(url => ({ url })), match: async q => { const v = m.get(q.url || q); return v && new Response(v.body, { headers: v.headers }); }, put: async (q, r) => void m.set(q.url || q, { body: await r.text(), headers: Object.fromEntries(r.headers) }), delete: async q => m.delete(q.url || q) }; };
  const src = read("sw.js"), budget = +src.match(/TILE_BYTES = ([\d.e]+)/)[1], tiles = src.match(/TILES = "([^"]+)"/)[1], now = src.match(/CACHE = "([^"]+)"/)[1];
  const all = { [tiles]: mk(), [now]: mk(), "cl-v1": mk() };
  const on = {};
  let calls = 0, body = "pbf", net = async () => new Response(body, { status: 200, headers: { "content-type": "application/x-protobuf" } });
  vm.runInNewContext(src, { self: { addEventListener: (t, f) => (on[t] = f), clients: { claim: async () => {} } }, caches: { open: async k => (all[k] ||= mk()), keys: async () => Object.keys(all), delete: async k => delete all[k] }, location: { origin: "http://x" }, fetch: (...a) => (calls++, net(...a)), URL, Response, Headers, Promise, setTimeout, Date });
  const get = async url => { let res; const wait = []; on.fetch({ request: { method: "GET", url, mode: "cors" }, respondWith: r => (res = r), waitUntil: p => wait.push(p) }); if (!res) return null; const t = await (await res).text(); await Promise.all(wait); await Promise.all(wait); return t; };
  const Z = (z, i) => `https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.relief.vt/v1.0.0/${z}/1/${i}.pbf`;
  assert.equal(await get(Z(7, 0)), "pbf");
  assert.equal(calls, 1);
  const stored = all[tiles].m.get(Z(7, 0));
  assert.ok(+stored.headers["x-cl-at"] > 0 && stored.headers["x-cl-size"] === "3", "eigene Zeit und Grösse gespeichert");
  net = off;
  assert.equal(await get(Z(7, 0)), "pbf"); // ohne Netz aus dem Cache
  assert.equal(calls, 1, "frische Kachel wird nicht neu geladen");
  net = async () => new Response("<html>Login</html>", { status: 200, headers: { "content-type": "text/html" } });
  await get(Z(7, 1));
  assert.ok(!all[tiles].m.has(Z(7, 1)), "Captive-Portal-Seite wird nicht als Kachel gespeichert");
  // Byte-Grenze: 30 Übersichtskacheln + 60 Detailkacheln je 200 KB = 18 MB > 15 MB
  const size = 200e3, put = (u, at) => all[tiles].m.set(u, { body: "x", headers: { "x-cl-at": String(at), "x-cl-size": String(size) } });
  all[tiles].m.clear();
  for (let i = 0; i < 30; i++) put(Z(6, i), Date.now() - 1000 + i);
  for (let i = 0; i < 60; i++) put(Z(10, i), Date.now() - 2000 + i);
  net = async () => new Response("pbf", { status: 200 });
  await get(Z(9, 99));
  const kept = [...all[tiles].m.keys()], total = kept.reduce((n, u) => n + +all[tiles].m.get(u).headers["x-cl-size"], 0);
  assert.ok(total <= budget, `${total} <= ${budget}`);
  assert.equal(kept.filter(u => u.includes("/6/1/")).length, 30, "Übersicht bleibt");
  assert.ok(kept.includes(Z(9, 99)), "die eben geladene Kachel bleibt");
  assert.ok(!kept.includes(Z(10, 0)) && kept.includes(Z(10, 59)), "älteste Detailkacheln fallen zuerst");
  // Genutzte Kachel: x-cl-used wird nachgeführt (ohne Netz, x-cl-at bleibt), und sie fällt nach der letzten Nutzung
  all[tiles].m.clear();
  const old = String(Date.now() - 3 * 864e5);
  for (let i = 0; i < 80; i++) all[tiles].m.set(Z(10, i), { body: "x", headers: { "x-cl-at": old, "x-cl-used": String(Date.now() - 2 * 864e5 + i), "x-cl-size": String(size) } });
  const before = calls;
  assert.equal(await get(Z(10, 0)), "x");
  assert.equal(calls, before, "Nachführen braucht kein Netz");
  assert.equal(all[tiles].m.get(Z(10, 0)).headers["x-cl-at"], old);
  assert.ok(+all[tiles].m.get(Z(10, 0)).headers["x-cl-used"] > Date.now() - 6e4);
  await get(Z(9, 100));
  assert.ok(all[tiles].m.has(Z(10, 0)) && !all[tiles].m.has(Z(10, 1)), "zuletzt genutzt bleibt, länger ungenutzt fällt");
  // Alte oder ungestempelte Kachel (frühere Version): sofort aus dem Cache, im Hintergrund erneuert
  all[tiles].m.set(Z(8, 1), { body: "uralt", headers: { "x-cl-at": "1", "x-cl-size": "5" } });
  all[tiles].m.set(Z(8, 2), { body: "ohne", headers: {} });
  net = async () => new Response("frisch", { status: 200 });
  assert.equal(await get(Z(8, 1)), "uralt");
  assert.equal(all[tiles].m.get(Z(8, 1)).body, "frisch");
  assert.equal(await get(Z(8, 2)), "ohne");
  assert.equal(all[tiles].m.get(Z(8, 2)).body, "frisch");
  assert.equal(await get("https://evil.example/tiles/ch.swisstopo.base.vt/1.pbf"), null);
  assert.equal(await get("https://vectortiles.geo.admin.ch/styles/x.json"), null);
  let done;
  on.activate({ waitUntil: p => (done = p) });
  await done;
  assert.deepEqual(Object.keys(all).sort(), [now, tiles].sort());
});

test("Radar behält beim neuen Zeichnen die gezeigte Zeit, «Jetzt» folgt dem neuesten Frame", () => {
  const c = app("2026-12-18T10:00:00+01:00");
  const fr = ts => ts.map(([t, fc]) => ({ t, fc }));
  const a = fr([[100], [200], [300], [400, 1], [500, 1]]);
  assert.deepEqual([...c.radPick(a, 0)], [2, 2]); // Jetzt = letzter gemessener Frame
  assert.deepEqual([...c.radPick(a, 200)], [2, 1]); // angehaltene Archivzeit bleibt
  assert.deepEqual([...c.radPick(a, 500)], [2, 4]); // Prognosezeit bleibt
  const b = fr([[200], [300], [400], [500, 1]]); // neue Daten: Fenster um einen Frame weiter
  assert.deepEqual([...c.radPick(b, 200)], [2, 0]); // dieselbe Zeit, anderer Index
  assert.deepEqual([...c.radPick(b, 100)], [2, 2]); // Zeit nicht mehr vorhanden -> Jetzt
  assert.deepEqual([...c.radPick(b, 0)], [2, 2]);
  assert.deepEqual([...c.radPick(fr([[1, 1], [2, 1]]), 0)], [1, 1]); // nur Prognose: letzter Frame
});

// Leisten unter den Karten: kleine Umgebung mit echten Funktionen aus index.html
function panels(extra = "") {
  const ctx = vm.createContext({ Math, Date, String, Array, Intl });
  const src = ["esc", "HM_FMT", "HOUR", "zh", "old", "timeTxt", "AREA", "SN_BRK", "snTxt", "RAD_BRK", "RAD_COL", "barHtml", "snowPanelHtml", "radWord", "fmtRadTime", "resOf", "radMainHtml", "radBarHtml", "bezier"].map(pick).join("\n");
  const col = html.match(/SN_COL=(\[[^\]]+\])/)[1];
  vm.runInContext(`var D=null,cur="fi",SN_COL=${col},rad={res:"",snErr:false,snSel:null,idx:0,nowIdx:0},radMs=()=>Date.now();${extra}` + src.replace(/^const (\w+)=/gm, "var $1="), ctx);
  return ctx;
}
const marked = h => [...h.matchAll(/<i( class="on")?/g)].findIndex(m => m[1]) + 1;

test("Schneehöhenkarte: Klassentexte, Hinweise, gewähltes Gebiet und Punkt", () => {
  const ctx = panels();
  assert.deepEqual([0, 1, 5, 8, 9].map(ctx.snTxt), ["unter 5 cm", "5 bis 20 cm", "120 bis 200 cm", "mehr als 400 cm", "unter 5 cm"]);
  assert.equal(ctx.SN_BRK.length, ctx.SN_COL.length);
  assert.match(ctx.snowPanelHtml(), /Zurzeit ist keine/);
  ctx.D = { snowmap: { off: true } };
  assert.match(ctx.snowPanelHtml(), /November bis Juni/);
  ctx.D = { snowmap: { t: "2026-12-28T05:00:00+00:00" }, lifts: { areas: { fi: { snow: 82, newsnow: 7 }, mu: { snow: 120 }, gw: { snow: null } } } };
  assert.match(ctx.snowPanelHtml(), /Grindelwald-First<\/strong><small>am Berg · \+7 cm neu<\/small><\/div><b>82</);
  assert.equal(marked(ctx.snowPanelHtml()), 4);
  ctx.D.snowmap.t = "2026-01-05T05:00:00+00:00";
  assert.match(ctx.snowPanelHtml(), /class="warn">Karte /); // alte Karte: Hinweisfarbe
  assert.match(ctx.snowPanelHtml(), /href="https:\/\/www\.slf\.ch"/);
  ctx.rad.res = "mu"; // genau auf der Grenze gehört zur höheren Klasse
  assert.match(ctx.snowPanelHtml(), /Mürren-Schilthorn[\s\S]*<b>120</);
  assert.equal(marked(ctx.snowPanelHtml()), 5);
  ctx.rad.res = "gw";
  assert.match(ctx.snowPanelHtml(), /<b>–</);
  assert.equal(marked(ctx.snowPanelHtml()), 0);
  ctx.rad.snSel = { k: 4, ll: [8, 46] };
  assert.match(ctx.snowPanelHtml(), /Gewählter Punkt[\s\S]*80 bis 120 cm/);
  ctx.rad.snHov = { k: 0, ll: [8, 46] }; // die Stelle unter der Maus geht vor
  assert.match(ctx.snowPanelHtml(), /Am Mauszeiger[\s\S]*unter 5 cm/);
  assert.equal(marked(ctx.snowPanelHtml()), 0);
  ctx.rad.snErr = true;
  assert.match(ctx.snowPanelHtml(), /konnte nicht geladen/);
});

test("Radarleiste: Wert, Zustand und Klasse des gewählten Gebiets", () => {
  const ctx = panels();
  assert.equal(ctx.RAD_BRK.length, ctx.RAD_COL.length);
  const f = { t: 1798434000, at: { fi: 0.1, mu: 12.6, gw: 0.2 }, sn: { gw: true } };
  assert.match(ctx.radMainHtml(f), /Grindelwald-First<\/strong><small>Live · 06:00<[\s\S]*Trocken/);
  assert.equal(marked(ctx.radBarHtml(f)), 0);
  ctx.rad.res = "mu";
  assert.match(ctx.radMainHtml(f), /<b>12\.6<small class="u"> mm\/h<\/small><small>Stark</);
  assert.equal(marked(ctx.radBarHtml(f)), 6);
  ctx.rad.res = "gw";
  assert.match(ctx.radMainHtml(f), /0\.2[\s\S]*Schnee/);
  assert.equal(marked(ctx.radBarHtml(f)), 1);
  ctx.rad.idx = 1;
  assert.match(ctx.radMainHtml(f), /Rückblick/);
  assert.match(ctx.radMainHtml({ ...f, fc: true }), /Prognose/);
  // Kartenbewegung läuft im Takt der CSS-Kurve: von 0 nach 1, nie rückwärts
  const e = ctx.bezier(0.32, 0.72, 0, 1), v = [0, 0.1, 0.3, 0.6, 0.9, 1].map(e);
  assert.ok(Math.abs(v[0]) < 1e-3 && Math.abs(v[5] - 1) < 1e-3);
  assert.ok(v.every((x, k) => !k || x >= v[k - 1]));
});
