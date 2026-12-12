import datetime as dt
import pathlib
import sys
import unittest
from unittest.mock import Mock, patch

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import update  # noqa: E402


def _empty_pdf():
    objs = [
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n",
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n",
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for o in objs:
        offs.append(len(out))
        out += o
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offs:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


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
    def test_to_rgb_and_status_of(self):
        self.assertIsNone(update.to_rgb(None))
        self.assertEqual(update.to_rgb(0.5), (0.5, 0.5, 0.5))
        self.assertEqual(update.status_of(update.to_rgb((0.1, 0.7, 0.2))), "o")
        self.assertEqual(update.status_of(update.to_rgb((0.85, 0.1, 0.1))), "c")
        self.assertEqual(update.status_of(update.to_rgb((0.95, 0.75, 0.1))), "p")
        self.assertIsNone(update.status_of(update.to_rgb((0.5, 0.5, 0.5))))
        # CMYK: pure green (C=1, M=0, Y=1, K=0) -> RGB (0, 1, 0)
        self.assertEqual(update.status_of(update.to_rgb((1, 0, 1, 0))), "o")
        # CMYK: red (C=0, M=0.9, Y=0.9, K=0) -> RGB (1, 0.1, 0.1)
        self.assertEqual(update.status_of(update.to_rgb((0, 0.9, 0.9, 0))), "c")
        # CMYK: yellow (C=0, M=0.2, Y=0.9, K=0) -> RGB (1, 0.8, 0.1)
        self.assertEqual(update.status_of(update.to_rgb((0, 0.2, 0.9, 0))), "p")

    def test_ms_rows_time_and_point_sorted(self):
        time_sorted = [
            "point_id;Date;tre200h0",
            "1028;202601010100;-5.2",
            "4824;202601010100;-2.1",
            "1028;202601010200;-4.8",
            "1028;202601010300;-4.0",  # > hi: triggers early stop
            "4824;202601010200;-1.9",  # after early stop
        ]
        point_sorted = [
            "point_id;Date;tre200h0",
            "1028;202601010100;-5.2",
            "1028;202601010300;-4.0",  # > hi, must NOT stop because point-sorted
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

    def test_parse_pdf_empty_raises(self):
        with self.assertRaises(ValueError):
            update.parse_pdf(_empty_pdf())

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
