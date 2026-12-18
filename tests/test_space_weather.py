"""Space weather in an outage's own hours: Noisefloor's real files (tests/fixtures/space_weather/MANIFEST.json), what
counts as not read, and the rule that none of it reaches the feed."""
from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import space_weather as sw, status_feeds  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


blackout_cli = _load("blackout_cli_swx", ROOT / "tools" / "blackout.py")
base_rate = _load("swx_base_rate", ROOT / "tools" / "swx_base_rate.py")

FIX = Path(__file__).parent / "fixtures" / "space_weather"
CURRENT = json.loads((FIX / "current.json").read_text(encoding="utf-8"))
NOW = sw._t(CURRENT["generated"]) + timedelta(minutes=20)


def replay(url, timeout=30):
    return json.loads((FIX / url.rsplit("/", 1)[1]).read_text(encoding="utf-8"))


def outage(start, minutes, cc="CA"):
    return {"id": f"ioda-{cc}", "country": cc, "start_time": start, "duration_minutes": minutes}


def incident(feed, start):
    return {"feed": feed, "incident_id": "abc", "started_at": start}


def with_current(change):
    doc = copy.deepcopy(CURRENT)
    change(doc)
    return lambda url, timeout=30: doc if url.endswith("current.json") else replay(url)


class Rows(unittest.TestCase):
    def test_an_outage_in_a_g3_storm_gets_the_level_and_noaas_words(self):
        d = sw.fetch(NOW, {"outages": [outage("2026-10-10T16:10:00Z", 240)]}, replay)
        r = d["rows"]["outage:ioda-CA"]
        self.assertEqual((r["G"]["level"], r["G"]["kp"], r["G"]["start"]), (3, 7.33, "2026-10-10T15:00:00Z"))
        self.assertEqual(r["power"], "Voltage corrections may be required, false alarms triggered on some protection devices.")
        # The 7-day file does not reach back to October: not read, never level 0.
        self.assertIsNone(r["R"])
        self.assertIsNone(r["S"])
        self.assertIsNone(r["satcom_advisories"])  # on file from 11 Dec 2026 only
        self.assertEqual(d["problems"], [])

    def test_an_outage_below_g3_gets_no_row(self):
        day = CURRENT["indices"]["kp_3h"][10]["start"]
        self.assertEqual(sw.fetch(NOW, {"outages": [outage(day, 300)]}, replay)["rows"], {})
        # The G2 window that ended the October storm (Kp 5.67, 21:00 to 24:00).
        self.assertEqual(sw.fetch(NOW, {"outages": [outage("2026-10-10T21:30:00Z", 60)]}, replay)["rows"], {})

    def test_only_windows_that_meet_the_hours_count(self):
        # Ended at 15:00 exactly, when the storm's first G3 window opened.
        self.assertEqual(sw.fetch(NOW, {"outages": [outage("2026-10-10T13:00:00Z", 120)]}, replay)["rows"], {})
        r = sw.fetch(NOW, {"outages": [outage("2026-10-10T13:00:00Z", 121)]}, replay)["rows"]
        self.assertEqual(r["outage:ioda-CA"]["G"]["level"], 3)

    def test_satellite_reports_carry_every_level_and_others_none(self):
        start = CURRENT["indices"]["kp_3h"][20]["start"]
        d = sw.fetch(NOW, {"provider_incidents": [incident("viasat-mss", start), incident("zoom", start)]}, replay)
        self.assertEqual(list(d["rows"]), ["provider:viasat-mss:abc"])
        r = d["rows"]["provider:viasat-mss:abc"]
        self.assertEqual([r[k]["level"] for k in "GRS"], [0, 0, 0])
        self.assertEqual(r["satcom_advisories"], [])
        self.assertTrue(set(sw.SATELLITE_FEEDS) <= {f["id"] for f in status_feeds.FEEDS})

    def test_a_report_older_than_seven_days_says_where_r_and_s_begin(self):
        r = sw.fetch(NOW, {"provider_incidents": [incident("viasat-mss", "2026-12-02T00:00:00Z")]}, replay)["rows"]["provider:viasat-mss:abc"]
        self.assertNotIn("read_from", r["G"])
        self.assertEqual(r["R"]["read_from"], CURRENT["indices"]["r_3h"][0]["start"])
        self.assertEqual(r["advisories_from"], CURRENT["advisories_meta"]["complete_from"] + "T00:00:00Z")

    def test_flagged_satellite_drops(self):
        start = CURRENT["indices"]["kp_3h"][30]["start"]
        until = sw._ts(sw._t(start) + timedelta(hours=2))
        snap = {"satcom_traffic": {"networks": [{"asn": 14593, "radar": {
            "world": {"weekday": {"state": "ok"}, "short": {"state": "fired", "since": start, "until": until}},
            "countries": {"UA": {"weekday": {"state": "fired", "since": start}}, "DE": {"weekday": {"state": "held", "since": start}}}}}]},
            "asn_watch": [{"asn": "AS14593", "indicator_id": "BO-IND-6", "window_start": start, "window_end": until},
                          {"asn": "AS8075", "indicator_id": "BO-IND-6", "window_start": start, "window_end": until}]}
        rows = sw.fetch(NOW, snap, replay)["rows"]
        self.assertEqual(set(rows), {"satcom:14593:world", "satcom:14593:UA", "asn:AS14593"})
        self.assertEqual((rows["satcom:14593:world"]["to"], rows["satcom:14593:UA"]["to"]), (until, sw._ts(NOW)))


