"""tools/outage_replay.py: the counting rule of docs/outage-detector-evaluation.md, on made-up signals."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("outage_replay", ROOT / "tools" / "outage_replay.py")
rp = importlib.util.module_from_spec(_spec)
sys.modules["outage_replay"] = rp
_spec.loader.exec_module(rp)

H, DAY = 3600, 86400
D0 = rp.ts("2026-10-20")


def world(drops: list[tuple], calls: list | None = None, fail=()):
    """IODA's answers when `drops` are [(country, signal, start, end, fall %)] and every signal is 1,000 otherwise."""
    def get(url):
        if calls is not None:
            calls.append(url)
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        lo, hi = int(q["from"]), int(q["until"])
        if u.path.endswith("/outages/events"):
            back = lo - int(q["extendWindow"])
            return {"data": [{"location": f"country/{c}", "datasource": ds, "start": s, "duration": min(e, hi) - s,
                              "score": 900.0} for c, ds, s, e, _ in drops if back <= s < hi and e > lo]}
        cc = u.path.rsplit("/", 1)[1]
        if cc in fail:
            raise urllib.error.URLError("refused")

        def level(ds, t):
            return 1000.0 * (1 - max([p for c, d, s, e, p in drops if (c, d) == (cc, ds) and s <= t < e], default=0) / 100)
        return {"data": [[{"entityName": cc, "datasource": ds, "from": lo, "step": 1800,
                           "values": [level(ds, t) for t in range(lo, hi, 1800)]} for ds in ("bgp", "ping-slash24")]]}
    return get


class Replay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def store(self, *a, **k):
        return rp.Store(Path(self.tmp.name), world(*a, **k), pause=0)

    def test_run_times_are_the_schedule(self):
        self.assertEqual([(t - D0) / H for t in rp.run_times(D0 + 2 * H, D0 + 14 * H)], [5.75, 9.75, 13.75])

    def test_an_outage_a_dip_and_the_kept_peak(self):
        s = D0 + 8 * H
        store = self.store([("PY", "bgp", s, s + 4 * H, 60), ("PY", "ping-slash24", s, s + 40 * H, 60),
                            ("SE", "ping-slash24", s, s + 5 * H, 40)])
        eps, notes = rp.replay(store, rp.run_times(D0, D0 + 2 * DAY))
        got = {e["country"]: e for e in eps}
        self.assertEqual(set(got), {"PY", "SE"})
        self.assertEqual(got["PY"]["ind1_run"], D0 + 9 * H + 45 * 60)   # the first run after it began, not later
        self.assertIsNone(got["PY"]["ind4_run"])                        # BGP came back, and the peak was kept
        self.assertIsNone(got["SE"]["ind1_run"])
        self.assertEqual((got["SE"]["start"], notes["unread"]), (s, {}))

    def test_a_run_does_not_see_the_future(self):
        s = D0 + 8 * H
        store = self.store([("PY", "bgp", s, s + 10 * H, 60)])
        self.assertEqual(rp.replay(store, rp.run_times(D0, s))[0], [])
        rows = rp.answers(store, store.events(D0, D0 + DAY), s + H)(f"{rp.ioda.API}/outages/events?from={D0}&until={s + H}")
        self.assertEqual([r["duration"] for r in rows["data"]], [H])

    def test_a_collection_burst_is_no_outage(self):
        s = D0 + 8 * H
        ccs = "AD AG AI AW BB BI BJ BM BN BS BT BZ CF CG CV DJ DM ER FJ GA GD GM".split()
        store = self.store([(c, "bgp", s, s + H, 60) for c in ccs])
        self.assertEqual(rp.replay(store, rp.run_times(D0, D0 + DAY))[0], [])

    def test_a_part_is_read_once_and_kept_on_disk(self):
        s, calls = D0 + 8 * H, []
        drops = [("PY", "bgp", s, s + 4 * H, 60)]
        first = rp.replay(self.store(drops, calls), rp.run_times(D0, D0 + DAY))[0]
        n = len(calls)
        self.assertEqual(n, len(set(calls)))
        self.assertEqual(rp.replay(self.store(drops, calls), rp.run_times(D0, D0 + DAY))[0], first)
        self.assertEqual(len(calls), n)

    def test_a_country_not_read_is_no_miss(self):
        s = D0 + 8 * H
        drops = [("PY", "bgp", s, s + 4 * H, 60)]
        case = {"country": "PY", "at": s + 2 * H}
        self.assertEqual(rp.replay_case(self.store(drops, fail=("PY",)), case), "unread")
        self.assertEqual(rp.replay_case(self.store(drops), case), "outage")
        self.assertEqual(rp.replay_case(self.store(drops), {"country": "BO", "at": s + 2 * H}), "none")
        self.assertEqual(rp.replay_case(self.store(drops), {"country": "PY", "at": s - 3 * H}), "none")

    def test_it_stops_when_ioda_stops_answering(self):
        def refused(url):
            raise urllib.error.URLError("refused")
        store = rp.Store(Path(self.tmp.name), refused, pause=0)
        for i in range(rp.GIVE_UP_AFTER):
            with self.assertRaises(rp.Unread):
                store.signals("PY", D0 + 21 * i * DAY, D0 + 21 * i * DAY + 1)
        with self.assertRaises(SystemExit):
            store.signals("BO", D0, D0 + 1)


