"""Quarterly digest from history/trends-days.jsonl (blackout/quarters.py)."""
import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import archive, quarters  # noqa: E402


def days(first, last):
    d = date.fromisoformat(first)
    while d <= date.fromisoformat(last):
        yield d.isoformat()
        d += timedelta(days=1)


def held(first, last):
    return [{"kind": "day", "day": d, "countries": 1, "read_at": "2026-11-20T16:11:10Z"} for d in days(first, last)]


class QuarterTests(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(quarters.bounds("2026-Q4"), (date(2026, 10, 1), date(2026, 12, 31)))
        self.assertEqual(quarters.bounds("2027-Q1"), (date(2027, 1, 1), date(2027, 3, 31)))
        self.assertEqual(quarters.quarter_of("2026-09-30"), "2026-Q3")

    def test_counts_standing_apart_and_partial(self):
        rows = held("2026-09-21", "2026-10-02") + [
            {"kind": "country", "day": "2026-09-21", "country": "BM", "episodes": 0, "hours": 24.0, "standing": True},
            {"kind": "country", "day": "2026-09-22", "country": "CF", "episodes": 1, "hours": 5.42},
            {"kind": "country", "day": "2026-09-23", "country": "CF", "episodes": 2, "hours": 1.0,
             "radar_outages": [{"cause": "power"}], "radar_anomalies": 2},
            {"kind": "country", "day": "2026-10-01", "country": "IR", "episodes": 1, "hours": 3.0,
             "netblocks_connectivity": 2},
        ]
        doc = quarters.build(rows, {"CF": "Central African Republic"})
        self.assertEqual(doc["format"], quarters.FORMAT)
        self.assertEqual([q["quarter"] for q in doc["quarters"]], ["2026-Q4", "2026-Q3"])     # newest first
        q3 = doc["quarters"][1]
        self.assertFalse(q3["complete"])
        self.assertEqual((q3["days_held"], q3["days"], q3["held_from"]), (10, 92, "2026-09-21"))
        cf, bm = q3["countries"]
        self.assertEqual(cf["name"], "Central African Republic")
        self.assertEqual((cf["hours"], cf["episodes"], cf["outage_days"], cf["radar_outages"]), (6.42, 3, 2, 1))
        self.assertEqual(cf["radar_anomalies"], 2)
        self.assertIsNone(cf["netblocks"])                       # not reported, not zero
        self.assertEqual((bm["hours"], bm["standing_hours"], bm["outage_days"]), (0, 24.0, 0))
        self.assertEqual(q3["total"]["countries_with_outage"], 1)
        self.assertEqual(q3["total"]["standing_hours"], 24.0)
        self.assertEqual(q3["months"], [{"month": "2026-09", "hours": 6.42, "episodes": 3}])
        self.assertNotIn("previous", q3)
        self.assertEqual(doc["quarters"][0]["countries"][0]["netblocks"], 2)

    def test_previous_only_when_both_complete(self):
        rows = held("2026-07-01", "2026-12-31") + [
            {"kind": "country", "day": "2026-08-01", "country": "SD", "episodes": 1, "hours": 10.0},
            {"kind": "country", "day": "2026-11-01", "country": "SD", "episodes": 1, "hours": 4.0},
            {"kind": "country", "day": "2026-11-02", "country": "IQ", "episodes": 1, "hours": 2.0},
        ]
        q4, q3 = quarters.build(rows)["quarters"]
        self.assertTrue(q4["complete"] and q3["complete"])
        self.assertEqual(q4["previous"], "2026-Q3")
        self.assertEqual({c["cc"]: c["hours_previous"] for c in q4["countries"]}, {"SD": 10.0, "IQ": 0})
        partial = quarters.build(rows[:-200] + rows[-3:])["quarters"]
        self.assertTrue(all("previous" not in q for q in partial))

    def test_unmarked_standing_run_found_again(self):
        rows = held("2026-09-21", "2026-10-05") + [
            {"kind": "country", "day": d, "country": "BM", "episodes": 0, "hours": 24.0, "hours_by_signal": {"bgp": 24.0}}
            for d in days("2026-09-21", "2026-10-05")] + [
            {"kind": "country", "day": "2026-10-02", "country": "IR", "episodes": 1, "hours": 3.0,
             "hours_by_signal": {"bgp": 3.0}}]
        q4 = quarters.build(rows)["quarters"][0]
        bm = next(c for c in q4["countries"] if c["cc"] == "BM")
        self.assertEqual((bm["hours"], bm["standing_hours"], bm["outage_days"]), (0, 120.0, 0))
        self.assertEqual(q4["countries"][0]["cc"], "IR")
        self.assertEqual(q4["months"], [{"month": "2026-10", "hours": 3.0, "episodes": 1}])

    def test_a_darknet_only_day_counts_no_episode(self):
        rows = held("2026-11-22", "2026-11-23") + [
            {"kind": "country", "day": "2026-11-22", "country": "AE", "episodes": 39, "hours": 0.0,
             "hours_by_signal": {"merit-nt": 11.0}},
            {"kind": "country", "day": "2026-11-23", "country": "AE", "episodes": 2, "hours": 1.0,
             "hours_by_signal": {"merit-nt": 3.0, "bgp": 1.0}}]
        q4 = quarters.build(rows)["quarters"][0]
        self.assertEqual((q4["countries"][0]["episodes"], q4["total"]["episodes"], q4["months"][0]["episodes"]), (2, 2, 2))

    def test_committed_november_leaves_out_its_darknet_only_episodes(self):
        rows = [r for r in quarters.read_rows(ROOT / "history" / archive.TRENDS_FILE) if r["day"][:7] == "2026-11"]
        self.assertEqual(sum(r.get("episodes") or 0 for r in rows if r["kind"] == "country"), 663)
        self.assertEqual(quarters.build(rows)["quarters"][0]["total"]["episodes"], 228)

    def test_empty_archive(self):
        self.assertEqual(quarters.build([])["quarters"], [])
        self.assertEqual(quarters.read_rows(ROOT / "no-such-file.jsonl"), [])

    def test_committed_archive_builds(self):
        rows = quarters.read_rows(ROOT / "history" / archive.TRENDS_FILE)
        doc = quarters.build(rows)
        self.assertTrue(doc["quarters"])
        for q in doc["quarters"]:
            self.assertLessEqual(q["days_held"], q["days"])
            json.dumps(q)

    def test_page_reads_the_published_file(self):
        js = (ROOT / "site_src" / "quarterly.js").read_text(encoding="utf-8")
        self.assertIn(f"data/{quarters.NAME}", js)
        html = (ROOT / "site_src" / "quarterly.html").read_text(encoding="utf-8")
        self.assertIn('src="quarterly.js"', html)
        self.assertIn('href="quarterly.html"', (ROOT / "site_src" / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