class Advisories(unittest.TestCase):
    ADV = {"id": "PECASUS-2026/201", "centre_name": "PECASUS", "effect": "SATCOM", "level_name": "moderate", "observed": True,
           "valid_from": "2026-12-14T06:00:00Z", "valid_to": "2026-12-14T12:00:00Z", "text": "One sentence."}

    def ids(self, a, b, **change):
        doc = {"advisories": [{**self.ADV, **change}]}
        return [x["id"] for x in sw.advisories(doc, sw._t(a), sw._t(b))]

    def test_only_satcom_advisories_in_force_in_the_hours(self):
        self.assertEqual(self.ids("2026-12-14T11:00:00Z", "2026-12-15T00:00:00Z"), ["PECASUS-2026/201"])
        self.assertEqual(self.ids("2026-12-14T13:00:00Z", "2026-12-15T00:00:00Z"), [])
        self.assertEqual(self.ids("2026-12-14T13:00:00Z", "2026-12-15T00:00:00Z", valid_to=None), ["PECASUS-2026/201"])
        self.assertEqual(self.ids("2026-12-14T11:00:00Z", "2026-12-15T00:00:00Z", effect="GNSS"), [])

    def test_an_unread_listing_is_not_no_advisory(self):
        get = with_current(lambda d: d.update(advisories_state="listing not read"))
        r = sw.fetch(NOW, {"provider_incidents": [incident("viasat-mss", "2026-12-14T00:00:00Z")]}, get)
        self.assertIsNone(r["rows"]["provider:viasat-mss:abc"]["satcom_advisories"])


