import datetime as dt
import pathlib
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
                    {"name": "Grindel", "liftType": "CHAIR_LIFT_4_SEATS", "status": "OPEN", "showInReport": True, "orderInReport": 2},
                    {"name": "Oberjoch", "liftType": "CHAIR_LIFT_4_SEATS", "status": "IN_PREPARATION", "showInReport": True, "orderInReport": 1},
                    {"name": "Oberjoch", "liftType": "CHAIR_LIFT_4_SEATS", "status": "CLOSED", "showInReport": True, "orderInReport": 3},
                    {"name": "Hidden", "liftType": "SKI_LIFT", "status": "OPEN", "showInReport": False, "orderInReport": 4},
                    {"name": "Lawine", "liftType": "AVALANCHE_INFO", "status": "OPEN", "showInReport": True, "orderInReport": 5},
                ],
                "tracks": [
                    {"name": "10 Oberjoch", "trackType": "PISTE_MEDIUM", "status": "OPEN", "showInReport": True, "orderInReport": 1},
                    {"name": "Sommerweg", "trackType": "REPLACEMENT", "status": "OPEN", "showInReport": True, "orderInReport": 2},
                ],
            }],
        }
        got = update.parse_resort(sample)
        self.assertEqual(got["stamp"], "12.12.2026 18:55")
        fi = got["areas"]["fi"]
        self.assertEqual(fi["km"], [5, 58])
        self.assertEqual(fi["lifts"], [2, 7])
        self.assertEqual(fi["quality"], "Pulver")
        self.assertEqual(fi["info"], "Wochenendbetrieb")
        items = fi["groups"][0]["items"]
        self.assertEqual(items, [
            {"n": "Oberjoch", "s": "p", "k": "chair"},
            {"n": "Grindel", "s": "o", "k": "chair"},
        ])
        self.assertEqual(fi["sections"], {"Pisten": [{"n": "10 Oberjoch", "s": "o"}]})

    def test_parse_resort_empty_raises(self):
        with self.assertRaises(ValueError):
            update.parse_resort({"lastUpdated": "2026-12-12T17:55:03Z", "resorts": []})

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
        with patch.object(update.requests, "get", return_value=_FakeStream(time_sorted)):
            got = update.ms_rows("tre200h0", "202601010000", {1028, 4824}, "202601010100", "202601010200")
        self.assertEqual(got, {(1028, "202601010100"): -5.2, (4824, "202601010100"): -2.1, (1028, "202601010200"): -4.8})

        with patch.object(update.requests, "get", return_value=_FakeStream(point_sorted)):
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
        with patch.object(update.requests, "head", side_effect=fake_head), patch.object(update.time, "sleep"):
            run = update.ms_latest_run(now)
        self.assertEqual(run, "202601151000")
        self.assertEqual(calls["n"], len(update.MS_HOURLY) + 1)

    def test_parse_slf_all_stations_fail_raises(self):
        stations = [{"code": "SCH2", "label": "Schilthorn", "elevation": 2360, "lon": 7.87, "lat": 46.56, "type": "SNOW"}]

        def fake_get(url, **kw):
            if url.endswith("/imis/stations"):
                return Mock(json=lambda: stations)
            if url.endswith("/imis/daily-snow") or url.endswith("/study-plot/stations"):
                return Mock(json=lambda: [])
            raise RuntimeError("station timeout")

        with patch.object(update, "get", side_effect=fake_get):
            with self.assertRaises(ValueError):
                update.parse_slf()


if __name__ == "__main__":
    unittest.main()
