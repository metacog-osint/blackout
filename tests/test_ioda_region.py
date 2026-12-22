"""IODA region outages (BO-IND-23, blackout/ioda_region.py), replayed from real responses recorded 17 Dec 2026."""
from __future__ import annotations

import json
import sys
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))

from blackout import feed, ioda_region  # noqa: E402
from tic_doctrine import contract, registers  # noqa: E402

FIX = json.loads((ROOT / "tests" / "fixtures" / "ioda_region_live.json").read_text(encoding="utf-8"))


def fetch(url: str) -> dict:
    u = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(u.query))
    if u.path.endswith("/outages/events"):
        assert q["entityType"] == "region"
        return FIX["responses"]["events"]
    if u.path.endswith("/entities/query"):
        return FIX["responses"][f"entity/{q['entityCode']}"]
    return FIX["responses"][f"signals/{u.path.rsplit('/', 1)[-1]}"]


def replay(skip=(), regions=12, lookups=12, fetcher=fetch, countries=None):
    old = ioda_region.MAX_REGIONS, ioda_region.MAX_LOOKUPS
    ioda_region.MAX_REGIONS, ioda_region.MAX_LOOKUPS = regions, lookups
    try:
        return ioda_region.fetch_region_live(skip, fetch=fetcher, now=FIX["now"],
                                             countries={} if countries is None else countries)
    finally:
        ioda_region.MAX_REGIONS, ioda_region.MAX_LOOKUPS = old


class TestRegionLane(unittest.TestCase):
    def test_replay_keeps_only_regions_at_the_line(self):
        recs, stats = replay()
        self.assertEqual(stats["problems"], [])
        self.assertEqual((stats["events"], stats["looked_up"], stats["measured"]), (177, 12, 12))
        # 9 under the line; 2 Malaysian and Venezuelan states where only active probing fell while BGP held.
        self.assertEqual((stats["under_line"], stats["probing_alone"]), (9, 2))
        self.assertEqual(len(recs), 1)
        r = recs[0]
        self.assertEqual((r["region_name"], r["country"], r["country_name"]), ("Kwara", "NG", "Nigeria"))
        self.assertEqual((r["bgp_drop_pct"], r["probing_drop_pct"], r["drop_pct"]), (34.7, None, 34.7))
        self.assertEqual(r["low_count"], {"ping-slash24": 12.0})  # probing too thin there to measure
        self.assertEqual(r["indicator_id"], "BO-IND-23")
        self.assertEqual(r["single_signal"], "bgp")
        self.assertGreaterEqual(r["duration_minutes"], 30)
        self.assertIn("Kwara, Nigeria (NG): routed address space (BGP) down 34.7%", r["summary"])

    def test_a_country_already_listed_leaves_its_regions_out(self):
        recs, stats = replay(skip={"NG"})
        self.assertEqual(recs, [])
        self.assertGreaterEqual(stats["left_out_country"], 1)

    def test_the_caps_hold(self):
        seen = []

        def counting(url):
            seen.append(url)
            return fetch(url)
        replay(regions=3, lookups=5, fetcher=counting)
        self.assertEqual(sum("/entities/query" in u for u in seen), 5)
        self.assertEqual(sum("/signals/raw/region/" in u for u in seen), 3)

    def test_standing_and_short_events_are_not_candidates(self):
        now = 1_800_000_000
        evs = [
            {"location": "region/1", "location_name": "Old", "start": now - 4 * 86400, "duration": 4 * 86400,
             "datasource": "bgp", "score": 9e4},
            {"location": "region/2", "location_name": "Short", "start": now - 3600, "duration": 600,
             "datasource": "bgp", "score": 9e3},
            {"location": "region/3", "location_name": "Dark", "start": now - 7200, "duration": 7200,
             "datasource": "merit-nt", "score": 9e3},
            {"location": "region/4", "location_name": "New", "start": now - 7200, "duration": 3600,
             "datasource": "ping-slash24", "score": 5e2},
        ]
        self.assertEqual([c["code"] for c in ioda_region.candidates(evs, now)], ["4"])

    def test_a_failed_lookup_is_a_problem_not_a_guess(self):
        def broken(url):
            if "/entities/query" in url:
                raise OSError("down")
            return fetch(url)
        recs, stats = replay(fetcher=broken)
        self.assertEqual(recs, [])
        self.assertEqual(len(stats["problems"]), 12)
        self.assertTrue(all(p["error"].startswith("region lookup: OSError") for p in stats["problems"]))


    def test_a_table_hit_needs_no_lookup(self):
        seen = []

        def counting(url):
            seen.append(url)
            return fetch(url)
        table = ioda_region.load_countries()
        self.assertGreater(len(table), 4000)
        replay(fetcher=counting, countries={})
        asked = {u.rsplit("entityCode=", 1)[-1] for u in seen if "/entities/query" in u}
        seen.clear()
        _, stats2 = replay(fetcher=counting, countries={c: "NG" for c in asked})
        self.assertEqual(sum("/entities/query" in u for u in seen), 0)
        self.assertEqual((stats2["looked_up"], stats2["from_table"], stats2["problems"]), (0, 12, []))

    def test_a_code_missing_from_the_table_is_looked_up(self):
        recs, stats = replay(countries={"999999": "NG"})
        self.assertEqual((stats["looked_up"], stats["from_table"], stats["problems"]), (12, 0, []))
        self.assertEqual(len(recs), 1)

    def test_one_dropped_connection_is_retried(self):
        seen = []

        def flaky(url):
            if "/entities/query" in url:
                seen.append(url)
                if len(seen) == 1:
                    raise ConnectionResetError("RemoteDisconnected")
            return fetch(url)
        recs, stats = replay(fetcher=flaky)
        self.assertEqual(stats["problems"], [])
        self.assertEqual(len(recs), 1)

    def test_the_committed_table_is_sane(self):
        t = ioda_region.load_countries()
        self.assertTrue(all(len(v) == 2 and v.isalpha() for v in t.values()))
        self.assertNotIn("??", t.values())


class TestRegionFeed(unittest.TestCase):
    def test_items_pass_the_contract_with_no_map_point(self):
        recs, _ = replay()
        feats = feed._region_features({"region_outages": recs}, "2026-12-17T18:15:00Z", "2026-12-18T06:15:00Z",
                                      "actual")
        self.assertEqual(len(feats), 1)
        f = feats[0]
        p = f["properties"]
        self.assertIsNone(f["geometry"])
        self.assertEqual((p["precision_class"], p["countries"], p["indicator_id"]), ("admin1", ["NG"], "BO-IND-23"))
        self.assertEqual((p["direction"], p["hypothesis_id"], p["tier"]), ("neutral", "BO-H-1A", "anomaly"))
        self.assertTrue(p["id"].startswith("blackout:region-outage:ng-"))
        self.assertEqual(p["subject_id"], p["id"].rsplit(":", 1)[0])
        self.assertEqual(p["title"], "Kwara, Nigeria: routed address space (BGP) down 34.7% (one region)")
        regs = registers.ids(ROOT / "doctrine")
        self.assertEqual([m for _, sev, m in contract.check(f, regs) if sev == "error"], [])

    def test_region_problems_sit_on_the_ioda_lane(self):
        self.assertEqual(feed.problem_lanes({"source": "ioda-region", "error": "x"}), {feed.SRC_IODA["id"]})


if __name__ == "__main__":
    unittest.main()
