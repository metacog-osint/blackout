"""Noisefloor's GPS interference readings beside Starlink's countries: real files, cut to a few countries
(tests/fixtures/noisefloor/MANIFEST.json), and the rule that none of it reaches the feed."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import feed, noisefloor_context as nf  # noqa: E402

_spec = importlib.util.spec_from_file_location("blackout_cli_nf", ROOT / "tools" / "blackout.py")
blackout_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(blackout_cli)

FIX = Path(__file__).parent / "fixtures" / "noisefloor"
MANIFEST = json.loads((FIX / "MANIFEST.json").read_text(encoding="utf-8"))
BY_URL = {v["url"]: name for name, v in MANIFEST["files"].items()}
NOW = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)
CELLS = json.loads((FIX / "cell_countries.json").read_text(encoding="utf-8"))["cells"]


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def replay(url, timeout=30):
    return load(BY_URL[url])


def traffic(**since):
    """A Satellite-tab reading with Starlink measured in the recorded countries; since: {cc: drop start}."""
    rows = {cc: {"pct": 60.0 if cc in since else 100.0,
                 "weekday": {"state": "fired", "since": since[cc]} if cc in since else {"state": "ok"}}
            for cc in MANIFEST["countries"]}
    return {"networks": [{"asn": 800, "radar": {"countries": {"US": {}}}},
                         {"asn": nf.ASN, "radar": {"countries": rows}}]}


def reading(cc, day):
    return nf.day_reading(cc, load(f"{day}.events.json"), load(f"{day}.coverage.json"), CELLS)


class Reading(unittest.TestCase):
    def test_no_coverage_is_never_called_quiet(self):
        for day in ("2026-02-04", "2026-12-12", "2026-12-13"):
            r = reading("NG", day)
            self.assertEqual((r["state"], r["covered_pct"], r["events"]), ("no_reading", 0.0, 0))

    def test_covered_and_no_event(self):
        r = reading("NZ", "2026-12-13")
        self.assertEqual(r["state"], "nothing")
        self.assertGreaterEqual(r["covered_pct"], nf.ADEQUATE_PCT)

    def test_ukraine_february_2026_is_border_areas_with_little_coverage(self):
        r = reading("UA", "2026-02-04")
        self.assertEqual(r["state"], "measured")
        self.assertTrue(r["border_only"])
        self.assertLess(r["covered_pct"], nf.ADEQUATE_PCT)

    def test_event_mostly_inside_a_country(self):
        r = reading("DE", "2026-12-13")
        self.assertEqual(r["state"], "measured")
        self.assertNotIn("border_only", r)

    def test_accuracy_and_minor_events_do_not_count(self):
        ev = load("2026-12-13.events.json")
        ev["anomalies"] = [a for a in ev["anomalies"] if a["m"] != "jam" or a["tier"] == "minor"]
        self.assertTrue(ev["anomalies"])
        self.assertEqual(nf.day_reading("DE", ev, load("2026-12-13.coverage.json"), CELLS)["state"], "nothing")


class Document(unittest.TestCase):
    def test_rows_base_rate_and_links(self):
        d = nf.fetch(NOW, traffic(), replay)
        self.assertEqual(set(d["countries"]), set(MANIFEST["countries"]))  # Starlink's only, not AS800's
        self.assertEqual((d["days_read"], d["last_day"], d["problems"]), (3, "2026-12-13", []))
        for r in d["countries"].values():
            self.assertEqual(sum(r["days"].values()), d["days_read"])
            self.assertEqual(r["day"], "2026-12-13")
            self.assertTrue(r["link"].startswith(f"{nf.SITE}/map#day=2026-12-13&m=jam"))
        self.assertEqual(d["countries"]["NG"]["days"], {"measured": 0, "nothing": 0, "no_reading": 3})
        self.assertIn("ODbL 1.0", d["credit"])
        self.assertNotIn("cells", json.dumps(d))

    def test_a_drop_takes_the_day_it_began(self):
        d = nf.fetch(NOW, traffic(UA="2026-12-12T09:00:00Z", DE="2026-12-14T03:00:00Z"), replay)["countries"]
        self.assertEqual((d["UA"]["day"], d["UA"]["drop_day"]), ("2026-12-12", True))
        self.assertEqual((d["DE"]["day"], d["DE"]["state"]), ("2026-12-14", "pending"))
        self.assertEqual((d["NZ"]["day"], d["NZ"]["drop_day"]), ("2026-12-13", False))

    def test_a_missing_day_is_left_out_not_counted_quiet(self):
        def gap(url, timeout=30):
            if url.endswith("2026-12-13.coverage.json"):
                raise OSError("404")
            return replay(url)
        d = nf.fetch(NOW, traffic(UA="2026-12-13T09:00:00Z"), gap)
        self.assertEqual((d["days_read"], d["last_day"]), (2, "2026-12-12"))
        self.assertEqual([p["day"] for p in d["problems"]], ["2026-12-13"])
        self.assertEqual(d["countries"]["UA"]["state"], "unread")
        self.assertEqual(d["countries"]["NZ"]["day"], "2026-12-12")

    def test_no_starlink_country_reads_nothing(self):
        self.assertIsNone(nf.fetch(NOW, {"networks": []}, mock.Mock(side_effect=AssertionError("read"))))
        self.assertIsNone(nf.fetch(NOW, None, mock.Mock(side_effect=AssertionError("read"))))


class PageOnly(unittest.TestCase):
    def test_the_feed_is_the_same_with_and_without_it(self):
        snap = blackout_cli.build_snapshot()
        snap["mode"] = "live"
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            shutil.copytree(ROOT / "doctrine", tmp / "doctrine")
            (tmp / "data").mkdir()
            (tmp / "data" / "snapshot.json").write_text(json.dumps(snap), encoding="utf-8")
            without = blackout_cli.build_site(tmp)
            (tmp / "data" / nf.NAME).write_text(json.dumps(nf.fetch(NOW, traffic(), replay)), encoding="utf-8")
            with_it = blackout_cli.build_site(tmp)
            self.assertNotIn(f"data/{nf.NAME}", without)
            self.assertIn(f"data/{nf.NAME}", with_it)
            self.assertEqual(without["data/feed.geojson"], with_it["data/feed.geojson"])
            (tmp / "data" / nf.NAME).unlink()
            blackout_cli.build_site(tmp)
            self.assertFalse((tmp / "site" / "data" / nf.NAME).exists())

    def test_a_failure_is_written_in_the_document_and_no_lane_reads_it(self):
        d = nf.failed(NOW, OSError("down"))
        self.assertEqual((d["countries"], d["problems"][0]["error"]), ({}, "OSError: down"))
        source = (ROOT / "blackout" / "feed.py").read_text(encoding="utf-8")
        self.assertNotIn("noisefloor_context", source)
        self.assertNotIn("satcom-noisefloor", source)
        self.assertTrue(feed.LANES)


if __name__ == "__main__":
    unittest.main()
