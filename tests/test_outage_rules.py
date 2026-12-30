"""The outage rules of method blackout-1.2: collection bursts, the kept peak reading, reports beside a single-signal dip,
near-zero US demand and the OONI baseline.

The dates, countries, drops and durations are the ones Blackout published on those days (history/log) and the bursts
IODA listed (notes.ioda_bursts_left_out in data/trends.json). The series between them are drawn flat at the published
level, as the raw signals of those days were not recorded."""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import cables, eia, feed, ioda, ooni, trends  # noqa: E402
from tic_doctrine import contract, registers  # noqa: E402

_spec = importlib.util.spec_from_file_location("blackout_cli_rules", ROOT / "tools" / "blackout.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

REGS = registers.ids(ROOT / "doctrine")
OTHERS = ["AD", "AG", "AI", "AW", "BB", "BI", "BJ", "BM", "BN", "BQ", "BS", "BT", "BZ", "CF", "CG", "CK", "CV", "CW", "DJ",
          "DM", "ER", "FJ", "FK", "FO", "GA", "GD", "GF", "GI", "GL", "GM", "GN", "GP", "GQ", "GU", "GW", "GY", "HT", "IM",
          "JE", "KI", "KM", "KN", "KY", "LA", "LC", "LI", "LR", "LS", "MC", "ME", "MF", "MH", "MP"]


def ts(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())


def event(cc: str, ds: str, start: int, end: int, score: float = 500.0) -> dict:
    return {"location": f"country/{cc}", "location_name": cc, "start": start, "duration": end - start,
            "datasource": ds, "score": score}


def ioda_answers(events: list[dict], drops: dict):
    """IODA's two answers. `drops` is {(country, signal): [(start, end, drop %)]}; every signal is 1,000 otherwise."""
    def fetch(url):
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path.endswith("/outages/events"):
            return {"data": events}
        cc = u.path.rsplit("/", 1)[1]
        t0, t1 = int(q["from"]) - int(q["from"]) % 300, int(q["until"])

        def level(ds, t):
            return 1000.0 * (1 - max([d for s, e, d in drops.get((cc, ds), []) if s <= t < e], default=0.0) / 100)
        return {"data": [[{"entityName": cc, "datasource": ds, "from": t0, "step": 300,
                           "values": [level(ds, t) for t in range(t0, t1, 300)]} for ds in ("bgp", "ping-slash24")]]}
    return fetch


def run(events, drops, now, carry=None):
    out, stats = ioda.fetch_ioda_live(fetch=ioda_answers(events, drops), now=now, carry=carry)
    return {o["country"]: o for o in out}, json.loads(json.dumps(stats))  # the carry goes through JSON on the site


def items(raw: dict) -> dict:
    fc = feed.build_feed(cli.build_snapshot({"mode": "live", "orders": [], **raw}))
    errs = {f["properties"]["id"]: e for f in fc["features"]
            if (e := [m for _, sev, m in contract.check(f, REGS) if sev == "error"])}
    assert not errs, errs
    return {f["properties"]["id"]: f["properties"] for f in fc["features"]}


class CollectionBursts(unittest.TestCase):
    def test_the_burst_of_10_december_is_one_collection_event(self):
        """BGP events began in 62 countries at 04:50 UTC. Six were published as outages, on their active-probing drop."""
        t0, now = ts("2026-12-10 04:50"), ts("2026-12-10 05:45")
        six = {"DM": 30.0, "GD": 30.0, "PW": 33.3, "ST": 30.0, "TL": 30.0, "VU": 30.0}
        ccs = sorted(set(OTHERS) | set(six))
        drops = {(cc, "ping-slash24"): [(t0, now, d)] for cc, d in six.items()}
        drops |= {(cc, "bgp"): [(t0, now, 11.7)] for cc in ccs}
        out, stats = run([event(cc, "bgp", t0, now) for cc in ccs], drops, now)
        self.assertEqual(out, {})
        self.assertEqual(stats["held_in_burst"], ccs)
        burst, = stats["bursts"]
        self.assertEqual((burst["datasource"], burst["start"], burst["end"], burst["countries"]),
                         ("bgp", "2026-12-10T04:50:00Z", None, ccs))
        stats.pop("carry")
        by = items({"generated_at": "2026-12-10T05:45:57Z", "outages": [], "collection": {"ioda": stats}})
        p = by["blackout:burst:bgp:2026-12-10T04"]
        self.assertEqual((p["tier"], p["hypothesis_id"], p["direction"]), ("routine", "BO-H-1C", "supports"))
        self.assertIn(f"in {len(ccs)} countries", p["title"])
        self.assertIn("still open", p["summary"])
        self.assertFalse([i for i in by if i.startswith("blackout:outage:")])
        # After the burst, with every event ended, there is still no outage to publish.
        end = ts("2026-12-10 05:50")
        out, stats = run([event(cc, "bgp", t0, end) for cc in ccs], drops, ts("2026-12-10 08:08"), stats.get("carry"))
        self.assertEqual((out, stats["bursts"][0]["end"]), ({}, "2026-12-10T05:50:00Z"))

    def test_micronesias_outage_of_15_december_is_published_after_its_burst(self):
        t0, over = ts("2026-12-15 13:00"), ts("2026-12-15 14:00")
        drops = {("FM", "bgp"): [(t0, t0 + 13 * 3600, 31.6)], ("FM", "ping-slash24"): [(t0, t0 + 13 * 3600, 47.5)]}

        def listed(now):
            return ([event(cc, "bgp", t0, min(over, now)) for cc in OTHERS]
                    + [event("FM", "bgp", t0, min(t0 + 13 * 3600, now))])
        now = ts("2026-12-15 13:55")
        out, stats = run(listed(now), drops, now)
        self.assertEqual((out, stats["held_in_burst"][0:1]), ({}, ["AD"]))
        self.assertIn("FM", stats["held_in_burst"])
        now = ts("2026-12-15 21:46")
        out, stats = run(listed(now), drops, now, stats["carry"])
        fm = out["FM"]
        self.assertEqual(list(out), ["FM"])
        self.assertEqual((fm["indicator_id"], fm["bgp_drop_pct"], fm["probing_drop_pct"]), ("BO-IND-1", 31.6, 47.5))
        self.assertEqual((fm["start_time"], fm["duration_minutes"]), ("2026-12-15T13:00:00Z", 526))
        self.assertIn("measured only from 14:00 UTC on 15 Dec", fm["summary"])
        self.assertIn("over 7 h 46 min", fm["summary"])
        # A day later IODA lists only the event that is still open. The burst is known from the run before.
        late = [event("FM", "bgp", t0, ts("2026-12-16 15:00"))]
        out, stats = run(late, {("FM", "bgp"): [(t0, ts("2026-12-16 15:00"), 31.6)]}, ts("2026-12-16 15:00"),
                         stats["carry"])
        self.assertEqual(out["FM"]["burst"]["end"], "2026-12-15T14:00:00Z")
        self.assertEqual(stats["bursts"], [])  # it began before this run's window, so it is not listed again

    def test_a_burst_that_stays_open_holds_a_country_for_six_hours_at_most(self):
        """57 countries' BGP events from 22 Dec 2026 02:45 UTC were still open on 30 Dec."""
        t0 = ts("2026-12-22 02:45")
        drops = {("FM", "bgp"): [(t0, t0 + 9 * 86400, 40.0)], ("AD", "bgp"): [(t0, t0 + 3600, 40.0)]}

        def at(now):
            return run([event(cc, "bgp", t0, now) for cc in OTHERS] + [event("FM", "bgp", t0, now, 900.0)], drops, now)[0]
        self.assertEqual(at(t0 + 5 * 3600), {})
        self.assertEqual(at(t0 + 6 * 3600 + 1200), {})
        out = at(ts("2026-12-30 11:38"))
        self.assertEqual((list(out), out["FM"]["indicator_id"]), (["FM"], "BO-IND-1"))  # the others are at their usual level
        # A fresh outage elsewhere is measured before the burst's flags, whatever their scores.
        now = ts("2026-12-30 11:38")
        evs = [event(cc, "bgp", t0, now, 9e4) for cc in OTHERS] + [event("ZW", "ping-slash24", now - 7200, now, 10.0),
                                                                  event("ZW", "bgp", now - 7200, now, 10.0)]
        fresh = {("ZW", ds): [(now - 7200, now, 60.0)] for ds in ("bgp", "ping-slash24")}
        self.assertEqual(list(run(evs, fresh, now)[0]), ["ZW"])
        self.assertIn("measured only from 08:45 UTC on 22 Dec, six hours after the burst began", out["FM"]["summary"])

    def test_a_short_tail_after_a_burst_is_not_an_outage(self):
        t0 = ts("2026-12-15 13:00")
        evs = [event(cc, "bgp", t0, t0 + 3600) for cc in OTHERS] + [event("FM", "bgp", t0, t0 + 3600 + 1500)]
        out, stats = run(evs, {("FM", "bgp"): [(t0, t0 + 5100, 40.0)]}, t0 + 6 * 3600)
        self.assertEqual((out, "FM" in stats["held_in_burst"]), ({}, True))

    def test_paraguays_outage_of_9_december_survives_the_burst_90_minutes_after_it(self):
        t0, burst0, now = ts("2026-12-09 00:30"), ts("2026-12-09 02:00"), ts("2026-12-09 05:45")
        evs = [event(cc, "bgp", burst0, burst0 + 3600) for cc in OTHERS + ["PY"]]
        evs += [event("PY", "ping-slash24", t0, now, 95847.2), event("PY", "bgp", t0 + 1800, burst0 - 300)]
        drops = {("PY", "bgp"): [(t0, now, 24.8)], ("PY", "ping-slash24"): [(t0, now, 70.9)]}
        out, stats = run(evs, drops, now)
        self.assertEqual(list(out), ["PY"])
        py = out["PY"]
        self.assertEqual((py["indicator_id"], py["start_time"], py["duration_minutes"], py["burst"]),
                         ("BO-IND-1", "2026-12-09T00:30:00Z", 315, None))
        self.assertEqual(len(stats["bursts"]), 1)

    def test_the_daily_series_uses_the_same_burst_rule(self):
        self.assertIs(trends.ioda_bursts, ioda.ioda_bursts)


def paraguay(at: str, minutes: int, bgp: float, probing: float) -> dict:
    return {"country": "PY", "country_name": "Paraguay", "start_time": "2026-12-09T00:30:00Z", "duration_minutes": minutes,
            "bgp_drop_pct": bgp, "probing_drop_pct": probing, "darknet_drop_pct": None}


class KeptPeak(unittest.TestCase):
    def test_paraguay_keeps_bo_ind_1_when_its_routes_come_back(self):
        """Published on 9 Dec 2026: BO-IND-4 at 01:45, BO-IND-1 at 05:45, and BO-IND-4 again from 09:45 UTC."""
        met: list = []
        first = ioda.keep_peak(paraguay("01:45", 75, 1.1, 49.6), met, ts("2026-12-09 01:45"))
        self.assertEqual((ioda.normalize_ioda_events([first])[0]["indicator_id"], met), ("BO-IND-4", []))
        second = ioda.normalize_ioda_events([ioda.keep_peak(paraguay("05:45", 315, 24.8, 70.9), met, ts("2026-12-09 05:45"))])[0]
        self.assertEqual((second["indicator_id"], second["current"]), ("BO-IND-1", None))
        met = json.loads(json.dumps(met))
        third = ioda.normalize_ioda_events([ioda.keep_peak(paraguay("09:45", 555, 2.6, 59.7), met, ts("2026-12-09 09:45"))])[0]
        self.assertEqual((third["indicator_id"], third["bgp_drop_pct"], third["probing_drop_pct"]), ("BO-IND-1", 24.8, 70.9))
        self.assertEqual(third["current"], {"bgp_drop_pct": 2.6, "probing_drop_pct": 59.7, "darknet_drop_pct": None,
                                            "duration_minutes": 555})
        self.assertEqual(third["duration_minutes"], 555)
        self.assertIn("at its peak, read over the first 5 h 15 min", third["summary"])
        self.assertIn("Over the 9 h 15 min read so far the signals are at BGP -2.6%, active probing -59.7%", third["summary"])
        # Even a reading under the 20% floor stays listed, with its peak.
        last = ioda.normalize_ioda_events([ioda.keep_peak(paraguay("12", 5400, 0.0, 12.0), met, ts("2026-12-12 18:30"))])[0]
        self.assertEqual((last["indicator_id"], last["drop_pct"], last["current"]["probing_drop_pct"]), ("BO-IND-1", 70.9, 12.0))
        p = items({"generated_at": "2026-12-09T09:45:54Z", "outages": [third]})["blackout:outage:py:2026-12-09T00"]
        self.assertEqual((p["tier"], p["indicator_id"], p["direction"]), ("anomaly", "BO-IND-1", "neutral"))
        self.assertEqual(p["title"], "Paraguay: 70.9% connectivity drop at its peak (bgp+ping-slash24)")
        self.assertNotIn("not a confirmed outage", p["summary"])

    def test_the_collector_carries_the_peak_from_run_to_run(self):
        t0, back = ts("2026-12-09 00:30"), ts("2026-12-09 05:00")
        drops = {("PY", "bgp"): [(t0, back, 24.8)], ("PY", "ping-slash24"): [(t0, t0 + 86400, 70.9)]}
        now = ts("2026-12-09 05:45")
        out, stats = run([event("PY", "ping-slash24", t0, now)], drops, now)
        self.assertEqual(out["PY"]["indicator_id"], "BO-IND-1")
        now = ts("2026-12-09 13:45")
        evs = [event("PY", "ping-slash24", t0, now)]
        self.assertEqual(run(evs, drops, now)[0]["PY"]["indicator_id"], "BO-IND-4")  # nothing carried
        out, stats = run(evs, drops, now, stats["carry"])
        self.assertEqual((out["PY"]["indicator_id"], out["PY"]["bgp_drop_pct"], out["PY"]["current"]["bgp_drop_pct"]),
                         ("BO-IND-1", 24.8, 0.0))
        # Another outage of the same country is a new incident, with no peak of its own yet.
        later = ts("2026-12-13 12:00")
        out, _ = run([event("PY", "ping-slash24", later - 7200, later)], {("PY", "ping-slash24"): [(later - 7200, later, 40.0)]},
                     later, stats["carry"])
        self.assertEqual(out["PY"]["indicator_id"], "BO-IND-4")

    def test_an_outage_that_meets_the_rule_now_comes_before_a_kept_one(self):
        kept = {**paraguay("x", 5000, 0.0, 30.0), "peak": {**paraguay("x", 300, 60.0, 90.0), "at": "2026-12-09T05:45:00Z"}}
        fresh = {**paraguay("x", 60, 40.0, 41.0), "start_time": "2026-12-12T00:00:00Z"}
        self.assertGreater(ioda._rank(fresh), ioda._rank(kept))
        self.assertGreater(ioda._rank(kept), ioda._rank({**fresh, "bgp_drop_pct": 0.0}))

    def test_the_corridor_check_uses_the_present_reading(self):
        kept, = ioda.normalize_ioda_events([{**paraguay("x", 555, 2.0, 5.0), "country": "YE", "country_name": "Yemen",
                                             "peak": {**paraguay("x", 300, 50.0, 60.0), "at": "2026-12-09T05:45:00Z"}}])
        dj, = ioda.normalize_ioda_events([{**paraguay("x", 555, 50.0, 60.0), "country": "DJ", "country_name": "Djibouti"}])
        self.assertTrue(cables.correlate_cable_corridors([kept, dj]))  # by its peak it would count
        self.assertEqual(cables.correlate_cable_corridors([ioda.present(o) for o in (kept, dj)]), [])

    def test_an_unread_ioda_run_leaves_the_carry_as_it_was(self):
        carry = {"bursts": [], "met": [{"country": "PY"}]}
        with mock.patch.object(cli, "_published_json", return_value={"mode": "live", "ioda_carry": carry}):
            self.assertEqual(cli.previous_ioda(), carry)
        with mock.patch.object(cli, "_published_json", return_value={"mode": "seed", "ioda_carry": carry}):
            self.assertIsNone(cli.previous_ioda())
        self.assertEqual(cli.build_snapshot({"mode": "live", "ioda_carry": carry})["ioda_carry"], carry)


class SingleSignalBesideAReport(unittest.TestCase):
    """The three nationwide power failures that Blackout called measurement artefacts."""

    def item(self, cc, start, radar=(), posts=(), **drops):
        o, = ioda.normalize_ioda_events([{"country": cc, "start_time": start, "duration_minutes": 180,
                                          "bgp_drop_pct": 0.0, "probing_drop_pct": 0.0, "darknet_drop_pct": None, **drops}])
        self.assertEqual(o["indicator_id"], "BO-IND-4")
        raw = {"generated_at": start[:10] + "T23:00:00Z", "outages": [o],
               "radar": {"annotations": [], "anomalies": [], "read": {}}, "netblocks": {"recent": [], "last_30d": list(posts)}}
        snap = cli.build_snapshot({"mode": "live", "orders": [], **raw})
        snap["radar"]["annotations"] = [{"countries": [cc], "start": t} for t in radar]
        with mock.patch.object(feed, "_radar_features", return_value=[]):
            by = {f["properties"]["id"]: f["properties"] for f in feed.build_feed({**snap, "outages": [o]})["features"]
                  if f["properties"]["id"].startswith("blackout:outage:")}
        return by[f"blackout:outage:{cc.lower()}:{start[:13]}"]

    def check(self, p, who):
        self.assertEqual((p["indicator_id"], p["tier"], p["direction"]), ("BO-IND-4", "routine", "neutral"))
        self.assertNotIn("not a confirmed outage", p["summary"])
        self.assertIn(who, p["summary"])
        self.assertIn("A power failure is one possible cause", p["summary"])

    def test_paraguay_9_december(self):
        post = {"countries": ["PY"], "scope": "connectivity", "posted_at": "2026-12-09T12:41:48Z"}
        self.check(self.item("PY", "2026-12-09T00:30:00Z", posts=[post], probing_drop_pct=49.6), "NetBlocks reports lost")

    def test_cote_divoire_23_november(self):
        post = {"countries": ["CI"], "scope": "connectivity", "posted_at": "2026-11-23T18:29:38Z"}
        self.check(self.item("CI", "2026-11-23T16:00:00Z", posts=[post], radar=["2026-11-23T17:00:00Z"],
                             probing_drop_pct=1.0, darknet_drop_pct=60.0), "Cloudflare Radar and NetBlocks report lost")

    def test_french_polynesia_3_december(self):
        self.check(self.item("PF", "2026-12-03T08:00:00Z", radar=["2026-12-03T09:00:00Z"], probing_drop_pct=25.0),
                   "Cloudflare Radar reports lost")

    def test_with_no_report_or_only_a_blocked_platform_it_still_reads_as_an_artefact(self):
        post = {"countries": ["PF"], "scope": "platform", "posted_at": "2026-12-03T09:00:00Z"}
        p = self.item("PF", "2026-12-03T08:00:00Z", posts=[post], probing_drop_pct=25.0)
        self.assertEqual((p["direction"], p["hypothesis_id"]), ("supports", "BO-H-1C"))
        self.assertIn("not a confirmed outage", p["summary"])

    def test_the_register_does_not_count_the_dip_against_a_power_failure(self):
        doc = json.loads((ROOT / "doctrine" / "indicators.json").read_text(encoding="utf-8"))
        ind4 = next(i for i in doc["indicators"] if i["id"] == "BO-IND-4")
        self.assertNotIn("OONI", ind4["text"])
        hyps = {h["id"]: h for h in doc["warning_problems"][0]["hypotheses"]}
        self.assertNotIn("BO-IND-4", hyps["BO-H-1B"]["not_emerging"])


class NearZeroDemand(unittest.TestCase):
    NOW = datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc)

    def assess(self, hours: dict):
        """Nevada Power's shape: a flat 4,000 MW forecast and demand at it, but for `hours` ({hours before the last read
        hour: MW})."""
        last = datetime(2026, 12, 18, 22)
        hs = [last - timedelta(hours=i) for i in range(200)]
        return eia.assess("NEVP", "Nevada Power Company", {h: hours.get(i, 4000.0) for i, h in enumerate(hs)},
                          {h: 4000.0 for h in hs}, self.NOW)

    def feed(self, b):
        return items({"generated_at": "2026-12-18T23:00:00Z", "eia": {"read_at": "2026-12-18T23:00:00Z", "bas": [b]}})

    def test_twenty_hours_at_zero_are_a_reporting_gap(self):
        b = self.assess({i: 0.0 for i in range(4, 24)})
        self.assertEqual((b["state"], b["gap"]["hours"], "run" in b), ("gap", 20, False))
        p, = self.feed(b).values()
        self.assertEqual((p["tier"], p["title"]),
                         ("routine", "Nevada Power Company: 0 MW reported, probably a reporting gap, 20 h (EIA-930)"))
        self.assertNotIn("indicator_id", p)
        self.assertNotIn("100%", p["title"] + p["summary"])

    def test_a_real_fall_is_still_low_and_zeros_do_not_widen_the_range(self):
        b = self.assess({**{i: 2000.0 for i in range(3, 9)}, **{i: 0.0 for i in range(40, 60)}})
        self.assertEqual((b["state"], b["run"]["hours"], b["line"], "gap" in b), ("low", 6, eia.FLOOR, False))
        p, = self.feed(b).values()
        self.assertEqual((p["tier"], p["indicator_id"]), ("anomaly", "BO-IND-16"))