class NotRead(unittest.TestCase):
    def test_now_quotes_the_files_own_words(self):
        n = sw.fetch(NOW, {}, replay)["now"]
        self.assertEqual(n["levels"]["G"], {"level": 0, "text": "below G1"})
        self.assertEqual(n["satcom"], CURRENT["effects"]["satcom"]["text"])

    def test_an_old_file_or_a_stale_source_is_no_current_reading(self):
        self.assertIsNone(sw.fetch(NOW + timedelta(hours=3), {}, replay)["now"])
        self.assertIsNone(sw.fetch(NOW, {}, with_current(lambda d: d["sources"][0].update(stale=True)))["now"])
        self.assertIsNone(sw.fetch(NOW, {}, with_current(lambda d: d["effects"].update(stale=True)))["now"]["satcom"])

    def test_hours_after_the_files_last_window_are_said(self):
        late = NOW + timedelta(hours=9)
        r = sw.fetch(late, {"provider_incidents": [incident("viasat-mss", CURRENT["generated"])]}, replay)["rows"]["provider:viasat-mss:abc"]
        self.assertEqual(r["G"]["read_to"], sw._ts(sw._t(CURRENT["indices"]["kp_3h"][-1]["start"]) + sw.WINDOW))

    def test_a_missing_history_is_listed_and_the_row_left_out(self):
        def get(url, timeout=30):
            if url.endswith("history.json"):
                raise OSError("404")
            return replay(url)
        d = sw.fetch(NOW, {"outages": [outage("2026-10-10T16:10:00Z", 240)]}, get)
        self.assertEqual((d["rows"], d["problems"][0]["file"]), ({}, "history.json"))

    def test_another_contract_is_refused(self):
        with self.assertRaises(ValueError):
            sw.fetch(NOW, {}, with_current(lambda d: d.update(contract="nf-swx/2")))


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
            (tmp / "data" / sw.NAME).write_text(json.dumps(sw.fetch(NOW, snap, replay)), encoding="utf-8")
            with_it = blackout_cli.build_site(tmp)
            self.assertNotIn(f"data/{sw.NAME}", without)
            self.assertIn(f"data/{sw.NAME}", with_it)
            for f in ("data/feed.geojson", "data/snapshot.json"):
                self.assertEqual(without[f], with_it[f])
            (tmp / "data" / sw.NAME).unlink()
            blackout_cli.build_site(tmp)
            self.assertFalse((tmp / "site" / "data" / sw.NAME).exists())

    def test_a_failure_is_written_in_the_document_and_the_feed_never_reads_it(self):
        d = sw.failed(NOW, OSError("down"))
        self.assertEqual((d["rows"], d["now"], d["problems"][0]["error"]), ({}, None, "OSError: down"))
        source = (ROOT / "blackout" / "feed.py").read_text(encoding="utf-8")
        self.assertNotIn("space_weather", source)
        self.assertNotIn("space-weather", source)


class BaseRate(unittest.TestCase):
    T0 = int(datetime(2024, 5, 10, tzinfo=timezone.utc).timestamp())

    def kp(self, high=()):
        return {self.T0 + i * base_rate.WINDOW: 7.0 if i in high else 2.0 for i in range(-300, 300)}

    def test_windows_within_a_day_are_one_storm(self):
        self.assertEqual([len(s) for s in base_rate.storms(self.kp({0, 1, 8, 30}))], [3, 1])

    def test_controls_leave_out_disturbed_days(self):
        kp = self.kp({0})
        self.assertEqual(len(base_rate.controls([self.T0], kp)), 8)
        kp[self.T0 + 7 * base_rate.DAY] = 5.0
        self.assertEqual(len(base_rate.controls([self.T0], kp)), 7)

    def test_drops_merge_signals_and_leave_out_short_ones_and_bursts(self):
        def ev(cc, start, minutes, ds="bgp"):
            return {"location": f"country/{cc}", "start": self.T0 + start * 60, "duration": minutes * 60, "datasource": ds}
        ds = base_rate.drops([ev("CA", 0, 60), ev("CA", 30, 60, "ping-slash24"), ev("CA", 300, 10), ev("FI", 0, 60, "merit-nt")])
        self.assertEqual(ds, [(self.T0, self.T0 + 5400, "CA")])
        many = [ev(f"{a}{b}", 600, 60) for a in "ABCDE" for b in "WXYZ"]
        self.assertEqual((base_rate.drops(many), len(base_rate.drops(many, bursts_out=False))), ([], 20))

    def test_a_count_no_different_from_its_controls_is_chance(self):
        kp = self.kp({0})
        ds = [(self.T0 + d * base_rate.DAY + 60, self.T0 + d * base_rate.DAY + 7200, "CA") for d in (0, *base_rate.SHIFTS)]
        r = base_rate.test(ds, base_rate.storms(kp), kp)
        self.assertEqual((r["observed"], r["expected"], r["ratio"], r["p"]), (1, 1.0, 1.0, 1.0))

    def test_geomagnetic_latitude(self):
        self.assertAlmostEqual(base_rate.geomagnetic_lat(80.8, -72.8), 90, delta=0.1)
        high = base_rate.high_latitude()
        self.assertTrue({"CA", "IS", "NO", "FI", "SE", "RU"} <= high)
        self.assertFalse({"US", "JP", "FR", "AU"} & high)


if __name__ == "__main__":
    unittest.main()
