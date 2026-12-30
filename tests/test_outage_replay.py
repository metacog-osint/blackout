"""tools/outage_replay.py: the counting rule of docs/outage-detector-evaluation.md, on made-up signals."""
from __future__ import annotations

import gzip
import importlib.util
import json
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


class SiteSteps(unittest.TestCase):
    """The replay must read what the site reads. The first count read 5-minute points, and on 9 and 19 Dec 2026 that gave a
    BGP fall of 5.1% and 0% where the site had published 24.8% and 19.8%."""

    def test_the_steps_of_every_recorded_answer(self):
        n = 0
        for path in sorted((ROOT / "tests" / "fixtures").glob("ioda_*.json")):
            for answer in json.loads(path.read_text(encoding="utf-8"))["responses"].values():
                asked = answer.get("requestParameters") or {}
                for s in rp.ioda._series(answer):
                    if "values" not in s:
                        continue
                    lo, hi, own = int(asked["from"]), int(asked["until"]), s["nativeStep"]
                    frm = -(-lo // own) * own
                    got = rp.site_steps([{"from": frm, "step": own, "values": [1] * -(-(hi - frm) // own)}], lo, hi,
                                        int(asked["maxPoints"]))[0]
                    self.assertEqual((got["from"], got["step"], len(got["values"])), (s["from"], s["step"], len(s["values"])))
                    n += 1
        self.assertEqual(n, 134)

    def test_a_step_is_the_mean_of_the_points_read_so_far(self):
        s = {"datasource": "bgp", "from": D0, "step": 300, "values": [6, 6, 6, 0, None, 0, 9, 3]}
        lo, hi = D0 - 7 * DAY, D0 + 40 * 60  # the last half hour has been read for 10 minutes
        got = rp.site_steps([s], lo, hi, 600)[0]
        self.assertEqual((got["from"], got["step"], got["values"][:336]), (lo, 1800, [None] * 336))
        self.assertEqual(got["values"][336:], [3.6, 6.0])
        self.assertEqual(rp.site_steps([s], D0 - 13 * DAY, hi, 600)[0]["step"], 3600)

    def test_a_short_fall_is_read_as_the_site_reads_it(self):
        """BGP is down for the last 10 of an event's 30 minutes: the median of its 5-minute points shows no fall, and the
        site's one step, 20 minutes long, shows a quarter."""
        s = D0 + 8 * H + 20 * 60

        def get(url):
            u = urllib.parse.urlparse(url)
            q = dict(urllib.parse.parse_qsl(u.query))
            if u.path.endswith("/outages/events"):
                return {"data": [{"location": "country/SL", "datasource": "ping-slash24", "start": s, "duration": 1800,
                                  "score": 900.0}]}
            lo, hi = int(q["from"]), int(q["until"])
            down = {"bgp": (s + 1200, s + 1800, 50), "ping-slash24": (s, s + 1800, 50)}
            return {"data": [[{"entityName": "SL", "datasource": ds, "from": lo, "step": 300, "values":
                              [1000 - 10 * p * (a <= t < b) for t in range(lo, hi, 300)]} for ds, (a, b, p) in down.items()]]}
        for own_steps, indicator, bgp in ((True, "ind4_run", 0.0), (False, "ind1_run", 25.0)):
            seen: dict = {}
            store = rp.Store(Path(tempfile.mkdtemp(dir=self.tmp.name)), get, pause=0)
            eps, _ = rp.replay(store, [D0 + 9 * H + 45 * 60], own_steps=own_steps, readings=seen)
            self.assertEqual((len(eps), bool(eps[0][indicator]), eps[0]["peak"]["bgp"]), (1, True, bgp))
            self.assertEqual(seen[("SL", D0 + 9 * H + 45 * 60)]["drops"]["bgp"], bgp)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)


class PublishedLog(unittest.TestCase):
    def test_the_readings_in_the_log(self):
        with gzip.open(ROOT / "history" / "log" / "2026" / "12" / "09.jsonl.gz", "rt", encoding="utf-8") as f:
            got = [p for p in rp.published(json.loads(x) for x in f if '"blackout:outage:PY"' in x)]
        self.assertEqual([(p["indicator"], p["drops"].get("bgp"), p["drops"]["ping-slash24"]) for p in got[:3]],
                         [("BO-IND-4", 1.1, 49.6), ("BO-IND-1", 24.8, 70.9), ("BO-IND-4", 2.6, 59.7)])

    def test_an_edit_gives_only_what_changed(self):
        def row(change, at, key, **p):
            return {"lane": "ioda-gatech", "subject_id": "blackout:outage:IL", "id": "x", "change": change, "at": at,
                    key: {"properties": p} if key == "item" else p}
        rows = [row("new", "2026-12-09T01:45:00Z", "item", indicator_id="BO-IND-4", data_as_of="2026-12-07T21:00:00Z",
                    summary="Israel (IL): darknet down 80.6% (BGP no drop, active probing -1.5%, darknet -80.6%) over 28 h."),
                row("edited", "2026-12-09T05:45:00Z", "fields", coverage_fraction=1.0),
                row("edited", "2026-12-09T09:45:00Z", "fields", event_start="2026-12-08T09:46:00Z",
                    summary="Israel (IL): darknet down 79.4% (BGP no drop, darknet -79.4%) over 24 h."),
                row("ended", "2026-12-09T13:45:00Z", "item", summary="Israel (IL): (BGP no drop) over 24 h.")]
        got = rp.published(rows)
        self.assertEqual([(p["indicator"], rp.ioda._iso(p["start"]), p["drops"]) for p in got],
                         [("BO-IND-4", "2026-12-07T21:00:00Z", {"bgp": 0.0, "ping-slash24": 1.5, "merit-nt": 80.6}),
                          ("BO-IND-4", "2026-12-08T09:46:00Z", {"bgp": 0.0, "merit-nt": 79.4})])

    def test_the_comparison(self):
        run = D0 + 9 * H + 45 * 60

        def pub(cc, at=run + 50, start=D0 + 8 * H, bgp=20.0):
            return {"country": cc, "at": at, "start": start, "indicator": "BO-IND-1", "drops": {"bgp": bgp, "ping-slash24": 40.0}}
        read = {(cc, run): {"start": D0 + 8 * H, "end": run, "indicator": ind, "burst": False,
                            "drops": {"bgp": bgp, "ping-slash24": 40.6, "merit-nt": None}}
                for cc, ind, bgp in (("PY", "BO-IND-1", 20.0), ("SL", "BO-IND-4", 0.0))}
        got = rp.against_published([pub("PY"), pub("SL"), pub("BO"), pub("PY", at=run + H), pub("PY", start=D0),
                                    pub("PY", at=D0 - DAY)], read, [run, run + 4 * H])
        self.assertEqual({k: got[k] for k in ("published", "off_schedule", "not_in_replay", "compared", "same_indicator")},
                         {"published": 5, "off_schedule": 1, "not_in_replay": 2, "compared": 2, "same_indicator": 1})
        self.assertEqual(got["within_1_point"], {"bgp": [1, 2], "ping-slash24": [2, 2], "merit-nt": [0, 0]})
        self.assertEqual([r["country"] for r in got["rows"]], ["SL"])


    def test_a_half_hour_that_had_not_come_in(self):
        """Down 5% for two half hours and 45% for three: the median is 45%, and 25% before the newest half hour is in."""
        s = D0 + 8 * H
        with tempfile.TemporaryDirectory() as tmp:
            store = rp.Store(Path(tmp), world([("PY", "bgp", s, s + H, 5), ("PY", "bgp", s + H, s + 3 * H, 45)]), pause=0)
            self.assertEqual(rp.without_newest(store, "PY", s, s + 5 * H // 2), {"bgp": 25.0, "ping-slash24": 0.0})
            said: list = []
            rp.trace(store, "PY", "2026-10-20", "2026-10-20", log=said.append)
        self.assertIn("event BGP, 2026-10-20T08:00:00Z to 2026-10-20T09:00:00Z", said)
        self.assertIn("run 2026-10-20T09:45:00Z: BO-IND-1 from 2026-10-20T08:00:00Z, BGP 25.0, active probing 0.0, "
                      "darknet None. 1 countries with events, 1 measured", said)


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
        for r in radar:
            r.update(listed=["bgp"] if r["country"] == "PY" else [], deepest={"bgp": [41.5, "2026-10-20T09:00:00Z"]})
        for e, ds, by in zip(eps, ("bgp", "bgp", "ping-slash24", "merit-nt"), (["netblocks"], [], [], [])):
            e.update(peak={ds: 60.0}, reported_by=by)
        eps[3]["ind1_run"] = None
        text = rp.report({"summary": s, "radar": radar, "episodes": eps})
        self.assertIn("| Dips in active probing | 1 | 1 | 0.1 | 0 | 1 |\n| Dips in the darknet alone | 1 | 1 |", text)
        self.assertIn("| Nationwide | 3 | 1 | 1 | 1 | 0 | 33.3% |", text)
        self.assertIn("| Paraguay | 2026-10-20 | Weather | an outage | BGP | 41.5% | not read |", text)
        self.assertIn("| Eswatini | 2026-10-20 | Weather | nothing | no signal | 41.5% | not read |", text)

    def test_the_largest_fall_in_a_half_hour(self):
        lo = D0 + 8 * H
        with tempfile.TemporaryDirectory() as tmp:
            store = rp.Store(Path(tmp), world([("PK", "bgp", lo + H, lo + 2 * H, 30)]), pause=0)
            want = {"bgp": [30.0, "2026-10-20T09:00:00Z"], "ping-slash24": [0.0, "2026-10-20T08:00:00Z"]}
            self.assertEqual(rp.deepest(store, "PK", lo, lo + 6 * H, {}), want)
            hour = {"bin": lo + H, "end": lo + 2 * H, "countries": ["PK", "IR"]}
            self.assertEqual(rp.deepest(store, "PK", lo, lo + 6 * H, {(lo + H, "ping-slash24"): hour}), want)
            self.assertEqual(rp.deepest(store, "PK", lo, lo + 6 * H, {(lo + H, "bgp"): {**hour, "countries": ["IR"]}}), want)
            self.assertEqual(rp.deepest(store, "PK", lo, lo + 6 * H, {(lo + H, "bgp"): hour})["bgp"][0], 0.0)
            events = store.events(lo - DAY, lo + DAY)
            self.assertEqual(rp.listed(rp.no_bursts(events), "PK", lo, lo + 6 * H), ["bgp"])
            self.assertEqual(rp.listed(events, "PK", lo + 2 * H, lo + 6 * H), [])
            burst = [{**events[0], "location": f"country/A{i}"} for i in range(20)]
            self.assertEqual(rp.no_bursts(events + burst), [])

    def test_the_file_keeps_one_row_on_a_line(self):
        doc = {"a": 1, "rows": [{"x": [1, 2]}, {"x": "é"}], "none": []}
        self.assertEqual(json.loads(rp.dump(doc)), doc)
        self.assertEqual(rp.dump(doc).count("\n"), 8)

    def test_the_wilson_interval(self):
        self.assertEqual(rp.wilson(5, 10), (23.7, 76.3))
        self.assertIsNone(rp.wilson(0, 0))


class Document(unittest.TestCase):
    """The document, the page and the method text say what docs/outage-detector-evaluation.json holds."""
    DOC = json.loads((ROOT / "docs" / "outage-detector-evaluation.json").read_text(encoding="utf-8"))
    # The starts Cloudflare Radar gives (tests/fixtures/trends/radar_outages.json.gz and history/log).
    RADAR_STARTS = {"SZ": "2026-09-29T11:00:00Z", "NA": "2026-10-14T23:30:00Z", "GU": "2026-10-17T17:00:00Z",
                    "GY": "2026-10-30T12:00:00Z", "AW": "2026-11-05T18:00:00Z", "CI": "2026-11-23T15:30:00Z",
                    "PF": "2026-12-03T20:15:00Z", "PY": "2026-12-09T00:45:00Z"}

    def test_the_tables_are_the_stored_count(self):
        text = (ROOT / "docs" / "outage-detector-evaluation.md").read_text(encoding="utf-8")
        self.assertIn(rp.report(self.DOC), text)

    def test_the_summary_follows_from_the_rows(self):
        d, s = self.DOC, self.DOC["summary"]
        for r in d["radar"]:
            self.assertEqual(r["result"], rp.verdict(d["episodes"], r["country"], *rp.radar_window(rp.ts(r["day"]))))
        inside = [e for e in d["episodes"] if rp.ts(rp.FIRST) <= e["start"] < rp.ts(rp.LAST)]
        got = {"nationwide": rp.tally([r for r in d["radar"] if r["type"] == "NATIONWIDE"]), "all": rp.tally(d["netblocks"]),
               "outage": rp.flagged([e for e in inside if e["ind1_run"]]),
               "dip": rp.flagged([e for e in inside if not e["ind1_run"]])}
        self.assertEqual(json.loads(json.dumps(got)), {"nationwide": s["radar"]["nationwide"], "all": s["netblocks"]["all"],
                                                       "outage": s["flags"]["outage"], "dip": s["flags"]["dip"]})
        self.assertEqual((d["failed_parts"], d["notes"]["unread"], d["read_in"]), ({}, {}, "the site's steps"))

    def test_every_page_gives_the_stored_figures(self):
        s = self.DOC["summary"]
        n, nb, f = s["radar"]["nationwide"], s["netblocks"]["all"], s["flags"]["outage"]
        exams, power = s["netblocks"]["by_cause"]["exams"], s["netblocks"]["by_cause"]["power"]
        said = [f"Cloudflare Radar reported {n['reports']} nationwide outages in that time. The rule showed {n['outage']} of them as "
                f"an outage, {n['dip']} only as a dip in one signal, and {n['none']} not at all.",
                f"NetBlocks posted {nb['reports']} reports on whole countries since April 2023, and the rule showed {nb['outage']} "
                "of them as an outage.",
                f"It showed {exams['outage']} of the {exams['reports']} reports of shutdowns for exams, and {power['outage']} of "
                f"the {power['reports']} that name a power failure.",
                f"The rule showed {f['episodes']} outages in the period, about {round(f['per_week'])} a week, and no source in this "
                f"count had reported {f['unreported']} of them."]
        for name in ("docs/outage-detector-evaluation.md", "site_src/index.html", "doctrine/method.md"):
            text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            for sentence in said:
                self.assertIn(sentence, text, name)

    def test_the_outages_shown_began_when_radar_says(self):
        shown = {r["country"]: r["day"] for r in self.DOC["radar"] if r["type"] == "NATIONWIDE" and r["result"] != "none"}
        self.assertEqual(set(shown), set(self.RADAR_STARTS))
        for cc, start in self.RADAR_STARTS.items():
            t = rp.post_ts(start)
            self.assertLessEqual(min(abs(e["start"] - t) for e in self.DOC["episodes"] if e["country"] == cc), 15 * 60, cc)

    def test_the_method_tab_and_the_readme_link_the_document(self):
        for name in ("site_src/index.html", "README.md", "doctrine/method.md"):
            self.assertIn("docs/outage-detector-evaluation.md", (ROOT / name).read_text(encoding="utf-8"), name)
        page = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-keys="accuracy" data-tab="method"', page)
        self.assertIn('href="#method/accuracy"', page)


if __name__ == "__main__":
    unittest.main()