class Reports(unittest.TestCase):
    def test_the_reference_sets(self):
        radar = rp.radar_events(rp._jsonl("trends-days.jsonl"))
        self.assertEqual((len(radar), sum(r["type"] == "NATIONWIDE" for r in radar)), (47, 11))

    def test_a_country_report(self):
        def post(i, at, **k):
            return {"id": i, "posted_at": at, "type": "Confirmed", "scope": "connectivity", "countries": ["PY"],
                    "regions": [], "platforms": [], "asns": [], "causes": [], **k}
        got = rp.country_reports([
            post("a", "2026-10-01T00:00:00Z"), post("same", "2026-10-03T00:00:00Z"), post("b", "2026-10-05T00:00:00Z"),
            post("region", "2026-11-01T00:00:00Z", regions=["Itapua"]), post("late", "2026-12-27T00:00:00Z"),
            post("two", "2026-11-03T00:00:00Z", countries=["PY", "BR"]), post("u", "2026-11-05T00:00:00Z", type="Update"),
            post("app", "2026-11-07T00:00:00Z", scope="platform")])
        self.assertEqual([c["id"] for c in got], ["a", "b"])

    def test_the_windows_and_the_counts(self):
        def ep(cc, start, ind1=True):
            return {"country": cc, "start": start, "ind1_run": start if ind1 else None, "ind4_run": None}
        eps = [ep("PY", D0 - 6 * H), ep("SZ", D0 + 30 * H), ep("CI", D0 + H, False), ep("BO", D0 + H)]
        radar = [{"id": c, "country": c, "day": "2026-10-20", "type": "NATIONWIDE", "cause": "WEATHER"}
                 for c in ("PY", "SZ", "CI")]
        post = {"countries": ["BO", "AR"], "scope": "connectivity", "posted_at": "2026-10-20T10:00:00Z"}
        s = rp.summarise(eps, radar, [], [post], [])
        self.assertEqual([r["result"] for r in radar], ["outage", "none", "dip"])
        self.assertEqual((s["radar"]["nationwide"]["recall_pct"], s["radar"]["chance"]["reports"]), (33.3, 12))
        self.assertEqual((s["flags"]["outage"]["reported"], s["flags"]["outage"]["unreported"]), (2, 1))
        self.assertEqual(s["flags"]["dip"]["by_source"]["radar_outage"], 1)
        self.assertIn("| Nationwide | 3 | 1 | 1 | 1 | 0 | 33.3% |", rp.report({"summary": s}))

    def test_the_wilson_interval(self):
        self.assertEqual(rp.wilson(5, 10), (23.7, 76.3))
        self.assertIsNone(rp.wilson(0, 0))


if __name__ == "__main__":
    unittest.main()
