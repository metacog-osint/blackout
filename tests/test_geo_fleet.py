"""GEO operators' satellites and Orbit's GEO region events: real day files, cut to the fleet's objects
(tests/fixtures/geo_fleet/MANIFEST.json), the fleet map against the register, and the rule that none of it reaches the
feed."""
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

from blackout import feed, geo_fleet as gf, satcom  # noqa: E402

_spec = importlib.util.spec_from_file_location("blackout_cli_gf", ROOT / "tools" / "blackout.py")
blackout_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(blackout_cli)

FIX = Path(__file__).parent / "fixtures" / "geo_fleet"
MANIFEST = json.loads((FIX / "MANIFEST.json").read_text(encoding="utf-8"))
BY_URL = {v["url"]: name for name, v in MANIFEST["files"].items()}
NOW = datetime(2026, 11, 21, 18, 0, tzinfo=timezone.utc)
IPSTAR_1 = 28786


def replay(url, timeout=30):
    if url not in BY_URL:
        raise OSError(f"404 {url}")
    return json.loads((FIX / BY_URL[url]).read_text(encoding="utf-8"))


def sat(doc, norad):
    return next(s for f in doc["fleets"] for s in f["satellites"] if s["norad"] == norad)


class FleetMap(unittest.TestCase):
    def test_agrees_with_the_register(self):
        self.assertEqual(gf.fleet_problems(gf.load(), satcom.load()["networks"]), [])

    def test_by_number_with_owner_and_source(self):
        fleet = gf.load()
        for f in fleet["fleets"]:
            self.assertTrue(f["satellites"], f["id"])
            for s in f["satellites"]:
                self.assertIsInstance(s["norad"], int)
                self.assertTrue(s["source"].startswith("https://"))
                self.assertTrue(s["owner"])
        self.assertEqual({x["operator"] for x in fleet["no_fleet"]}, {"Gilat Telecom", "KVH", "Marlink", "Speedcast"})

    def test_leo_and_meo_networks_are_out(self):
        nets = {a for f in gf.load()["fleets"] for a in f["networks"]}
        for asn in (14593, 800, 60725, 199668):  # Starlink, OneWeb, SES O3b, Bureau 1440
            self.assertNotIn(asn, nets)


class Document(unittest.TestCase):
    def test_ipstar_1_quiet_then_left_up(self):
        d = gf.fetch(NOW, replay, days=2)
        s = sat(d, IPSTAR_1)
        self.assertEqual([(e["day"], e["kind"]) for e in s["events"]], [("2026-11-19", "quiet"), ("2026-11-21", "left up")])
        self.assertEqual((s["events"][1]["from"], s["events"][1]["region"]), ("zone", "graveyard"))
        self.assertEqual(s["region"], "graveyard")
        self.assertEqual(s["link"], f"{gf.ORBIT}/object.html?n={IPSTAR_1}")
        self.assertEqual((d["first_day"], d["last_day"], d["days_read"], d["problems"]), ("2026-11-19", "2026-11-21", 3, []))

    def test_other_objects_events_are_not_shown(self):
        d = gf.fetch(NOW, replay, days=2)
        shown = [e for f in d["fleets"] for s in f["satellites"] for e in s["events"]]
        self.assertEqual(len(shown), 2)  # NTS-3's arrival on 20 Nov is in the file and is no operator's
        self.assertNotIn("NTS-3", json.dumps(d))

    def test_a_missing_day_is_listed_and_today_not_yet_out_is_not(self):
        d = gf.fetch(datetime(2026, 11, 22, 1, 0, tzinfo=timezone.utc), replay, days=4)
        self.assertEqual([p["day"] for p in d["problems"]], ["2026-11-18"])  # 22 Nov: not out yet, not a problem
        self.assertEqual(d["days_read"], 3)

    def test_nothing_read_raises_and_fails_soft(self):
        with self.assertRaises(ValueError):
            gf.fetch(NOW, mock.Mock(side_effect=OSError("down")), days=2)
        d = gf.failed(NOW, OSError("down"))
        self.assertEqual((d["fleets"], d["problems"][0]["error"]), ([], "OSError: down"))

    def test_year_is_in_the_release_name(self):
        self.assertTrue(gf.day_url("2027-01-01").endswith("/geo-2027/2027-01-01.geo-region.json"))

    def test_credit_cites_space_track(self):
        d = gf.fetch(NOW, replay, days=2)
        for words in ("Space-Track.org", "USSPACECOM", "18th Space Defense Squadron", "Not for operational use"):
            self.assertIn(words, d["credit"])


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
            (tmp / "data" / gf.NAME).write_text(json.dumps(gf.fetch(NOW, replay, days=2)), encoding="utf-8")
            with_it = blackout_cli.build_site(tmp)
            self.assertNotIn(f"data/{gf.NAME}", without)
            self.assertIn(f"data/{gf.NAME}", with_it)
            self.assertEqual(without["data/feed.geojson"], with_it["data/feed.geojson"])
            (tmp / "data" / gf.NAME).unlink()
            blackout_cli.build_site(tmp)
            self.assertFalse((tmp / "site" / "data" / gf.NAME).exists())

    def test_no_lane_reads_it(self):
        source = (ROOT / "blackout" / "feed.py").read_text(encoding="utf-8")
        self.assertNotIn("geo_fleet", source)
        self.assertNotIn("satcom-geo-fleet", source)
        self.assertTrue(feed.LANES)


if __name__ == "__main__":
    unittest.main()
