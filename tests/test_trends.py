"""Daily outage series (blackout/trends.py), replayed from the real responses in tests/fixtures/trends (MANIFEST.json)."""
from __future__ import annotations

import gzip
import json
import re
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from blackout import archive, feed, trends  # noqa: E402
from test_blackout import blackout_cli  # noqa: E402
from test_long_probing import recorded_signal  # noqa: E402
from test_netblocks import nb_posts  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "trends"
MANIFEST = json.loads((FIX / "MANIFEST.json").read_text(encoding="utf-8"))
NOW = datetime.strptime(MANIFEST["now"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _load(name):
    return json.loads(gzip.decompress((FIX / name).read_bytes()))


def ioda_fetch(url):
    if "/signals/raw/" in url:   # recorded for this period's three long active-probing events, OSError for the others
        return recorded_signal(url)
    assert "/outages/events?" in url and "entityType=country" in url, url
    return _load("ioda_events.json.gz")


def radar_fetch(url):
    return _load("radar_outages.json.gz" if "annotations/outages" in url else "radar_anomalies.json.gz")


def replay(now=NOW, ioda=ioda_fetch, radar=radar_fetch, nb="replay", previous=None):
    return trends.fetch(now, ioda_fetch=ioda, radar_fetch=radar, netblocks_posts=nb_posts() if nb == "replay" else nb,
                        previous=previous, ioda_pause=(0.0, 0.0))


class TestTrends(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc, cls.problems = replay()

    def test_shape_and_windows(self):
        d = self.doc
        self.assertEqual(self.problems, [])
        self.assertEqual((d["format"], d["mode"]), (trends.FORMAT, "live"))
        self.assertEqual((d["first_day"], d["through"], d["today"]), ("2026-09-21", "2026-11-19", "2026-11-20"))
        self.assertEqual(sorted(d["totals"], key=int), ["7", "14", "30"])
        self.assertEqual(d["read"], {"ioda": True, "radar_outages": True, "radar_anomalies": True,
                                     "netblocks": True, "satcom": False})
        for w in ("7", "14", "30"):
            for part in ("current", "previous"):
                self.assertEqual(set(d["totals"][w][part]), {"episodes", "hours", "standing_hours", "radar_outages",
                                                             "radar_anomalies", "countries_with_outage",
                                                             "countries_standing", "netblocks_posts",
                                                             "netblocks_connectivity", "netblocks_lowest_level_pct"})

    def test_measurement_wide_bursts_are_left_out(self):
        bursts = self.doc["notes"]["ioda_bursts_left_out"]
        self.assertEqual([(b["start"], b["datasource"]) for b in bursts][:2],
                         [("2026-10-15T22:00:00Z", "ping-slash24"), ("2026-10-18T00:00:00Z", "ping-slash24")])
        self.assertEqual(len(bursts), 7)
        self.assertTrue(all(b["countries"] >= trends.BURST_COUNTRIES for b in bursts))
        # On 18 Oct no country is left with a 00:00 active-probing episode from the burst.
        oct18 = sum((c["days"].get("2026-10-18") or {}).get("episodes", 0) for c in self.doc["countries"].values())
        self.assertLess(oct18, 20)

    def test_radar_outage_named_by_network_goes_to_its_country(self):
        # Radar 1752 names AS15796 (Salt, Switzerland) and no location; 1751 is Pakistan, nationwide, cause unknown.
        ch = self.doc["countries"]["CH"]["days"]["2026-11-18"]["radar_outages"]
        self.assertIn("1752", [o["id"] for o in ch])
        pk = self.doc["countries"]["PK"]["days"]["2026-11-18"]["radar_outages"]
        self.assertEqual(pk, [{"id": "1751", "cause": "UNKNOWN", "type": "NATIONWIDE"}])

    def test_each_country_carries_exposure_an_upper_bound_with_its_year(self):
        from blackout import itu
        pk = self.doc["countries"]["PK"]["exposure"]
        row = itu.load()["countries"]["PK"]
        self.assertEqual((pk["share_pct"], pk["year"], pk["population"]), tuple(row))
        self.assertEqual(pk["internet_users_upper"], round(row[0] / 100 * row[2]))
        self.assertIn("never how many it did", self.doc["exposure_basis"])
        self.assertIn("World Development Indicators", self.doc["exposure_source"])
        rows = [r for r in trends.settled_rows(self.doc, NOW) if r["kind"] == "country" and r["country"] == "PK"]
        self.assertTrue(rows)
        self.assertEqual({(r["internet_users_upper"], r["itu_year"]) for r in rows}, {(pk["internet_users_upper"], row[1])})

    def test_window_sums_match_the_days(self):
        c = self.doc["countries"]["NG"]
        days = sorted(d for d in c["days"] if d <= self.doc["through"])
        last7 = [d for d in days if d > "2026-11-12"]
        self.assertEqual(c["windows"]["7"]["current"]["episodes"], sum(c["days"][d].get("episodes", 0) for d in last7))
        self.assertAlmostEqual(c["windows"]["7"]["current"]["hours"],
                               round(sum(c["days"][d].get("hours", 0) for d in last7), 1), places=1)

    def test_standing_bgp_flags_are_marked_and_counted_apart(self):
        # A BGP-only flag set 18 h+ a day for 7+ days in a row is a routing change that never clears.
        d = self.doc
        self.assertEqual(set(d["notes"]["standing"]["countries"]) & {"BM", "PM", "AM", "TJ", "RS", "GI", "GQ", "SC", "CK"},
                         {"BM", "PM", "AM", "TJ", "RS", "GI", "GQ", "SC", "CK"})
        bm = d["countries"]["BM"]
        self.assertEqual(bm["standing"], [{"first": "2026-09-21", "last": "2026-11-20", "days": 61, "hours": 1455.0}])
        self.assertTrue(all(r.get("standing") for r in bm["days"].values()))
        w = bm["windows"]["30"]["current"]
        self.assertEqual((w["hours"], w["standing_hours"], w["days_with_outage"]), (w["hours"], w["hours"], 0))
        # A country with outages that are not standing keeps them counted.
        ng = d["countries"]["NG"]["windows"]["7"]["current"]
        self.assertEqual(ng["standing_hours"], 0.0)
        self.assertGreater(ng["days_with_outage"], 0)
        # World: the standing part summed over countries; a country whose only hours were standing is not counted.
        for w in ("7", "14", "30"):
            for part in ("current", "previous"):
                t = d["totals"][w][part]
                n = int(w)
                dates = d["countries"]["BM"]["days"]
                days = sorted(x for x in dates if x <= d["through"])
                sl = days[-n:] if part == "current" else days[-2 * n:-n]
                exp = round(sum(r.get("hours", 0) for c in d["countries"].values() for x, r in c["days"].items()
                                if x in sl and r.get("standing")), 1)
                self.assertAlmostEqual(t["standing_hours"], exp, places=0)
                self.assertLessEqual(t["standing_hours"], t["hours"])
        self.assertGreaterEqual(d["totals"]["7"]["current"]["countries_standing"], 9)

    def test_standing_runs_rule(self):
        def row(h, sig=("bgp",)):
            return {"hours": h, "hours_by_signal": {s: h for s in sig}}
        dates = [f"2026-11-{i:02d}" for i in range(1, 13)]
        # 6.5 h partial start, 7 full days, a 3 h partial end, then a probing day that is a real outage.
        days = {dates[0]: row(6.5), **{dates[i]: row(24.0) for i in range(1, 8)}, dates[8]: row(3.0),
                dates[10]: row(5.0, ("bgp", "ping-slash24"))}
        marked, runs = trends.standing_runs(days, dates)
        self.assertEqual(marked, set(dates[0:9]))
        self.assertEqual(runs, [{"first": dates[0], "last": dates[8], "days": 9, "hours": 177.5}])
        # Six full days in a row is not standing; nor is a full day seen by active probing too.
        days = {**{dates[i]: row(24.0) for i in range(6)}, dates[6]: row(24.0, ("bgp", "ping-slash24"))}
        self.assertEqual(trends.standing_runs(days, dates), (set(), []))

    def test_a_darknet_only_day_is_no_episode(self):
        # Darknet (merit-nt) alone never makes an outage hour, so it makes no episode either; the same event beside a
        # BGP event is still one episode, not two.
        t = datetime(2026, 11, 10, 6, 0, tzinfo=timezone.utc).timestamp()
        first = datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()
        dark = {"location": "country/AE", "start": t, "duration": 7200, "datasource": "merit-nt", "score": 40.0}
        out = trends.ioda_daily([dark], first, first + 30 * 86400)["AE"]["2026-11-10"]
        self.assertEqual((out["episodes"], out["hours"]), (0, 0.0))
        self.assertEqual(out["hours_by_signal"], {"merit-nt": 2.0})
        bgp = {"location": "country/AE", "start": t + 3600, "duration": 7200, "datasource": "bgp", "score": 90.0}
        both = trends.ioda_daily([dark, bgp], first, first + 30 * 86400)["AE"]["2026-11-10"]
        self.assertEqual((both["episodes"], both["hours"]), (1, 2.0))
        doc = trends.build([dark], [], [], datetime(2026, 11, 20, tzinfo=timezone.utc), [])
        self.assertEqual(doc["countries"]["AE"]["windows"]["7"]["previous"]["episodes"], 0)

    def test_country_table_lists_no_row_of_zeros(self):
        app = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        self.assertIn("const trendShown = (p) => !!(counted(p) || p.episodes || p.radar_outages || p.netblocks_connectivity);", app)
        self.assertIn(".filter(({ w }) => [w.current, w.previous].some(trendShown))", app)
        self.assertIn("had only a Radar traffic anomaly or a standing flag", app)

    def test_trends_tab_is_the_tenth_hash_and_reads_the_series(self):
        page = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
        app = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="tab-trends" aria-controls="panel-trends"', page)
        self.assertIn('id="panel-trends" aria-labelledby="tab-trends"', page)
        self.assertLess(page.index('id="tab-satcom"'), page.index('id="tab-trends"'))
        self.assertLess(page.index('id="tab-trends"'), page.index('id="tab-method"'))
        self.assertIn('getJSON("data/trends.json", true)', app)
        self.assertIn(f'"{trends.FORMAT}"', app)
        for v in trends.WINDOWS:
            self.assertIn(f'name="trend-w" value="{v}"', page)
        # Standing flags are named apart and taken out of the counted hours; exposure is never users affected.
        self.assertIn("p.hours - (p.standing_hours || 0)", app)
        self.assertIn("an upper bound", page)
        self.assertNotIn("users affected", app.replace("never a count of users affected", ""))

    def test_long_tables_open_in_a_ten_row_window(self):
        # Suite rule (20 Nov 2026): a table over 10 rows scrolls in a window about 10 rows tall, with "Show all".
        app = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        css = (ROOT / "site_src" / "style.css").read_text(encoding="utf-8")
        # Since 20 Nov 2026 the hub's tic-fold.js 2.0 draws the window (it was Blackout's own, blackout#24).
        page = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
        fold = (ROOT / "site_src" / "tic-fold.js").read_text(encoding="utf-8")
        fold_css = (ROOT / "site_src" / "tic-fold.css").read_text(encoding="utf-8")
        self.assertIn('h("table", { class: "tbl", "data-tic-fold": "" }', app)
        self.assertIn('<script src="tic-fold.js" defer></script>', page)
        self.assertIn('<link rel="stylesheet" href="tic-fold.css">', page)
        self.assertTrue(fold.startswith("/*! tic-fold.js v2."))
        # 2.4 or later: a wide table in a tab the site shows itself (Routing's countries table) is focusable when the
        # tab is first opened, not only after a resize (axe scrollable-region-focusable).
        minor = int(re.match(r"/\*! tic-fold\.js v2\.(\d+)", fold).group(1))
        self.assertGreaterEqual(minor, 4)
        self.assertIn("sideways() !== !!st.wide", fold)
        self.assertIn('return [10, 10];', fold)
        self.assertIn("overflow-y: auto", fold_css)
        self.assertIn("thead th, .tic-fold-win thead td { position: sticky; top: 0;", fold_css)
        self.assertNotIn("tbl-window", app + css)
        # Card lists (Routing's BGP events and the rest) open in the same window once they pass ten cards.
        lists = re.findall(r'<div id="[^"]+" class="rows"[^>]*>', page)
        self.assertEqual(len(lists), 20)
        self.assertTrue(all("data-tic-fold" in d for d in lists), lists)

    def test_hours_never_exceed_a_day(self):
        for c in self.doc["countries"].values():
            for r in c["days"].values():
                self.assertLessEqual(r.get("hours", 0), 24.0)
                for h in (r.get("hours_by_signal") or {}).values():
                    self.assertLessEqual(h, 24.0)

    def test_overlapping_signals_are_one_episode_and_split_at_midnight(self):
        # Two signals of one outage (shapes as IODA gives them), from 23:00 to 01:30 the next day.
        t = datetime(2026, 11, 10, 23, 0, tzinfo=timezone.utc).timestamp()
        evs = [{"location": "country/TD", "start": t, "duration": 9000, "datasource": "bgp", "score": 100.0},
               {"location": "country/TD", "start": t + 1800, "duration": 3600, "datasource": "ping-slash24",
                "score": 50.0},
               {"location": "country/TD", "start": t, "duration": 9000, "datasource": "gtr", "score": 999.0}]
        first = datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()
        out = trends.ioda_daily(evs, first, first + 30 * 86400)["TD"]
        self.assertEqual(out["2026-11-10"]["episodes"], 1)
        self.assertEqual(out["2026-11-10"]["hours"], 1.0)
        self.assertEqual(out["2026-11-11"]["hours"], 1.5)
        self.assertEqual(out["2026-11-11"]["episodes"], 0)
        self.assertEqual(out["2026-11-10"]["max_score"], 100.0)  # Google traffic (gtr) is not read

    def test_an_event_that_only_follows_a_data_gap_is_left_out(self):
        start, step, now = 1_700_000_000, 600, 1_700_000_000 + 10 * 86400
        ev = {"location": "country/EG", "datasource": "ping-slash24", "start": start, "duration": 10 * 86400}

        def signals(gap, later):
            def fetch(url):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
                lo, hi = int(q["from"][0]), int(q["until"][0])
                vals = []
                for t in range(lo, hi, step):
                    if gap and start - 4 * 86400 <= t < start - 1800:
                        vals.append(None)
                    else:
                        vals.append(later if t >= start else 5600)
                return {"data": [[{"datasource": "ping-slash24", "from": lo, "step": step, "values": vals}]]}
            return fetch

        kept, notes = trends.drop_gap_events([ev], signals(True, 5500), now)
        self.assertEqual(kept, [])
        self.assertEqual([n["country"] for n in notes["ioda_gap_events_left_out"]], ["EG"])
        for gap, later in ((False, 5500), (True, 2000)):   # no gap, or still down
            kept, notes = trends.drop_gap_events([ev], signals(gap, later), now)
            self.assertEqual(kept, [ev])
            self.assertEqual(len(notes["ioda_gap_checked"]), 1)

        def down(url):
            raise OSError("ioda down")
        last = {"notes": trends.drop_gap_events([ev], signals(True, 5500), now)[1]}
        self.assertEqual(trends.drop_gap_events([ev], down, now, last)[0], [])    # a held verdict stands
        kept, notes = trends.drop_gap_events([ev], down, now)
        self.assertEqual((kept, notes["ioda_gap_unchecked"]), ([ev], 1))

    def test_a_failed_source_is_null_never_zero(self):
        def down(url):
            raise OSError("ioda down")
        doc, problems = replay(ioda=down)
        self.assertEqual([p["source"] for p in problems], ["trends:ioda"])
        self.assertFalse(doc["read"]["ioda"])
        self.assertIsNone(doc["totals"]["7"]["current"]["episodes"])
        self.assertIsNotNone(doc["totals"]["7"]["current"]["radar_outages"])
        self.assertEqual(feed.problem_lanes(problems[0]), set())  # never fails the live IODA lane
        self.assertEqual(trends.settled_rows(doc, NOW), [])     # nor writes a false zero to the archive

    def test_a_full_page_is_a_problem(self):
        def full(url):
            body = ioda_fetch(url)
            return {**body, "data": body["data"] * (trends.IODA_LIMIT // len(body["data"]) + 1)}
        doc, problems = replay(ioda=full)
        self.assertIn("full page", problems[0]["error"])
        self.assertFalse(doc["read"]["ioda"])

    def test_ioda_is_read_in_windows_of_28_days_or_less(self):
        # IODA answers HTTP 400 for a window over 28 days without entityCode filters (17 Dec 2026).
        windows = []

        def capped(url):
            if "/signals/" in url:  # the checks on long events read signals; only the event windows are counted here
                return ioda_fetch(url)
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            lo, hi = int(qs["from"][0]), int(qs["until"][0])
            if hi - lo > trends.BURST_BIN_S:   # not the half hours an older event began in
                windows.append((lo, hi))
                # every window reaches back to the same moment, LOOKBACK_DAYS before the first day
                self.assertEqual(lo - int(qs["extendWindow"][0]), windows[0][0] - trends.LOOKBACK_DAYS * 86400)
            if hi - lo > 28 * 86400:
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, None)
            return ioda_fetch(url)
        doc, problems = replay(ioda=capped)
        self.assertEqual([p for p in problems if p["source"] == "trends:ioda"], [])
        self.assertTrue(doc["read"]["ioda"])
        self.assertGreater(len(windows), 1)
        self.assertEqual(windows[0][0], int((trends._midnight(NOW) - timedelta(days=trends.DAYS - 1)).timestamp()))
        self.assertEqual(windows[-1][1], int(NOW.timestamp()))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(windows, windows[1:])))
        # every window answered with the same events, so each event is kept once: same totals as one read
        saved = trends.IODA_CHUNK_DAYS
        trends.IODA_CHUNK_DAYS = trends.DAYS + 1
        try:
            one, _ = replay()
        finally:
            trends.IODA_CHUNK_DAYS = saved
        self.assertEqual(doc["totals"], one["totals"])

    def test_archive_writes_each_settled_day_once(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            # The clock is pinned: which days count as settled moves with the date (the test began failing at
            # 00:00 UTC on 21 Nov 2026, when 2026-11-17 settled).
            now = datetime(2026, 11, 20, 23, 0, tzinfo=timezone.utc)
            n = archive.archive_trends(tmp, self.doc, now)
            rows = archive.read_rows(tmp / archive.TRENDS_FILE)
            self.assertEqual(n, len(rows))
            days = [r["day"] for r in rows if r["kind"] == "day"]
            self.assertEqual((days[0], days[-1]), ("2026-09-21", "2026-11-16"))  # 2026-11-17 is not settled yet
            self.assertEqual(archive.archive_trends(tmp, self.doc, now), 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_published_from_live_runs_only(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            shutil.copytree(ROOT / "doctrine", tmp / "doctrine")
            shutil.copytree(ROOT / "site_src", tmp / "site_src")
            (tmp / "data").mkdir()
            (tmp / "data" / trends.NAME).write_text(trends.dumps(self.doc), encoding="utf-8")
            seed = blackout_cli.build_snapshot()
            (tmp / "data" / "snapshot.json").write_text(json.dumps(seed), encoding="utf-8")
            self.assertNotIn(f"data/{trends.NAME}", blackout_cli.build_site(tmp))
            (tmp / "data" / "snapshot.json").write_text(json.dumps({**seed, "mode": "live"}), encoding="utf-8")
            files = blackout_cli.build_site(tmp)
            self.assertEqual(json.loads(files[f"data/{trends.NAME}"])["through"], "2026-11-19")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestLongEvents(unittest.TestCase):
    """IODA lists an event only when it began within `extendWindow` (default 14 days) before `from`, and cuts it at
    `until`. Shapes as IODA gives them; the events themselves are made up, and each signal is at half its level while
    an event lasts."""
    NOW = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)

    @staticmethod
    def ts(*a):
        return int(datetime(*a, tzinfo=timezone.utc).timestamp())

    def ioda(self, events, fail_bins=False, log=None):
        def fetch(url):
            if "/signals/" in url:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
                lo, hi, sig = int(q["from"][0]), int(q["until"][0]), (url.split("/country/")[1][:2], q["datasource"][0])
                return {"data": [[{"datasource": sig[1], "from": lo, "step": 600, "values": [
                    50 if any((cc, ds) == sig and s <= t < e for cc, ds, s, e in events) else 100
                    for t in range(lo, hi, 600)]}]]}
            q = {k: int(v[0]) for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()
                 if v[0].isdigit()}
            lo, hi, back = q["from"], q["until"], q.get("extendWindow", 14 * 86400)
            if hi - lo == trends.BURST_BIN_S:
                if log is not None:
                    log.append(lo)
                if fail_bins:
                    raise OSError("ioda down")
            return {"data": [{"location": f"country/{cc}", "datasource": ds, "start": s, "score": 10.0,
                              "duration": min(e, hi) - s}
                             for cc, ds, s, e in events if s >= lo - back and s < hi and e > lo]}
        return fetch

    def run_doc(self, events, previous=None, **kw):
        return trends.fetch(self.NOW, ioda_fetch=self.ioda(events, **kw), radar_fetch=radar_fetch,
                            netblocks_posts=[], previous=previous, ioda_pause=(0.0, 0.0))[0]

    def test_an_event_open_for_weeks_keeps_its_hours_in_the_newest_days(self):
        end = self.ts(2026, 12, 30, 6)
        doc = self.run_doc([("MK", "ping-slash24", self.ts(2026, 11, 26, 12), end),
                            ("BM", "bgp", self.ts(2026, 9, 17), end)])
        mk, bm = doc["countries"]["MK"], doc["countries"]["BM"]
        self.assertEqual(mk["windows"]["7"]["current"]["hours"], 168.0)
        self.assertEqual(mk["windows"]["7"]["previous"]["hours"], 168.0)
        self.assertEqual(sum(r["episodes"] for r in mk["days"].values()), 1)
        self.assertEqual(bm["standing"][0]["last"], "2026-12-30")
        self.assertEqual(bm["windows"]["30"]["current"]["standing_hours"], 720.0)

    def test_an_event_older_than_the_look_back_is_in_no_window(self):
        doc = self.run_doc([("PM", "ping-slash24", self.ts(2026, 4, 25), self.ts(2026, 12, 30, 6))])
        self.assertNotIn("PM", doc["countries"])

    def test_an_old_event_from_a_burst_is_left_out(self):
        s, end = self.ts(2026, 10, 18), self.ts(2026, 12, 30, 6)
        burst = [(f"{a}{b}", "ping-slash24", s, s + 1800) for a in "ABCDE" for b in "VWXYZ"]
        events = burst + [("GU", "ping-slash24", s, end), ("BM", "bgp", self.ts(2026, 9, 17), end)]
        doc = self.run_doc(events)
        self.assertNotIn("GU", doc["countries"])
        self.assertIn("BM", doc["countries"])
        self.assertEqual([n["country"] for n in doc["notes"]["ioda_old_burst_events_left_out"]], ["GU"])
        self.assertTrue(trends.settled_rows(doc, self.NOW))
        log = []   # a half hour already read is not read again
        again = self.run_doc(events, previous=lambda: doc, log=log)
        self.assertEqual(log, [])
        self.assertEqual(again["totals"], doc["totals"])

    def test_no_day_is_archived_while_an_old_start_is_unread(self):
        doc = self.run_doc([("BM", "bgp", self.ts(2026, 9, 17), self.ts(2026, 12, 30, 6))], fail_bins=True)
        self.assertEqual(doc["notes"]["ioda_starts_unread"], 1)
        self.assertNotIn("BM", doc["countries"])
        self.assertEqual(trends.settled_rows(doc, self.NOW), [])

    def test_a_corrected_day_is_appended_and_replaces_the_day_in_the_digest(self):
        from blackout import quarters
        end = self.ts(2026, 12, 30, 6)
        tg = ("TG", "bgp", self.ts(2026, 12, 14, 3), self.ts(2026, 12, 14, 5))
        gone = ("AA", "bgp", self.ts(2026, 12, 14, 3), self.ts(2026, 12, 14, 5))
        short = self.run_doc([tg, gone])
        right = self.run_doc([tg, ("MK", "ping-slash24", self.ts(2026, 11, 26, 12), end)])
        tmp = Path(tempfile.mkdtemp())
        try:
            archive.archive_trends(tmp, short, self.NOW)
            path = tmp / archive.TRENDS_FILE
            before = path.read_bytes()
            self.assertEqual(archive.archive_trends(tmp, right, self.NOW), 0)
            self.assertGreater(archive.correct_trends(tmp, right, "2026-12-13", self.NOW), 0)
            self.assertTrue(path.read_bytes().startswith(before))
            self.assertEqual(archive.correct_trends(tmp, right, "2026-12-13", self.NOW), 0)
            q4 = quarters.build(archive.read_rows(path))["quarters"][0]
            hours = {c["cc"]: c["hours"] for c in q4["countries"] if c["hours"]}
            self.assertEqual(hours, {"MK": 14 * 24.0, "TG": 2.0})   # 13 to 26 Dec; the vanished AA is gone
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestIodaRetry(unittest.TestCase):
    def test_timeout_is_tried_again(self):
        calls = []

        def slow_once(url):
            calls.append(url)
            if len(calls) == 1:
                raise TimeoutError("The read operation timed out")
            return ioda_fetch(url)
        doc, problems = replay(ioda=slow_once)
        self.assertEqual(problems, [])
        self.assertTrue(doc["read"]["ioda"])
        self.assertIsNone(doc["ioda_carried"])
        self.assertGreater(len(calls), 1)

    def test_http_error_is_not_retried(self):
        calls = []

        def bad(url):
            calls.append(url)
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, None)
        replay(ioda=bad)
        self.assertEqual(len(calls), 1)

    def test_budget_stops_retries(self):
        calls, now = [], [0.0]

        def slow(url):
            calls.append(url)
            raise TimeoutError("t")
        get = trends.ioda_retrying(slow, pause=(10.0,), budget_s=15.0, sleep=lambda s: now.__setitem__(0, now[0] + s),
                                   clock=lambda: now[0])
        with self.assertRaises(TimeoutError):
            get("u")
        self.assertEqual(len(calls), 2)  # a third try would start at 20 s, past the 15 s budget

    def test_still_failing_keeps_last_good_ioda_rows(self):
        good, _ = replay()

        def down(url):
            raise TimeoutError("The read operation timed out")
        doc, problems = replay(ioda=down, previous=lambda: good)
        self.assertEqual([p["source"] for p in problems], ["trends:ioda"])
        self.assertTrue(doc["read"]["ioda"])
        self.assertEqual(doc["ioda_carried"]["from_generated_at"], good["generated_at"])
        cc = next(c for c, v in good["countries"].items() if any("hours" in r for r in v["days"].values()))
        for day, r in good["countries"][cc]["days"].items():
            if "hours" in r:
                self.assertEqual(doc["countries"][cc]["days"][day]["hours"], r["hours"])
        self.assertEqual(doc["totals"]["7"]["current"]["hours"], good["totals"]["7"]["current"]["hours"])
        self.assertEqual(trends.settled_rows(doc, NOW), [])  # carried days are never archived as read

    def test_no_previous_still_says_not_read(self):
        def down(url):
            raise TimeoutError("t")
        doc, _ = replay(ioda=down, previous=lambda: None)
        self.assertFalse(doc["read"]["ioda"])
        self.assertIsNone(doc["ioda_carried"])
        _, p2 = replay(ioda=down, previous=lambda: (_ for _ in ()).throw(OSError("no copy")))
        self.assertIn("trends:ioda-carry", [p["source"] for p in p2])


if __name__ == "__main__":
    unittest.main()