class OoniBaseline(unittest.TestCase):
    def rows(self, before: int):
        rows = [{"measurement_start_day": "2026-12-09T01:00:00Z", "test_name": "web_connectivity",
                 "measurement_count": 100, "confirmed_count": 0, "anomaly_count": 40}]
        if before:
            rows.append({"measurement_start_day": "2026-12-08T01:00:00Z", "test_name": "web_connectivity",
                         "measurement_count": before, "confirmed_count": 0, "anomaly_count": 0})
        return rows

    def test_blocking_is_not_said_to_rise_without_an_earlier_rate(self):
        o, = ioda.normalize_ioda_events([{**paraguay("x", 60, 40.0, 50.0), "start_time": "2026-12-09T01:00:00Z"}])
        for before, says in ((0, "OONI has 0 measurements from those earlier hours"),
                             (1, "OONI has 1 measurement from those earlier hours")):
            w = ooni.outage_window(self.rows(before), "2026-12-09T01:00:00Z", 60)
            self.assertEqual((w["rising_blocking"], w["baseline_measurements"], w["rising_tests"]), (False, before, []))
            p, = items({"generated_at": "2026-12-09T02:00:00Z", "outages": [{**o, "ooni_window": w}]}).values()
            self.assertEqual(p["direction"], "neutral")
            self.assertIn(says, p["summary"])
        self.assertTrue(ooni.outage_window(self.rows(50), "2026-12-09T01:00:00Z", 60)["rising_blocking"])


if __name__ == "__main__":
    unittest.main()
