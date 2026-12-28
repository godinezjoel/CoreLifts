import datetime as dt
import pathlib
import re
import sys
import unittest
from unittest.mock import Mock, patch

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import update  # noqa: E402


class _FakeStream:
    def __init__(self, lines):
        self._lines = [l.encode("latin-1") for l in lines]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_lines(self, chunk_size=None):
        return iter(self._lines)


class TestUpdate(unittest.TestCase):
    def test_parse_resort_maps_lifts_tracks_and_filters_noise(self):
        sample = {
            "lastUpdated": "2026-12-12T17:55:03Z",
            "resorts": [{
                "lastUpdated": "2026-12-12T09:20:13Z",
                "resort": {
                    "id": "grindelwald_first",
                    "valley": {"elevation": 1034},
                    "peak": {"elevation": 2168},
                },
                "summary": {
                    "pistes": {"metersOpen": 4810, "metersTotal": 58280},
                    "lifts": {"open": 2, "total": 7},
                    "peakSnow": {"heightInCm": 88, "last24hInCm": 51, "condition": "POWDER"},
                    "avalancheRisk": {"level": 3},
                    "messages": {"de": ["*** Wochenendbetrieb ***"]},
                },
                "lifts": [
                    {"id": "fi_grindel", "name": "Grindel", "liftType": "CHAIR_LIFT_4_SEATS", "status": "OPEN", "showInReport": True, "orderInReport": 2},
                    {"name": "Oberjoch", "liftType": "CHAIR_LIFT_4_SEATS", "status": "IN_PREPARATION", "showInReport": True, "orderInReport": 1},
                    {"name": "Oberjoch", "liftType": "CHAIR_LIFT_4_SEATS", "status": "CLOSED", "showInReport": True, "orderInReport": 3},
                    {"name": "Hidden", "liftType": "SKI_LIFT", "status": "OPEN", "showInReport": False, "orderInReport": 4},
                    {"name": "Lawine", "liftType": "AVALANCHE_INFO", "status": "OPEN", "showInReport": True, "orderInReport": 5},
                ],
                "tracks": [
                    {"id": "fi_10", "name": "10 Oberjoch", "trackType": "PISTE_MEDIUM", "status": "OPEN", "showInReport": True, "orderInReport": 1},
                    {"name": "Panda Park", "trackType": "FUN", "status": "OPEN", "showInReport": True, "orderInReport": 2},
                    {"name": "Winterweg", "trackType": "HIKING", "status": "OPEN", "showInReport": True, "orderInReport": 3},
                    {"name": "Sommerweg", "trackType": "REPLACEMENT", "status": "OPEN", "showInReport": True, "orderInReport": 4},
                ],
            }],
        }
        got = update.parse_resort(sample)
        fi = got["areas"]["fi"]
        self.assertEqual(fi["stamp"], "2026-12-12T09:20:13Z")  # Zeit des Gebiets, nicht des ganzen Feeds
        self.assertEqual(fi["km"], [5, 58])
        self.assertEqual(fi["lifts"], [2, 7])
        self.assertEqual(fi["quality"], "Pulver")
        self.assertEqual(fi["info"], "Wochenendbetrieb")
        items = fi["groups"][0]["items"]
        self.assertEqual(items, [
            {"n": "Oberjoch", "s": "p", "k": "chair"},
            {"n": "Grindel", "s": "o", "id": "fi_grindel", "k": "chair"},
        ])
        self.assertEqual(fi["sections"], {
            "Pisten": [{"n": "10 Oberjoch", "s": "o", "id": "fi_10", "d": "intermediate"}],
            "Parks": [{"n": "Panda Park", "s": "o"}],
        })

    def test_parse_resort_empty_raises(self):
        with self.assertRaises(ValueError):
            update.parse_resort({"lastUpdated": "2026-12-12T17:55:03Z", "resorts": []})

    def test_parse_adelboden_maps_lifts_and_sections(self):
        sample = '''
        <div id="tab-accordion-46Collapselifts">
          <div class="facilities-item foo">
            <span class="icon-facility-9"></span>
            <span class="facilities-item__title">Oey - Bergläger</span>
            <span class="facilities-item__state-icon bg-success me-2"></span>
          </div>
          <div class="facilities-item foo">
            <span class="icon-facility-6"></span>
            <span class="facilities-item__title">Boden - Chuenisbärgli</span>
            <span class="facilities-item__state-icon bg-danger me-2"></span>
          </div>
          <div class="facilities-item foo">
            <span class="icon-facility-2"></span>
            <span class="facilities-item__title">Brenggen</span>
            <span class="facilities-item__state-icon bg-warning me-2"></span>
          </div>
        </div>
        <div id="tab-accordion-46Headingslopes"></div>
        <div id="tab-accordion-46Collapseslopes">
          <div class="facilities-item foo">
            <span class="facilities-item__title">Brenggen, Nr. 31</span>
            <span class="facilities-item__state-icon bg-success me-2"></span>
          </div>
        </div>
        <div id="tab-content-35"></div>
        '''
        ad = update.parse_adelboden(sample)
        self.assertEqual(ad["lifts"], [1, 3])
        self.assertEqual([g["g"] for g in ad["groups"]], ["Gondelbahnen", "Sesselbahnen", "Skilifte"])
        self.assertEqual(ad["groups"][0]["items"], [{"n": "Oey - Bergläger", "s": "o", "k": "gondola"}])
        self.assertEqual(ad["groups"][1]["items"], [{"n": "Boden - Chuenisbärgli", "s": "c", "k": "chair"}])
        self.assertEqual(ad["groups"][2]["items"], [{"n": "Brenggen", "s": "p", "k": "drag"}])
        self.assertEqual(ad["sections"], {"Pisten": [{"n": "Brenggen, Nr. 31", "s": "o"}]})

    def test_parse_adelboden_empty_raises(self):
        with self.assertRaises(ValueError):
            update.parse_adelboden("<html><body>no lifts</body></html>")

    def test_extract_close_time(self):
        self.assertEqual(update._extract_close_time("Betriebszeiten 09:00 - 16:15"), "16:15")
        self.assertEqual(update._extract_close_time("8:20 - 16:50"), "16:50")
        self.assertEqual(update._extract_hours("Betriebszeiten 8:20 - 16:50"), ("08:20", "16:50"))
        ad_html = "05.12.2026 - 15.01.2027 | 08:00 - 16:30 16.01.2027 - 04.04.2027 | 08:00 - 17:00"
        self.assertEqual(update._extract_close_time(ad_html, dt.date(2026, 12, 13)), "16:30")
        self.assertEqual(update._extract_close_time(ad_html, dt.date(2027, 2, 10)), "17:00")
        self.assertEqual(update._extract_hours(ad_html, dt.date(2026, 12, 13)), ("08:00", "16:30"))

    def test_parse_hours_live_texts(self):
        dec, feb = dt.date(2026, 12, 16), dt.date(2027, 2, 2)
        laeger = "Saisonzeiten: 12.12.2026 bis 04.04.2027 Betriebszeiten Täglich 09:00 – 16:00 Uhr / ab 30.01.2027 bis 16:30 Uhr **Anlagetyp** 4er"
        self.assertEqual(update.parse_hours(laeger, dec), {"from": "09:00", "to": "16:00"})
        self.assertEqual(update.parse_hours(laeger, dt.date(2027, 1, 29)), {"from": "09:00", "to": "16:00"})
        self.assertEqual(update.parse_hours(laeger, dt.date(2027, 1, 30)), {"from": "09:00", "to": "16:30"})
        wm = ("Saisonzeiten: 12. Dezember 2026 bis 04. April 2027 Betriebszeiten: Bergfahrt: Täglich 08:15-16:15 Uhr / ab 30.01.2027 bis 16:45 Uhr "
              "Talfahrt: Täglich 08:15-16:30 Uhr / ab 30.01.2027 bis 17:00 Uhr Beförderungskapazität: 800 Pers./h")
        self.assertEqual(update.parse_hours(wm, dec), {"from": "08:15", "to": "16:30", "up": "16:15"})
        self.assertEqual(update.parse_hours(wm, feb), {"from": "08:15", "to": "17:00", "up": "16:45"})
        self.assertEqual(update.parse_hours("Täglich 08.30 - 16.00 Uhr **Anlagetyp** 6er", dec), {"from": "08:30", "to": "16:00"})
        gm = ("Saisonzeiten: 07.12.{0} bis 06.04.{1} 7. Dezember {0} bis 24. Januar {1} ab Grindelwald Terminal: 8.00 – 16.00 Uhr Letzte Talfahrt ab Männlichen: 16.30 Uhr "
              "25. Januar bis 6. April {1} ab Grindelwald Terminal: 8.00 – 16.30 Uhr Letzte Talfahrt ab Männlichen: 17.00 Uhr")
        self.assertEqual(update.parse_hours(gm.format(2024, 2025), dec), {})  # abgelaufene Saison
        self.assertEqual(update.parse_hours(gm.format(2026, 2027), dec), {"from": "08:00", "to": "16:30", "up": "16:00"})
        self.assertEqual(update.parse_hours(gm.format(2026, 2027), feb), {"from": "08:00", "to": "17:00", "up": "16:30"})
        self.assertEqual(update.parse_hours("Letzte Bergfahrt für Skifahrer: 15:10 Uhr", dec), {"up": "15:10"})
        self.assertEqual(
            update.parse_hours("Letzte Bergfahrt für Skifahrer: 15:00 Uhr bis Schilthorn 15:10 Uhr bis Birg", dec),
            {"up": "15:10", "upn": "15:00 bis Schilthorn, 15:10 bis Birg"},
        )
        self.assertEqual(update.parse_hours(None, dec), {})
        # Adelboden: ohne Doppelpunkt und ohne «Uhr»
        ad = "05.12.2026 - 15.01.2027 | 08:00 - 16:30 Letzte Bergfahrt 16:00 Letzte Talfahrt 16:30 16.01.2027 - 04.04.2027 | 08:00 - 17:00 Letzte Bergfahrt 16:30 Letzte Talfahrt 17:00"
        self.assertEqual(update.parse_hours(ad, dec), {"from": "08:00", "to": "16:30", "up": "16:00"})
        self.assertEqual(update.parse_hours(ad, feb), {"from": "08:00", "to": "17:00", "up": "16:30"})
        # Zeiten vor den Saisondaten
        self.assertEqual(update.parse_hours("täglich 09:00 - 16:00 Uhr Saisonzeiten: 12.12.2026 bis 04.04.2027", dec), {"from": "09:00", "to": "16:00"})

    def test_area_hours_filters_commuter_transit(self):
        groups = [{"g": "Bahnen", "items": [
            {"n": "Stechelberg - Gimmelwald", "s": "o", "from": "06:25", "to": "23:57"},
            {"n": "Gimmelwald - Mürren", "s": "o", "from": "06:30", "to": "00:04"},
            {"n": "Mürren - Birg", "s": "o", "from": "08:00", "to": "17:00"},
            {"n": "Birg - Schilthorn", "s": "o", "from": "08:25", "to": "16:50"},
        ]}]
        self.assertEqual(update._area_hours(groups), ["06:25", "17:00"])

    def test_parse_avalanche(self):
        sample = {
            "bulletins": [
                {"regions": [{"regionID": "CH-1226"}], "dangerRatings": [{"mainValue": "considerable"}]},
                {"regions": [{"regionID": "CH-1242"}, {"regionID": "CH-1234"}], "dangerRatings": [{"mainValue": "moderate"}, {"mainValue": "high"}]},
            ]
        }
        self.assertEqual(update.parse_avalanche(sample), {"gw": 4, "fi": 4, "mu": 4, "ad": 3})
        with self.assertRaises(ValueError):
            update.parse_avalanche({"bulletins": []})

    def test_merge_ranges_and_first_row(self):
        self.assertEqual(update._merge_ranges([(10, 20), (21, 30), (50, 60)]), [(10, 30), (50, 60)])
        buf = b"partial\n4270;1;202612120100;-3.4\ntrailing"
        self.assertEqual(update._first_row(buf), (1, "4270", 202612120100))

    def test_ms_rows_time_and_point_sorted(self):
        time_sorted = [
            "point_id;Date;tre200h0",
            "1028;202601010100;-5.2",
            "4824;202601010100;-2.1",
            "1028;202601010200;-4.8",
            "1028;202601010300;-4.0",
            "4824;202601010200;-1.9",
        ]
        point_sorted = [
            "point_id;Date;tre200h0",
            "1028;202601010100;-5.2",
            "1028;202601010300;-4.0",
            "4824;202601010200;-1.9",
        ]
        with patch.object(update.SESSION, "get", return_value=_FakeStream(time_sorted)):
            got = update.ms_rows("tre200h0", "202601010000", {1028, 4824}, "202601010100", "202601010200")
        self.assertEqual(got, {(1028, "202601010100"): -5.2, (4824, "202601010100"): -2.1, (1028, "202601010200"): -4.8})

        with patch.object(update.SESSION, "get", return_value=_FakeStream(point_sorted)):
            got = update.ms_rows("tre200h0", "202601010000", {1028, 4824}, "202601010100", "202601010200")
        self.assertEqual(got, {(1028, "202601010100"): -5.2, (4824, "202601010200"): -1.9})

    def test_ms_latest_run_survives_transient_error(self):
        ok_resp = Mock(status_code=200)
        calls = {"n": 0}

        def fake_head(url, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise requests.ConnectionError("transient blip")
            return ok_resp

        now = dt.datetime(2026, 1, 15, 10, 30, tzinfo=dt.timezone.utc)
        with patch.object(update.SESSION, "head", side_effect=fake_head), patch.object(update.time, "sleep"):
            run = update.ms_latest_run(now)
        self.assertEqual(run, "202601151000")
        self.assertEqual(calls["n"], len(update.MS_HOURLY) + 1)

    def test_parse_slf_all_stations_fail_raises(self):
        stations = [{"code": "SCH2", "label": "Schilthorn", "elevation": 2360, "lon": 7.87, "lat": 46.56, "type": "SNOW_FLAT"}]

        def fake_get(url, **kw):
            if url.endswith("/imis/stations"):
                return Mock(json=lambda: stations)
            if url.endswith("/imis/daily-snow") or url.endswith("/imis/measurements") or url.endswith("/study-plot/stations"):
                return Mock(json=lambda: [])
            raise RuntimeError("station timeout")

        with patch.object(update, "get", side_effect=fake_get):
            with self.assertRaises(ValueError):
                update.parse_slf()

    def test_parse_slf_bulk(self):
        """Eine Abfrage für alle IMIS-Stationen, ausgewertet werden nur die eigenen Gebiete."""
        st = [
            {"code": "SCH2", "label": "Schilthorn", "elevation": 2360.4, "lon": 7.87, "lat": 46.56, "type": "SNOW_FLAT"},
            {"code": "DAV2", "label": "Bärentälli", "elevation": 2558, "lon": 9.8194, "lat": 46.6989, "type": "SNOW_FLAT"},
            {"code": "SCH1", "label": "Schilthorn", "elevation": 2970, "lon": 7.86, "lat": 46.55, "type": "WIND"},
            {"code": "FAR1", "label": "Ausland", "elevation": 1000, "lon": 12.0, "lat": 47.0, "type": "SNOW_FLAT"},
            {"code": "BAD!", "label": "x", "elevation": 1, "lon": 8.0, "lat": 46.6, "type": "SNOW_FLAT"},
        ]
        ms = [
            {"station_code": "SCH2", "measure_date": "2026-12-20T20:00:00Z", "HS": 101.6, "TA_30MIN_MEAN": -5.0},
            {"station_code": "SCH2", "measure_date": "2026-12-20T20:30:00Z", "HS": None, "TA_30MIN_MEAN": -5.2},
            {"station_code": "SCH2", "measure_date": "2026-12-20T19:30:00Z", "HS": 99.0},
            {"station_code": "DAV2", "measure_date": "2026-12-20T20:30:00Z", "HS": 85.2},
            {"station_code": "SCH1", "measure_date": "2026-12-20T20:30:00Z", "VW_30MIN_MEAN": 5.0},
            {"station_code": "FAR1", "measure_date": "2026-12-20T20:30:00Z", "HS": 50.0},
        ]
        daily = [{"station_code": "SCH2", "measure_date": f"2026-12-{d}T00:00:00", "HS": 90.0, "HN_1D": v} for d, v in ((18, 2.0), (19, 3.0), (20, 4.6))]
        bodies = {"imis/stations": st, "imis/measurements": ms, "imis/daily-snow": daily}
        seen = []

        def fake_get(url, **kw):
            path = url.split("/public/api/", 1)[1]
            seen.append((path, kw.get("params")))
            return Mock(json=lambda: bodies[path])

        with patch.object(update, "get", side_effect=fake_get):
            snow, wind = update.parse_slf_auto()
        self.assertEqual(len(seen), 3)  # keine Einzelabfragen je Station mehr
        self.assertIn(("imis/daily-snow", {"period_in_days": 3}), seen)
        self.assertEqual([s["code"] for s in snow], ["SCH2"])
        self.assertEqual(snow[0]["series"], [99.0, 101.6, None])
        self.assertEqual(snow[0]["hn_d"], {"2026-12-18": 2.0, "2026-12-19": 3.0, "2026-12-20": 4.6})
        self.assertEqual([w["code"] for w in wind], ["SCH1"])

    def test_parse_slf_manual(self):
        sp = [
            {"code": "1MR0", "label": "Mürren", "elevation": 1650, "lon": 7.89, "lat": 46.56},
            {"code": "5DF0", "label": "Davos", "elevation": 1560, "lon": 9.85, "lat": 46.81},
        ]
        local = [{"station_code": "1MR0", "measure_date": "2026-12-20T06:30:00Z", "HS": 42.0, "HN_1D": 2.0}]
        bodies = {"study-plot/stations": sp, "study-plot/station/1MR0/measurements": local}
        with patch.object(update, "get", side_effect=lambda url, **kw: Mock(json=lambda: bodies[url.split("/public/api/", 1)[1]])):
            manual = update.parse_slf_manual()
        self.assertEqual([(m["code"], m["hs"]) for m in manual], [("1MR0", 42.0)])

    # Quadrat 1 km x 1 km um die Zellmitte (E 2600, N 1150 km); Punkte liegen auf Zellkanten
    SNOW_COORDS = {"system": "LV95", "x_min": 279.5, "x_max": 909.5, "x_count": 631, "y_min": -70.0, "y_max": 390.0, "y_count": 461}
    SNOW_LEGEND = [{"min": b, "color": c} for b, c in zip(
        (5, 20, 50, 80, 120, 200, 300, 400), ("#CDFFCD", "#99F0B2", "#53BD9F", "#3296B4", "#0570B0", "#05508C", "#610333", "#4D000F"))]

    @staticmethod
    def _snow_ring(**kw):
        # (640,441) -> (641,440) -> (642,441) -> (641,442)
        return {"i": 640, "j": 441, "o": "2468", "d": "NLNNLN", "l": 0, **kw}

    def _snow_data(self, *areas):
        return {"coords": self.SNOW_COORDS, "areas": [{"color": c, "shapes": [[r]]} for c, r in areas]}

    def test_snowmap_shapes(self):
        ring = self._snow_ring()
        got = update.snowmap_shapes(self._snow_data(("ffffff", ring), ("4D000F", ring), ("cdffcd", ring), ("333e48", ring)), self.SNOW_LEGEND)
        self.assertEqual([c[0] for c in got], [1, 8, 9])
        self.assertTrue(update.valid_shapes(got))
        # i=640 -> E 2599.5 km, j=441 -> N 1150.0 + 0.2 km; danach auf der waagrechten Kante bei N 1150.0 + 4/10
        self.assertEqual(update._decode_ring(got[0][1][0]), [(1195, 1498), (1199, 1500), (1205, 1494), (1203, 1490)])
        for bad in (
            self._snow_ring(d="NLNN"), self._snow_ring(d="NLNNLZ"), self._snow_ring(o="24x8"), self._snow_ring(i=641),
            self._snow_ring(d="NLNNON"), self._snow_ring(i="640"), self._snow_ring(i=6400),
        ):
            with self.assertRaises(ValueError, msg=bad):
                update.snowmap_shapes(self._snow_data(("cdffcd", bad)), self.SNOW_LEGEND)
        for data, legend in (
            (self._snow_data(("123456", ring)), self.SNOW_LEGEND), (self._snow_data(("ffffff", ring)), self.SNOW_LEGEND), (self._snow_data(), self.SNOW_LEGEND),
            (self._snow_data(("cdffcd", ring)), self.SNOW_LEGEND[1:]), (self._snow_data(("cdffcd", ring)), [{"min": 10, "color": "#CDFFCD"}]),
        ):
            with self.assertRaises(ValueError):
                update.snowmap_shapes(data, legend)

    def test_parse_snowmap(self):
        ver, pic = "20261228_0956", "/product/output/snow/image/heights/version__20261228_0956/snow-height_20261228_0500.json"

        def run(url=pic, old=None):
            bodies = {
                "versions.json": {"snow/maps/heights": ver},
                "animation.json": {"legend": self.SNOW_LEGEND, "map_images": [{"pictures": [{"url": url, "timestamp": 1798434000}]}]},
                "snow-height_20261228_0500.json": self._snow_data(("cdffcd", self._snow_ring())),
            }
            with patch.object(update, "get", side_effect=lambda u, **kw: Mock(json=lambda: bodies[u.rsplit("/", 1)[1]])) as g:
                return update.parse_snowmap(old), g.call_count

        (v, t, shapes), calls = run()
        self.assertEqual((v, t, shapes[0][0], calls), (ver, "2026-12-28T05:00:00+00:00", 1, 3))
        self.assertEqual(run(old=ver), (None, 1))  # bekannte Version: nur die Versionsliste
        with self.assertRaises(ValueError):
            run(url="https://evil.example/x.json")

    def test_snowmap_once_a_day_and_fallback(self):
        def at(d, h, m=0, month=12):
            return dt.datetime(2026, month, d, h, m, tzinfo=dt.timezone.utc)

        t = "2026-12-28T05:00:00+00:00"
        self.assertTrue(update.snowmap_due({}, at(28, 3)))
        self.assertFalse(update.snowmap_due({"t": t}, at(28, 20)))  # heutige Karte da
        self.assertFalse(update.snowmap_due({"t": t}, at(29, 5)))  # vor 7 Uhr
        self.assertTrue(update.snowmap_due({"t": t}, at(29, 7)))
        self.assertFalse(update.snowmap_due({"t": t, "ts": at(29, 7).isoformat()}, at(29, 7, 15)))
        self.assertTrue(update.snowmap_due({"t": t, "ts": at(29, 7).isoformat()}, at(29, 7, 30)))

        v = [[1, [[10, 10, 5, 0, 0, 5]]]]
        prev, file = {"ver": "a", "t": t}, {"t": t, "v": v}
        with patch.object(update, "parse_snowmap", side_effect=ValueError("test")) as p:
            state, got = update.update_snowmap(prev, file, at(29, 8))
            self.assertEqual((state["t"], got), (t, file))  # letzte gute Karte bleibt
            self.assertEqual(update.update_snowmap(prev, file, at(31, 8))[1], None)  # nach 3 Tagen nicht mehr
            p.reset_mock()
            self.assertEqual(update.update_snowmap(prev, file, at(1, 8, month=8)), ({"off": True}, None))
            p.assert_not_called()  # Sommer: keine Abfrage
        with patch.object(update, "parse_snowmap", return_value=("b", "2026-12-29T05:00:00+00:00", v)) as p:
            state, got = update.update_snowmap(prev, file, at(29, 8))
            p.assert_called_once_with("a")
            self.assertEqual((state["ver"], state["t"], got["t"]), ("b", "2026-12-29T05:00:00+00:00", "2026-12-29T05:00:00+00:00"))
            # Fehlt snow.json oder passt sie nicht dazu, wird sofort neu geholt, auch wenn die Version bekannt ist
            for broken in ({}, {"t": "x", "v": v}, {"t": t, "v": [[1, [["<b>"]]]]}):
                p.reset_mock()
                update.update_snowmap({**prev, "ts": at(28, 20).isoformat()}, broken, at(28, 20, 1))
                p.assert_called_once_with(None)

    def test_parse_radar(self):
        import struct, zlib
        self.assertEqual(update._rzc_ts("rzc263491345vl.001.h5"), int(dt.datetime(2026, 12, 15, 13, 45, tzinfo=dt.timezone.utc).timestamp()))
        self.assertIsNone(update._rzc_ts("cpc2634913400_00060.001.h5"))
        # Build a tiny synthetic 710x640 float64 MeteoSwiss CCS4 grid with rain near Grindelwald-Wengen
        vals = [0.0] * (710 * 640)
        e, n = update._wgs_to_lv95(7.955, 46.595)
        rc, rr = int(round((e - 2255000) / 1000.0)), int(round((1480000 - n) / 1000.0))
        vals[rr * 710 + rc] = 3.5
        fake_h5 = b"\x89HDF\r\n\x1a\n" + zlib.compress(struct.pack(f">{len(vals)}d", *vals))
        frame = update.decode_rzc_frame(fake_h5, 1797342300)
        # Ein nasser Pixel (3.5 mm/h, Klasse 2 bis 4 mm/h) wird zu je einer Fläche der Klassen 1 bis 3 rund um den Punkt
        self.assertEqual([c[0] for c in frame["v"]], [1, 2, 3])
        self.assertTrue(update.valid_shapes(frame["v"]))
        self.assertNotIn("img", frame)
        self.assertEqual(frame["at"]["gw"], 3.5)
        self.assertEqual(frame["at"]["ad"], 0.0)
        # Trockener Frame: keine Flächen
        dry_h5 = b"\x89HDF\r\n\x1a\n" + zlib.compress(struct.pack(f">{len(vals)}d", *([0.0] * len(vals))))
        dry = update.decode_rzc_frame(dry_h5, 1797342300)
        self.assertEqual(dry["v"], [])
        # Forecast frame with snow at Grindelwald-Wengen (-2.5 C) and rain at Adelboden (+4.0 C)
        eg_e, eg_n = update._wgs_to_lv95(7.955, 46.595)
        ad_e, ad_n = update._wgs_to_lv95(7.510, 46.463)
        k1, k2 = (1797345900, b"1", b"1"), (1797345900, b"2", b"1")
        fc = update.build_forecast_radar_frame(
            1797345900,
            [
                (k1, int(round((eg_e - 2480000) / 1000)), int(round((1300000 - eg_n) / 1000)), 2.2),
                (k2, int(round((ad_e - 2480000) / 1000)), int(round((1300000 - ad_n) / 1000)), 1.4),
            ],
            {k1: -2.5, k2: 4.0},
        )
        self.assertTrue(fc["fc"])
        self.assertEqual([c[0] for c in fc["v"]], [1, 2, 3])
        self.assertTrue(update.valid_shapes(fc["v"]))
        self.assertEqual(fc["at"]["gw"], 2.2)
        self.assertEqual(fc["sn"].get("gw"), 1)
        self.assertNotIn("ad", fc["sn"])
        # Schnee knapp unter 0.2 mm/h (Rundungsrest): bekommt eine Fläche, also auch das Schnee-Kennzeichen
        fc = update.build_forecast_radar_frame(1797345900, [(k1, int(round((eg_e - 2480000) / 1000)), int(round((1300000 - eg_n) / 1000)), 0.2 - 5e-7)], {k1: -2.5})
        self.assertEqual([c[0] for c in fc["v"]], [1])
        self.assertEqual(fc["at"]["gw"], 0.2)
        self.assertEqual(fc["sn"], {"gw": 1})
        # Empty STAC raises
        with patch.object(update, "get", return_value=Mock(json=lambda: {"assets": {}})):
            with self.assertRaises(ValueError):
                update.parse_radar(dt.datetime(2026, 12, 15, 13, 50, tzinfo=dt.timezone.utc))

    def test_radar_shapes(self):
        """Konturen je MeteoSwiss-Klasse: lückenlos, ohne Überlappung, mit Löchern, Schnitt am Gitterrand."""
        import math

        def decode(r):
            pts, x, y = [], 0, 0
            for i in range(0, len(r), 2):
                x, y = x + r[i], y + r[i + 1]
                pts.append((x / 10, y / 10))
            return pts

        def cls_at(shapes, px, py):
            hits = [c[0] for c in shapes for p in c[1:]
                    if update._in_ring(px, py, decode(p[0])) and not any(update._in_ring(px, py, decode(h)) for h in p[1:])]
            self.assertLessEqual(len(hits), 1, (px, py, hits))
            return hits[0] if hits else 0

        w, h = 40, 30
        vals = [0.0] * (w * h)
        for y in range(h):
            for x in range(w):
                vals[y * w + x] = max(0.0, 91.3 - 6.17 * math.hypot(x - 15.2, y - 14.9))  # Kegel ~91 mm/h, aussen trocken
        for y in range(13, 18):
            for x in range(13, 18):
                vals[y * w + x] = 0.0  # trockenes Loch in der Mitte
        vals[3 * w + 37] = 5.0  # einzelner Pixel, Klasse 4 bis 6 mm/h
        vals[29 * w + 39] = 1.5  # Pixel in der Ecke des Gitters
        shapes = update.radar_shapes(vals, w, h)
        self.assertTrue(update.valid_shapes(shapes))
        self.assertEqual([c[0] for c in shapes], list(range(1, 10)))
        want = lambda v: sum(1 for t in update.RADAR_THRESH if v >= t)
        for y in range(h):
            for x in range(w):
                # Jeder Punkt liegt in höchstens einer Fläche (cls_at), und deren Klasse kommt in seiner 3x3-Umgebung
                # vor: Abweichungen gibt es nur direkt an einer Kontur (Rundung auf 0.1 km, Vereinfachung).
                near = [want(vals[yy * w + xx]) for yy in range(max(0, y - 1), min(h, y + 2)) for xx in range(max(0, x - 1), min(w, x + 2))]
                self.assertTrue(min(near) <= cls_at(shapes, x + .5, y + .5) <= max(near), (x, y))
        self.assertEqual(cls_at(shapes, 15.5, 15.5), 0)  # Loch bleibt trocken
        self.assertEqual(cls_at(shapes, 11.5, 15.5), 9)  # Ring über 60 mm/h um das Loch
        self.assertEqual(cls_at(shapes, 15.5, 6.5), 7)  # 20 bis 40 mm/h
        self.assertEqual(cls_at(shapes, 37.5, 3.5), 4)  # einzelner Pixel
        self.assertEqual(cls_at(shapes, 39.5, 29.5), 2)  # Pixel in der Gitterecke
        self.assertEqual(cls_at(shapes, 30.5, 25.5), 0)
        # Aussenringe positiv, Löcher negativ orientiert
        for c in shapes:
            for p in c[1:]:
                self.assertGreater(update._ring_area(decode(p[0])), 0)
                for hr in p[1:]:
                    self.assertLess(update._ring_area(decode(hr)), 0)
        # Kleine Spitzen knapp über einer Schwelle und Werte genau auf der Schwelle bleiben sichtbar
        def one(cells, n=20):
            g = [0.0] * (n * n)
            for (x, y), v in cells.items():
                g[y * n + x] = v
            return [c[0] for c in update.radar_shapes(g, n, n)]
        self.assertEqual(one({(10, 10): 61.0}), list(range(1, 10)))
        self.assertEqual(one({**{(x, y): 30.0 for x in range(8, 13) for y in range(8, 13)}, (10, 10): 60.5}), list(range(1, 10)))
        self.assertEqual(one({(5, 5): 0.2}), [1])
        self.assertEqual(one({(5, 5): 1.0}), [1, 2])
        # Rundungsrest knapp unter der Schwelle neben einem Wert darauf (Prognose: v * Gewicht): Ring bleibt geschlossen
        self.assertEqual(one({(5, 5): 0.2, (6, 5): 0.2 - 5e-7}), [1])
        self.assertEqual(one({(5, 5): 1.0, (6, 5): 1.0 - 5e-7, (5, 6): 0.2 - 5e-7}), [1, 2])
        self.assertTrue(update.valid_shapes(update.radar_shapes([0.0] * 6 + [60.01] + [0.0] * 18, 5, 5)))
        self.assertEqual(update.radar_shapes([0.0] * 6, 3, 2), [])
        self.assertEqual(update.radar_shapes([float("nan")] * 6, 3, 2), [])
        # -inf und nan gelten als trocken, der nasse Nachbar bleibt erhalten
        odd = [0.0] * 25
        odd[11], odd[12], odd[13] = float("-inf"), 5.0, float("nan")
        self.assertEqual([c[0] for c in update.radar_shapes(odd, 5, 5)], [1, 2, 3, 4])

    def test_radar_frame_budget(self):
        """Verrauschter, flächiger Niederschlag wird gröber vereinfacht, bis der Frame unter RADAR_MAX_BYTES liegt."""
        import json
        import math
        import random
        rnd = random.Random(3)
        w, h = 360, 230
        vals = []
        for y in range(h):
            for x in range(w):
                v = sum(a * math.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * s * s)) for cx, cy, s, a in ((100, 80, 60, 15), (250, 150, 50, 30)))
                vals.append(v * (1 + 0.3 * rnd.uniform(-1, 1)))
        fine = update.radar_shapes(vals, w, h)
        capped = update.radar_frame_shapes(vals, w, h)
        size = lambda v: len(json.dumps(v, separators=(",", ":")))
        self.assertGreater(size(fine), update.RADAR_MAX_BYTES)
        self.assertLessEqual(size(capped), update.RADAR_MAX_BYTES)
        self.assertTrue(update.valid_shapes(capped))
        self.assertEqual([c[0] for c in capped][:4], [1, 2, 3, 4])
        smooth = [max(0.0, 30.0 - math.hypot(x - 20, y - 15)) for y in range(30) for x in range(40)]
        self.assertEqual(update.radar_frame_shapes(smooth, 40, 30), update.radar_shapes(smooth, 40, 30))
        # Harte Grenze: reicht Vereinfachen nicht, wird auf gröberem Raster nachgezeichnet; starke Kerne bleiben dabei
        cells = [0.0] * (w * h)
        for cx, cy in ((40, 40), (200, 120), (330, 200)):
            for y in range(cy - 2, cy + 3):
                for x in range(cx - 2, cx + 3):
                    cells[y * w + x] = 75.0  # 5 x 5 km Gewitterkern über 60 mm/h
        noisy = [max(a, b) for a, b in zip(vals, cells)]
        with patch.object(update, "RADAR_MAX_BYTES", 2000):
            tight = update.radar_frame_shapes(noisy, w, h)
        self.assertLessEqual(size(tight), 2000)
        self.assertTrue(update.valid_shapes(tight))
        self.assertEqual(tight[-1][0], 9)  # Kerne über 60 mm/h sind noch da
        self.assertEqual(len(tight[-1]) - 1, 3)
        # Gröberes Raster: Maximum je Block, nan/inf trocken, angebrochene Randblöcke
        g, gw, gh = update._radar_coarse([1.0, 5.0, 3.0, 2.0, float("inf"), float("nan")], 3, 2, 2)
        self.assertEqual((g, gw, gh), ([5.0, 3.0], 2, 1))
        self.assertEqual(update._radar_crossings([0.0, 5.0, 0.0, 0.0], 2, 2), 4 + 4)

    def test_ms_rows_filters_point_type_id(self):
        rows = [
            "point_id;point_type_id;Date;jp2000d0",
            "1028;1;202612150000;5",
            "1028;3;202612150000;1",
        ]
        with patch.object(update.SESSION, "get", return_value=_FakeStream(rows)):
            got = update.ms_rows("jp2000d0", "202612151200", {1028}, "202612150000", "202612160000", targets={(3, 1028)})
        self.assertEqual(got, {(1028, "202612150000"): 1.0})

    def test_parse_seasons(self):
        jf_html = (
            '<div class="ski-report__resort"><h2>Grindelwald-Wengen</h2>'
            '<div class="ski-live-resort__season"><span>KS</span><strong>28.11.2026–25.04.2027</strong></div>'
            '<div class="ski-live-resort__season"><span>Männlichen</span><strong>12.12.2026–04.04.2027</strong></div></div>'
            '<div class="ski-report__resort"><h2>Grindelwald-First</h2>'
            '<div class="ski-live-resort__season"><span>First</span><strong>19.12.2026–29.03.2027</strong></div></div>'
            '<div class="ski-report__resort"><h2>Mürren-Schilthorn</h2>'
            '<div class="ski-live-resort__season"><span>Mürren</span><strong>21.11.2026–02.05.2027</strong></div></div>'
        )
        got = update.parse_jf_seasons(jf_html)
        self.assertEqual(got, {
            "gw": ["28.11.2026", "25.04.2027"],
            "fi": ["19.12.2026", "29.03.2027"],
            "mu": ["21.11.2026", "02.05.2027"],
        })
        with self.assertRaises(ValueError):
            update.parse_jf_seasons("<div>empty</div>")
        ad_blk = "05.12.2026 - 15.01.2027 16.01.2027 - 04.04.2027 12.06.2027 - 24.10.2027 30.10.2027 - 03.12.2027"
        self.assertEqual(update._extract_ad_season(ad_blk, dt.date(2026, 12, 15)), ["05.12.2026", "04.04.2027"])
        self.assertEqual(update._extract_ad_season(ad_blk, dt.date(2027, 2, 10)), ["05.12.2026", "04.04.2027"])

    def test_only_due_sources_are_fetched(self):
        def at(h, m=0, d=16):
            return dt.datetime(2026, 12, d, h, m, tzinfo=dt.timezone.utc)

        # Automatische Stationen: alle 30 min
        auto = {"snow": [{"code": "A", "time": "2026-12-16T09:00:00Z"}]}
        self.assertFalse(update.slf_auto_due(auto, at(9, 30)))
        self.assertTrue(update.slf_auto_due(auto, at(9, 36)))
        self.assertTrue(update.slf_auto_due({}, at(9)))
        # Messfelder: morgens, bis der heutige Wert da ist, längstens bis Mittag
        old, new = ({"manual": [{"code": "M", "time": f"2026-12-{d}T06:00:00Z"}]} for d in (15, 16))
        self.assertFalse(update.slf_manual_due(old, at(5, 30)))
        self.assertTrue(update.slf_manual_due(old, at(7)))
        self.assertFalse(update.slf_manual_due(new, at(7)))
        self.assertFalse(update.slf_manual_due(old, at(11, 30)))
        # Bulletin: ab angekündigter Zeit, sonst alle 2 h
        av = {"levels": {"gw": 2}, "ts": "2026-12-16T06:30:00+00:00", "next": "2026-12-16T07:00:00Z"}
        self.assertFalse(update.aval_due(av, at(6, 45)))
        self.assertTrue(update.aval_due(av, at(7, 1)))
        self.assertTrue(update.aval_due({**av, "next": None}, at(8, 31)))
        self.assertEqual(update.bulletin_next({"bulletins": [{"nextUpdate": "2026-12-17T07:00:00Z"}, {"nextUpdate": "2026-12-16T16:00:00Z"}, {}]}), "2026-12-16T16:00:00Z")

    def test_slf_reuses_and_keeps_failed_stations(self):
        now = dt.datetime(2026, 12, 16, 13, 0, tzinfo=dt.timezone.utc)
        prev = {
            "snow": [{"code": "A", "elev": 2000, "time": "2026-12-16T12:00:00Z"}, {"code": "B", "elev": 2300, "time": "2026-12-16T12:00:00Z"}],
            "wind": [], "manual": [{"code": "M", "elev": 1500, "time": "2026-12-16T06:00:00Z"}],
        }
        fresh_a = {"code": "A", "elev": 2000, "time": "2026-12-16T12:30:00Z"}
        with patch.object(update, "parse_slf_auto", return_value=([fresh_a], [])), patch.object(update, "parse_slf_manual") as man:
            got = update.parse_slf(prev, now)
        man.assert_not_called()
        self.assertEqual(got["snow"], [prev["snow"][1], fresh_a])
        self.assertEqual(got["manual"], prev["manual"])

    def test_slf_drops_stations_dead_for_days(self):
        now = dt.datetime(2026, 12, 16, 13, 0, tzinfo=dt.timezone.utc)
        dead, recent = ({"code": c, "elev": 1, "time": t} for c, t in (("X", "2026-12-12T12:00:00Z"), ("Y", "2026-12-15T12:00:00Z")))
        self.assertEqual(update._keep_missing([], [dead, recent], now), [recent])

    def test_incomplete_area_keeps_last_complete_state(self):
        now = dt.datetime(2026, 12, 16, 13, 0, tzinfo=dt.timezone.utc)

        def area(lifts, pistes):
            return {"groups": [{"g": "x", "items": [{"n": str(i)} for i in range(lifts)]}], "sections": {"Pisten": [{"n": str(i)} for i in range(pistes)]}}

        prev = {"ts": "2026-12-16T12:45:00+00:00", "areas": {"gw": area(20, 50), "fi": area(10, 30), "mu": area(17, 27)}}
        new = {"areas": {"gw": {"groups": [], "sections": {}}, "fi": area(9, 30)}}
        update.keep_complete(new, prev, ["gw", "fi", "mu"], now)
        self.assertEqual(new["areas"]["gw"], {**prev["areas"]["gw"], "chk": prev["ts"]})
        self.assertEqual(new["areas"]["mu"]["chk"], prev["ts"])
        self.assertEqual(new["areas"]["fi"], area(9, 30))
        # chk bleibt beim ersten vollständigen Stand; nach 24 h gilt der neue Feed
        again = {"areas": {"gw": area(0, 0)}}
        update.keep_complete(again, {"ts": "2026-12-17T11:00:00+00:00", "areas": new["areas"]}, ["gw"], now + dt.timedelta(hours=23))
        self.assertEqual(again["areas"]["gw"]["chk"], prev["ts"])
        late = {"areas": {"gw": area(0, 0)}}
        update.keep_complete(late, {"ts": "2026-12-17T13:00:00+00:00", "areas": new["areas"]}, ["gw"], now + dt.timedelta(hours=25))
        self.assertEqual(late["areas"]["gw"], area(0, 0))

    def test_failed_resort_fetch_does_not_bypass_guard(self):
        import json
        import os
        import tempfile
        full = {"groups": [{"g": "x", "items": [{"n": str(i), "s": "o"} for i in range(20)]}], "sections": {"Pisten": [{"n": str(i), "s": "o"} for i in range(60)]}}
        part = {"groups": [{"g": "x", "items": [{"n": str(i), "s": "o"} for i in range(16)]}], "sections": {}}
        ts = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with tempfile.TemporaryDirectory() as d:
            prev, out = os.path.join(d, "prev.json"), os.path.join(d, "out.json")
            with open(prev, "w", encoding="utf-8") as f:
                json.dump({"fetched": ts, "lifts": {"ts": ts, "ad_ts": ts, "areas": {"ad": full, "gw": full}}}, f)
            with patch.dict(os.environ), patch.object(update, "PREV", prev), patch.object(update, "OUT", out), patch.object(update, "parse_adelboden", return_value=part), \
                    patch.object(update, "parse_resort", side_effect=ValueError("leer")), patch.object(update, "get", return_value=Mock(text="", json=lambda: {})), \
                    patch.object(update, "parse_meteoswiss", side_effect=ValueError("test")), patch.object(update, "parse_radar", side_effect=ValueError("test")), \
                    patch.object(update, "transit_window", return_value=False):
                os.environ.pop("GITHUB_OUTPUT", None)
                update.main()
            with open(out, encoding="utf-8") as f:
                got = json.load(f)["lifts"]
        self.assertFalse(got["ok"])
        self.assertEqual(len(got["areas"]["ad"]["sections"]["Pisten"]), 60)
        self.assertEqual(got["areas"]["ad"]["chk"], ts)

    def test_radar_fallback_keeps_only_current_format_frames(self):
        ring = [10, 10, 5, 0, 0, 5]
        old = {"t": 1, "fc": False, "img": "data:image/png;base64,AAAA", "at": {}}
        new = {"t": 2, "fc": False, "v": [[1, [ring]]], "at": {}}
        got = update.radar_fallback({"src": "MeteoSwiss", "fc_run": "x", "frames": [old, new, "x", {"v": []}]})
        self.assertEqual(got, {"src": "MeteoSwiss", "fc_run": "x", "frames": [new], "ok": False})
        self.assertIsNone(update.radar_fallback({"src": "MeteoSwiss", "frames": [old]}))
        self.assertIsNone(update.radar_fallback({}))

    def test_parse_smn_temp_takes_last_valid_value(self):
        text = (
            "station_abbr;reference_timestamp;tre200s0;ure200s0\n"
            "ABO;18.12.2026 17:10;3.1;66\n"
            "ABO;18.12.2026 17:20;3.2;67\n"
            "ABO;18.12.2026 17:30;;67\n"
            "ABO;18.12.2026 17:40;nan;67\n"
        )
        self.assertEqual(update.parse_smn_temp(text), ("2026-12-18T17:20:00Z", 3.2))
        for bad in ("", "station_abbr;reference_timestamp\nABO;18.12.2026 17:10\n", "station_abbr;reference_timestamp;tre200s0\nABO;18.12.2026 17:10;\n"):
            with self.assertRaises(ValueError):
                update.parse_smn_temp(bad)

    def test_build_wx_obs_adjusts_height_and_drops_bad_values(self):
        now = dt.datetime(2026, 12, 18, 17, 40, tzinfo=dt.timezone.utc)
        slf = {
            "wind": [
                {"code": "SCH1", "name": "Schilthorn", "elev": 2996, "time": "2026-12-18T17:00:00Z", "ta": -6.707},
                {"code": "FAE1", "name": "Albristhorn", "elev": 2761, "time": "2026-12-18T13:00:00Z", "ta": -5.0},  # > 3 h alt
                {"code": "MAN1", "name": "Männlichen", "elev": 2341, "time": "2026-12-18T17:00:00Z", "ta": None},
            ],
            "snow": [
                {"code": "LHO2", "name": "Russisprung", "elev": 2150, "time": "2026-12-18T18:30:00Z", "ta": 0.2},  # Zukunft
                {"code": "FIR2", "name": "Schmidigen", "elev": 2111, "time": "2026-12-18T17:00:00Z", "ta": 99.0},  # unplausibel
            ],
        }
        got = update.build_wx_obs(slf, {"ABO": ("2026-12-18T17:20:00Z", 3.2)}, now)
        self.assertEqual(set(got), {"schilthorn", "adelboden"})
        # 27 m höher als der Prognosepunkt (2969 m) -> etwas wärmer
        self.assertEqual(got["schilthorn"], {"t": -6.5, "ts": "2026-12-18T17:00:00Z", "n": "Schilthorn", "e": 2996})
        self.assertEqual(got["adelboden"]["t"], 3.2)
        self.assertEqual(update.build_wx_obs({}, {}, now), {})
        self.assertEqual(update.build_wx_obs({"snow": {"kaputt": 1}, "wind": None}, {}, now), {})
        # Abruf gescheitert: letzter Wert gilt bis 3 h weiter, älterer oder kaputter nicht
        prev = {
            "adelboden": {"t": 2.5, "ts": "2026-12-18T15:00:00Z", "n": "Adelboden", "e": 1324},
            "schilthorn": {"t": -6.0, "ts": "2026-12-18T14:30:00Z", "n": "Schilthorn", "e": 2996},
            "albristhorn": {"t": "x", "ts": "2026-12-18T17:00:00Z", "n": "Albristhorn", "e": 2761},
            "lenk": {"t": 5.0, "ts": "2026-12-18T17:00:00Z", "n": "Lenk", "e": 1075},
        }
        got = update.build_wx_obs({}, {}, now, prev)
        self.assertEqual(got, {"adelboden": prev["adelboden"]})
        self.assertEqual(update.build_wx_obs({}, {}, now, "kaputt"), {})
        # SLF-Station, die plötzlich > 200 m neben der Punkthöhe liegt, wird nicht umgerechnet
        far = {"wind": [{"code": "SCH1", "name": "Schilthorn", "elev": 2600, "time": "2026-12-18T17:00:00Z", "ta": -4.0}]}
        self.assertEqual(update.build_wx_obs(far, {}, now), {})
        # Nur Stationen nah am Punkt und weniger als 200 m höher/tiefer
        for pt, src in update.WX_OBS.items():
            if src[0] == "smn":
                self.assertLess(abs(src[3] - update.MS_POINTS[pt][3]), 200)

    def test_lift_gusts_takes_max_during_lift_hours(self):
        t0 = dt.datetime(2026, 12, 18, 0, tzinfo=dt.timezone.utc)  # Zürich-Mitternacht + 1 h: vals[i] = Stunde i Uhr
        vals = [10] * 48
        vals[7], vals[10], vals[17] = 90, 70, 99  # 07 und 17 Uhr liegen ausserhalb der Liftzeit
        for i in range(24, 48):
            vals[i] = None
        vals[33] = vals[34] = vals[35] = vals[36] = 40  # morgen nur 4 von 9 Stunden
        self.assertEqual(update.lift_gusts(vals, t0, ["2026-12-18", "2026-12-19", "2026-12-20"]), [70, None, None])
        # Werte mit Nachkommastellen werden gerundet
        self.assertEqual(update.lift_gusts([55.6] * 24, t0, ["2026-12-18"]), [56])
        # 08 und 16 Uhr gehören dazu, 5 von 9 Stunden reichen
        edge = [10] * 24
        edge[8], edge[16] = 80, 85
        self.assertEqual(update.lift_gusts(edge, t0, ["2026-12-18"]), [85])
        five = [None] * 24
        for i in (8, 9, 10, 11, 12):
            five[i] = 30
        self.assertEqual(update.lift_gusts(five, t0, ["2026-12-18"]), [30])
        # Zeitumstellung (28.03.2027): jeder Tag bekommt trotzdem genau 08–17 Uhr
        t_dst = dt.datetime(2027, 3, 27, 0, tzinfo=dt.timezone.utc)  # 27.03. Mitternacht MEZ + 1 h
        hrs = [((t_dst + dt.timedelta(hours=i - 1)).astimezone(update.ZURICH).hour) for i in range(72)]
        got = update.lift_gusts(hrs, t_dst, ["2027-03-27", "2027-03-28", "2027-03-29"])
        self.assertEqual(got, [16, 16, 16])

    def test_app_weather_points_exist(self):
        html = (pathlib.Path(__file__).resolve().parent.parent / "index.html").read_text(encoding="utf-8")
        wxa = re.search(r"const WXA=\{(.*?)\};", html).group(1)
        ids = re.findall(r'"([a-z]+)"', wxa)
        self.assertIn("schwarzhoren", ids)
        self.assertEqual(sorted(set(ids)), sorted(update.MS_POINTS))
        # Je Gebiet zuerst der höchste Punkt: er bestimmt die Windwarnung exponierter Bahnen
        for area in re.findall(r"\w+:\[(.*?)\]", wxa):
            el = [update.MS_POINTS[k][3] for k in re.findall(r'"([a-z]+)"', area)]
            self.assertEqual(el, sorted(el, reverse=True))

    def test_bulletin_end_uses_our_regions(self):
        b = [{"regions": [{"regionID": "CH-1242"}], "validTime": {"endTime": "2026-12-17T16:00:00Z"}},
             {"regions": [{"regionID": "CH-9999"}], "validTime": {"endTime": "2026-12-20T16:00:00Z"}}, {}]
        self.assertEqual(update.bulletin_end({"bulletins": b}), "2026-12-17T16:00:00Z")
        self.assertIsNone(update.bulletin_end({"bulletins": []}))

    def test_get_does_not_retry_404(self):
        resp = Mock(status_code=404)
        resp.raise_for_status.side_effect = requests.HTTPError("404", response=resp)
        with patch.object(update.SESSION, "get", return_value=resp) as g, patch.object(update.time, "sleep") as sl:
            with self.assertRaises(requests.HTTPError):
                update.get("https://example.test")
        self.assertEqual(g.call_count, 1)
        sl.assert_not_called()

    def test_payload_ignores_fetch_times(self):
        a = {"fetched": "1", "lifts": {"ts": "1", "ad_ts": "1", "areas": {"gw": 1}}, "transit": {"ts": "1", "active": True}, "warnings": {"ts": "1", "areas": {}}}
        b = {"fetched": "2", "lifts": {"ts": "2", "ad_ts": "2", "areas": {"gw": 1}}, "transit": {"ts": "2", "active": True}, "warnings": {"ts": "2", "areas": {}}}
        self.assertEqual(update._payload(a), update._payload(b))

    def test_adelboden_bbox_and_hn3_merge(self):
        # Trubelboden (TRU2) & Trüttlisbergpass (LAU2) liegen in der erweiterten Adelboden-Lenk-BBox; TRU1 wird übersprungen
        self.assertTrue(update.in_bboxes(7.586, 46.371))
        self.assertEqual(update.nearest_area(7.586, 46.371), "ad")
        self.assertTrue(update.in_bboxes(7.380, 46.426))
        self.assertEqual(update.nearest_area(7.380, 46.426), "ad")
        self.assertIn("TRU1", update.SLF_SKIP)
        self.assertNotIn("TRU2", update.SLF_SKIP)
        now = dt.datetime(2026, 12, 17, 10, 0, tzinfo=dt.timezone.utc)
        old = [{"code": "ADE2", "hn_d": {"2026-12-14": 20.0, "2026-12-15": 10.0}}]
        new = [{"code": "ADE2", "hn_d": {"2026-12-16": 5.0, "2026-12-17": 3.4}}]
        update._merge_hn3(new, old, now)
        # 2026-12-14 fällt raus (nur die 3 neuesten Tage), 15+16+17 = 18.4 -> 18 cm
        self.assertEqual(new[0]["hn_d"], {"2026-12-15": 10.0, "2026-12-16": 5.0, "2026-12-17": 3.4})
        self.assertEqual(new[0]["hn3"], 18)
        # Nach Mitternacht vor der heutigen Morgenmessung bleiben die letzten 3 Tage (14+15+16) erhalten
        night_now = dt.datetime(2026, 12, 17, 1, 0, tzinfo=dt.timezone.utc)
        night_new = [{"code": "ADE2", "hn_d": {"2026-12-16": 5.0}}]
        update._merge_hn3(night_new, old, night_now)
        self.assertEqual(night_new[0]["hn_d"], {"2026-12-14": 20.0, "2026-12-15": 10.0, "2026-12-16": 5.0})
        self.assertEqual(night_new[0]["hn3"], 35)

    def test_transit_window_and_route_parsing(self):
        U = dt.timezone.utc
        # Morgens Hinfahrt 05:45–10:35, abends Rückfahrt 14:45–19:05 (CET = UTC+1)
        self.assertEqual(update.transit_window(dt.datetime(2026, 12, 17, 5, 0, tzinfo=U)), "hin")
        self.assertEqual(update.transit_window(dt.datetime(2026, 12, 17, 9, 30, tzinfo=U)), "hin")
        self.assertIsNone(update.transit_window(dt.datetime(2026, 12, 17, 10, 0, tzinfo=U)))
        self.assertIsNone(update.transit_window(dt.datetime(2026, 12, 17, 4, 0, tzinfo=U)))
        self.assertEqual(update.transit_window(dt.datetime(2026, 12, 17, 14, 0, tzinfo=U)), "rueck")
        self.assertEqual(update.transit_window(dt.datetime(2026, 12, 17, 18, 0, tzinfo=U)), "rueck")
        self.assertIsNone(update.transit_window(dt.datetime(2026, 12, 17, 18, 10, tzinfo=U)))
        self.assertIsNone(update.transit_window(dt.datetime(2026, 12, 17, 13, 40, tzinfo=U)))

        now = dt.datetime(2026, 12, 17, 6, 0, tzinfo=U)  # 07:00 CET

        def stop(sid, name, t, delay=None, prog=None, kind="departure"):
            return {"station": {"id": sid, "name": name}, kind: t, "delay": delay, "prognosis": {kind: prog}}

        def leg(cat, num, a, b, ta, tb, dly=None, prog=None):
            return {"journey": {"category": cat, "number": num, "to": b[1]},
                    "departure": stop(a[0], a[1], ta, dly, prog), "arrival": stop(b[0], b[1], tb, kind="arrival")}

        MU, TH, IO, GT = ("8507006", "Münsingen"), ("8507100", "Thun"), ("8507492", "Interlaken Ost"), ("8505226", "Grindelwald Terminal")
        conn = lambda t0, ic_dep, ic_dly=None, ic_prog=None: {"sections": [
            leg("S", "1", MU, TH, f"2026-12-17T{t0}:00+0100", "2026-12-17T07:17:00+0100"),
            {"walk": {"duration": 120}, "journey": None, "departure": stop(TH[0], TH[1], None), "arrival": stop(TH[0], TH[1], None, kind="arrival")},
            leg("IC", "61", TH, IO, f"2026-12-17T{ic_dep}:00+0100", "2026-12-17T07:58:00+0100", ic_dly, ic_prog),
            leg("R", "61", IO, GT, "2026-12-17T08:05:00+0100", "2026-12-17T08:28:00+0100"),
        ]}
        data = {"connections": [
            conn("06:30", "06:52"),  # schon abgefahren -> ignoriert, auch wenn verspätet
            conn("07:04", "07:22", 12, "2026-12-17T07:34:00+0100"),
            conn("09:04", "09:22", 30),  # ausserhalb von 90 min -> ignoriert
        ]}
        data["connections"][0]["sections"][2]["departure"]["delay"] = 40
        # Verspätung 12 min auf IC 61 Thun–Interlaken Ost
        self.assertEqual(update.parse_transit_route(data, now, {}),
                         {"st": "delay", "delay": 12, "line": "IC 61", "seg": "Thun–Interlaken Ost", "dep": "07:22"})

        # Ausgefallene BOB ab Interlaken Ost Richtung Grindelwald (fehlt in /connections, steht im stationboard)
        canc = {"category": "R", "number": "61", "cancelled": True,
                "stop": {"departure": "2026-12-17T07:35:00+0100"},
                "passList": [{"station": {"id": IO[0]}}, {"station": {"id": GT[0]}}]}
        other_dir = {**canc, "passList": [{"station": {"id": IO[0]}}, {"station": {"id": "8507384"}}]}
        too_late = {**canc, "stop": {"departure": "2026-12-17T08:30:00+0100"}}
        boards = {IO[0]: [other_dir, too_late, {**canc, "cancelled": False}]}
        self.assertEqual(update.parse_transit_route(data, now, boards)["st"], "delay")
        boards[IO[0]].append(canc)
        self.assertEqual(update.parse_transit_route(data, now, boards),
                         {"st": "cancel", "line": "R 61", "seg": "Interlaken Ost–Grindelwald Terminal", "dep": "07:35", "n": 1})

        # Andere Linie Richtung Grindelwald Terminal ausgefallen (z.B. Bahnersatz, fehlt in /connections) -> zählt
        repl = {**canc, "category": "R", "number": "99"}
        self.assertEqual(update.parse_transit_route(data, now, {IO[0]: [repl]})["line"], "R 99")
        # Andere Linie ohne unseren Halt in der passList -> zählt nicht
        self.assertEqual(update.parse_transit_route(data, now, {IO[0]: [{**repl, "passList": [{"station": {"id": IO[0]}}]}]})["st"], "delay")
        # Fernzug mit gekürzter passList (nur Hauptorte): gleiche Linie mit gleichem Endziel zählt trotzdem
        ic = {"category": "IC", "number": "61", "to": "Interlaken Ost", "cancelled": True, "stop": {"departure": "2026-12-17T07:22:00+0100"},
              "passList": [{"station": {"id": TH[0]}}, {"station": {"id": "8507000"}}]}
        self.assertEqual(update.parse_transit_route(data, now, {TH[0]: [ic]})["line"], "IC 61")
        # ... aber nicht mit anderem Endziel (Gegenrichtung)
        far = {**ic, "to": "Basel SBB"}
        self.assertEqual(update.parse_transit_route(data, now, {TH[0]: [far]})["st"], "delay")

        # Ungepaarte prognosis.arrival ohne arrival darf keine falsche Verspätung erzeugen
        ok = {"connections": [conn("07:04", "07:22")]}
        ok["connections"][0]["sections"][0]["departure"]["prognosis"]["arrival"] = "2026-12-17T08:20:00+0100"
        self.assertEqual(update.parse_transit_route(ok, now, {}), {"st": "ok"})

        with self.assertRaises(ValueError):
            update.parse_transit_route({}, now, {})

    def test_parse_transit_partial_failure_and_direction(self):
        now = dt.datetime(2026, 12, 17, 16, 0, tzinfo=dt.timezone.utc)  # 17:00 CET -> Rückfahrt
        calls = []

        class R:
            def __init__(self, d): self.d = d
            def json(self): return self.d

        def fake_get(url, params=None, **kw):
            calls.append((url, dict(params or {})))
            if url == update.TRANSIT_CONN_URL and params["from"] == update.TRANSIT_ROUTES["ad"]:
                raise RuntimeError("down")
            if url == update.TRANSIT_CONN_URL:
                return R({"connections": [{"sections": [{"journey": {"category": "R", "number": "61"},
                    "departure": {"station": {"id": params["from"], "name": "A"}, "departure": "2026-12-17T17:17:00+0100"},
                    "arrival": {"station": {"id": "8507492", "name": "B"}, "arrival": "2026-12-17T17:54:00+0100"}}]}]})
            return R({"stationboard": []})

        prev = {"dir": "rueck", "ts": "2026-12-17T15:40:00+00:00", "routes": {"ad": {"st": "delay", "delay": 15}, "gt": {"st": "cancel"}}}
        with patch.object(update, "get", side_effect=fake_get):
            r = update.parse_transit(now, prev)
        self.assertEqual(r["dir"], "rueck")
        self.assertFalse(r["ok"])
        # ad fällt aus -> letzter Stand bleibt; gt kommt frisch und überschreibt den Altstand
        self.assertEqual(r["routes"]["ad"], {"st": "delay", "delay": 15})
        self.assertEqual(r["routes"]["gt"], {"st": "ok"})
        # Altstand aus der anderen Richtung oder zu alt wird nicht übernommen
        with patch.object(update, "get", side_effect=fake_get):
            self.assertNotIn("ad", update.parse_transit(now, {**prev, "dir": "hin"})["routes"])
            self.assertNotIn("ad", update.parse_transit(now, {**prev, "ts": "2026-12-17T14:50:00+00:00"})["routes"])
        # abends ab dem Skigebiet nach Münsingen
        self.assertTrue(all(p["to"] == update.TRANSIT_HOME for u, p in calls if u == update.TRANSIT_CONN_URL))

        with patch.object(update, "get", side_effect=RuntimeError("down")):
            with self.assertRaises(ValueError):
                update.parse_transit(now)
        # Leere Verbindungsliste (z.B. Totalsperre) ist ein Fehler, kein "ok"
        with patch.object(update, "get", side_effect=lambda u, params=None, **k: R({"connections": []} if u == update.TRANSIT_CONN_URL else {"stationboard": []})):
            with self.assertRaises(ValueError):
                update.parse_transit(now)

    def test_parse_warnings_point_in_poly_and_filters(self):
        now = dt.datetime(2026, 12, 17, 8, 0, tzinfo=dt.timezone.utc)
        # Rechteck rund um Jungfrau (lon 7.80..8.15, lat 46.50..46.72) im CAP-Format "lat,lon"
        poly_jf = "46.50,7.80 46.50,8.15 46.72,8.15 46.72,7.80 46.50,7.80"
        feed = {"warnings": [
            {"alert": {"status": "Actual", "msgType": "Alert", "info": [
                {"language": "en", "headline": "Wind warning", "onset": "2026-12-17T06:00:00Z", "expires": "2026-12-17T18:00:00Z",
                 "parameter": [{"valueName": "awareness_level", "value": "3; orange; Severe"}, {"valueName": "awareness_type", "value": "1; Wind"}],
                 "area": [{"polygon": [poly_jf]}]},
                {"language": "de", "headline": "Sturmwarnung", "onset": "2026-12-17T06:00:00Z", "expires": "2026-12-17T18:00:00Z",
                 "parameter": [{"valueName": "awareness_level", "value": "3; orange; Severe"}, {"valueName": "awareness_type", "value": "1; Wind"}],
                 "area": [{"polygon": [poly_jf]}]},
            ]}},
            # Tieflagen-Warnung mit String-Ceiling (< 950 m) wird ebenfalls ausgefiltert
            {"alert": {"status": "Actual", "msgType": "Alert", "info": [
                {"language": "de", "headline": "Strassenglätte", "onset": "2026-12-17T06:00:00Z", "expires": "2026-12-17T18:00:00Z",
                 "parameter": [{"valueName": "awareness_level", "value": "2; yellow"}, {"valueName": "awareness_type", "value": "2; snow-ice"}],
                 "area": [{"altitude": "0.0", "ceiling": "800.0", "polygon": poly_jf}]},
            ]}},
            # Zweite Meldung mit gleicher Signatur, aber längerem Endzeitpunkt (wird zusammengeführt)
            {"alert": {"status": "Actual", "msgType": "Alert", "info": [
                {"language": "de", "headline": "Sturmwarnung", "onset": "2026-12-17T06:00:00Z", "expires": "2026-12-17T22:00:00Z",
                 "parameter": [{"valueName": "awareness_level", "value": "3; orange; Severe"}, {"valueName": "awareness_type", "value": "1; Wind"}],
                 "area": [{"polygon": poly_jf}]},
            ]}},
            # Lawinen (Typ 9) und abgelaufene Warnungen werden ausgefiltert
            {"alert": {"status": "Actual", "msgType": "Alert", "info": [
                {"language": "de", "headline": "Lawinen", "onset": "2026-12-17T06:00:00Z", "expires": "2026-12-17T18:00:00Z",
                 "parameter": [{"valueName": "awareness_level", "value": "3; orange"}, {"valueName": "awareness_type", "value": "9; Avalanches"}],
                 "area": [{"polygon": [poly_jf]}]},
            ]}},
            {"alert": {"status": "Actual", "msgType": "Alert", "info": [
                {"language": "de", "headline": "Alt", "onset": "2026-12-15T06:00:00Z", "expires": "2026-12-16T18:00:00Z",
                 "parameter": [{"valueName": "awareness_level", "value": "3; orange"}, {"valueName": "awareness_type", "value": "1; Wind"}],
                 "area": [{"polygon": [poly_jf]}]},
            ]}},
        ]}
        res = update.parse_warnings(feed, now)
        self.assertEqual(set(res["areas"].keys()), {"gw", "fi", "mu"})
        self.assertEqual(len(res["areas"]["gw"]), 1)
        self.assertEqual(res["areas"]["gw"][0]["h"], "Sturmwarnung")
        self.assertEqual(res["areas"]["gw"][0]["lvl"], 3)
        self.assertEqual(res["areas"]["gw"][0]["t"], "wind")
        self.assertEqual(res["areas"]["gw"][0]["to"], "2026-12-17T22:00:00+00:00")
        self.assertNotIn("ad", res["areas"])
        with self.assertRaises(ValueError):
            update.parse_warnings({}, now)

    def test_security_and_radar_hardening(self):
        import base64
        import os
        import struct
        import tempfile
        import zlib
        # 1. Begrenzte HDF5-Dekomprimierung: überlanger Zlib-Stream wird abgelehnt
        bomb = b"\x89HDF\r\n\x1a\n" + zlib.compress(b"\x00" * (710 * 640 * 8 + 4096))
        with self.assertRaises(ValueError):
            update._extract_rzc_grid(bomb)
        # 2. STAC-href Validierung: nur https://*.geo.admin.ch ohne Zugangsdaten
        self.assertTrue(update._valid_geo_href("https://data.geo.admin.ch/ch.meteoschweiz.ogd-radar-precip/x.h5"))
        self.assertFalse(update._valid_geo_href("http://data.geo.admin.ch/x.h5"))
        self.assertFalse(update._valid_geo_href("https://evil.example/x.h5"))
        self.assertFalse(update._valid_geo_href("https://geo.admin.ch.evil.example/x.h5"))
        self.assertFalse(update._valid_geo_href("https://user:pass@data.geo.admin.ch/x.h5"))
        # 3. Flächenformat: nur Klassen 1-9 und Ringe aus ganzen Zahlen werden akzeptiert
        ring = [10, 10, 5, 0, 0, 5]
        self.assertTrue(update.valid_shapes([[1, [ring]], [9, [ring, ring]]]))
        for bad in ([[0, [ring]]], [[10, [ring]]], [[1, [[10, 10, 5]]]], [[1, [[10, 10, 5, 0, 0, "<b>"]]]], [[1, []]], [[True, [ring]]], "x", [[1.0, [ring]]]):
            self.assertFalse(update.valid_shapes(bad), bad)
        # 4. parse_radar lehnt ungültige STAC-hrefs ab und verwirft manipulierte prev_frames
        now = dt.datetime(2026, 12, 15, 13, 50, tzinfo=dt.timezone.utc)
        bad_stac = {"assets": {"rzc263491340vl.001.h5": {"href": "https://evil.example/x.h5"}}}
        with patch.object(update, "get", return_value=Mock(json=lambda: bad_stac)):
            with self.assertRaises(ValueError):
                update.parse_radar(now)
        good_h5 = b"\x89HDF\r\n\x1a\n" + zlib.compress(struct.pack(f">{710 * 640}d", *([0.0] * (710 * 640))))
        good_stac = {"assets": {"rzc263491340vl.001.h5": {"href": "https://data.geo.admin.ch/x.h5"}}}
        ts = update._rzc_ts("rzc263491340vl.001.h5")
        bad_prev = [{"t": ts, "fc": False, "v": [[1, [["<script>", 0, 1, 0, 0, 1]]]], "at": {}}]
        with patch.object(update, "get", side_effect=lambda u, **kw: Mock(json=lambda: good_stac, content=good_h5)):
            got = update.parse_radar(now, prev_frames=bad_prev)
        self.assertEqual(got["frames"][0]["v"], [])  # manipulierter Frame nicht übernommen
        # 6. get() lehnt http://, HTTPS->HTTP-Redirects und zu grosse Antworten ab
        with self.assertRaises(ValueError):
            update.get("http://example.test/x")
        bad_redir = Mock(url="http://downgraded.test/x", raise_for_status=Mock(), close=Mock())
        with patch.object(update.SESSION, "get", return_value=bad_redir):
            with self.assertRaises(ValueError):
                update.get("https://example.test/x")
        huge = Mock(url="https://example.test/x", raise_for_status=Mock(), close=Mock(), iter_content=lambda chunk_size=65536: [b"x" * 2048])
        with patch.object(update.SESSION, "get", return_value=huge):
            with self.assertRaises(ValueError):
                update.get("https://example.test/x", max_bytes=1024)
        # 5. Initialer Lauf ohne Anlagedaten & ohne gültiges prev.json bricht ab ohne OUT zu schreiben
        with tempfile.TemporaryDirectory() as d:
            prev, out = os.path.join(d, "prev.json"), os.path.join(d, "out.json")
            with open(prev, "w", encoding="utf-8") as f:
                f.write("[]")  # ungültiges Nicht-Dict prev.json
            with patch.dict(os.environ), patch.object(update, "PREV", prev), patch.object(update, "OUT", out), \
                    patch.object(update, "get", side_effect=RuntimeError("down")), \
                    patch.object(update, "parse_meteoswiss", side_effect=RuntimeError("down")), \
                    patch.object(update, "parse_radar", side_effect=RuntimeError("down")), \
                    patch.object(update, "transit_window", return_value=False):
                os.environ.pop("GITHUB_OUTPUT", None)
                with self.assertRaises(RuntimeError):
                    update.main()
            self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
