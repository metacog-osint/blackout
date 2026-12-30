"""Offline tests for Blackout (IODA, OONI, submarine cable corridors, doctrine registers, contract v2 feed).

The live-collector tests replay real API responses (tests/fixtures/ioda_live_2026-11-12.json, recorded from IODA v2
on 12 Nov 2026; the OONI counts below are the live aggregation for Iran, 10-11 Nov 2026), so a change in how the
code reads the APIs shows up here rather than on the site. The provider watch replays IODA ASN responses
(ioda_asn_*.json) and provider status feeds (fixtures/status/, listed with their URLs in MANIFEST.json)."""
from __future__ import annotations

import gzip
import importlib.util
import io
import json
import re
import contextlib
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import acknowledged, asn_watch, bgp, blackmarble, bluesky, cables, citizenlab, eia, faa, feed, gdelt, iaea, ioda, odin, ooni, radar, status_feeds, stop, trends  # noqa: E402
from tic_doctrine import contract, registers  # noqa: E402

_spec = importlib.util.spec_from_file_location("blackout_cli", ROOT / "tools" / "blackout.py")
blackout_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(blackout_cli)

FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "ioda_live_2026-11-12.json").read_text(encoding="utf-8"))


def fixture_fetch(url: str) -> dict:
    """Serve the recorded IODA responses by endpoint (events, or signals per country and datasource). A signals read
    with no datasource gets every recorded series of the country in one list, the shape IODA answers it with
    (checked live 16 Dec 2026: data[0] held all nine datasources' series)."""
    u = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(u.query))
    if u.path.endswith("/outages/events"):
        return FIXTURE["responses"]["events"]
    cc = u.path.rsplit('/', 1)[-1]
    if "datasource" in q:
        return FIXTURE["responses"][f"signals/{cc}/{q['datasource']}"]
    return {"data": [[s for k, v in FIXTURE["responses"].items() if k.startswith(f"signals/{cc}/")
                      for s in v["data"][0]]]}


def lint_errors(fc: dict) -> dict:
    regs = registers.ids(ROOT / "doctrine")
    out = {}
    for feat in fc["features"]:
        errs = [m for _, sev, m in contract.check(feat, regs) if sev == "error"]
        if errs:
            out[feat["properties"].get("id")] = errs
    return out


def outage(cc: str, start: str, bgp=None, probing=None, darknet=None, minutes=120, **extra) -> dict:
    return {"country": cc, "start_time": start, "duration_minutes": minutes, "bgp_drop_pct": bgp,
            "probing_drop_pct": probing, "darknet_drop_pct": darknet, **extra}


ZNPP_LAST = '{"number": 370, "date": "2026-11-28", "state": "single", "quotes": ["one line"]}'

class _FakeResp:
    def __init__(self, body: dict):
        self._buf = io.BytesIO(json.dumps(body).encode("utf-8"))

    def read(self, _n: int = -1) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestDoctrineAndBuild(unittest.TestCase):
    def test_the_method_page_and_the_site_footer_name_the_feed_method_version(self):
        method = (ROOT / "doctrine" / "method.md").read_text(encoding="utf-8")
        self.assertEqual(method.splitlines()[0], f"# Blackout Method (`{feed.METHOD}`)")
        page = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
        self.assertIn(f"<code>{feed.METHOD}</code>", page)

    def test_doctrine_registers_pass(self):
        self.assertEqual(registers.check(ROOT / "doctrine"), [])

    def test_registry_keeps_unbuilt_programs_planned(self):
        reg = json.loads((ROOT / "doctrine" / "kit" / "vocab" / "programs.json").read_text(encoding="utf-8"))
        progs = {p["id"]: p for p in reg["programs"]}
        # Wake went live in kit 0.5.x; Fieldcast is still unbuilt (kit 0.5.12, 18 Nov 2026).
        self.assertEqual(progs["wake"]["status"], "live")
        self.assertEqual(progs["fieldcast"]["status"], "planned")
        # Live since 12 Nov 2026 (kit 0.4.3), publishing real data at its own address.
        bo = progs["blackout"]
        self.assertEqual(bo["status"], "live")
        self.assertNotIn("status_note", bo)
        self.assertEqual(bo["feed"], "https://blackout.theintelligence.company/data/feed.geojson")
        self.assertNotIn("TeleGeography)", bo["terms"])  # no TeleGeography data is ingested, so no licence is claimed
        # Kit 0.4.4 (13 Nov 2026): Radar is owned, not planned, and all eleven status feeds are named. Kit 0.4.5
        # (13 Nov 2026): the routing, power and context lanes are owned, and nothing is left planned.
        owns = " | ".join(bo["owns"])
        planned = [o for o in bo["owns"] if o.startswith("planned:")]
        self.assertEqual(planned, [])
        self.assertIn("Cloudflare Radar", owns)
        for lane in ("BGP origin hijacks and route leaks", "Zaporizhzhya NPP", "ODIN", "EIA-930", "NASA Black Marble",
                     "STOP", "Citizen Lab"):
            self.assertIn(lane, owns)
        for name in ("AWS", "Google Cloud", "Google Workspace", "Azure", "Microsoft 365", "Apple",
                     "Cloudflare", "Akamai", "Slack", "Zoom", "Starlink", "GitHub"):
            self.assertIn(name, owns)
        # Kit 0.5.12 (18 Nov 2026): the FAA's ground stops and the public-report lanes are owned.
        for lane in ("Air Traffic Control System Command Center", "Bluesky post counts", "GDELT headline counts",
                     "NetBlocks' reports", "daily outage series",  # kit 0.6.5
                     "Viasat MSS"):  # kit 0.6.7
            self.assertIn(lane, owns)

    def test_snapshot_carries_its_own_licence_and_the_ooni_sharealike_statement(self):
        """snapshot.json holds OONI-derived counts and rates (CC BY-NC-SA 4.0), so the file itself names the licence,
        the attribution and the terms those figures are shared under, not only the page footer and the feed."""
        snap = blackout_cli.build_snapshot()
        self.assertEqual((snap["licence"], snap["attribution"]), (feed.LICENCE, feed.ATTRIBUTION))
        self.assertIn("OONI", snap["attribution"])
        for part in ("censorship rows", "ooni_window", "Attribution-NonCommercial-ShareAlike 4.0",
                     "https://creativecommons.org/licenses/by-nc-sa/4.0/"):
            self.assertIn(part, snap["ooni_derived"])

    def test_licence_claims_match_the_sources(self):
        # OONI data is CC BY-NC-SA 4.0 (github.com/ooni/license, data/LICENSE.md, read 12 Nov 2026); IODA states
        # no data licence. Nothing Blackout publishes may claim CC BY 4.0 for either.
        reg = json.loads((ROOT / "doctrine" / "kit" / "vocab" / "programs.json").read_text(encoding="utf-8"))
        terms = {p["id"]: p for p in reg["programs"]}["blackout"]["terms"]
        fc = feed.build_feed(blackout_cli.build_snapshot())
        # The registry's terms word for word; kit 0.4.4 (13 Nov 2026) put the Radar clause there, so Blackout
        # appends nothing and the clause appears once. Kit 0.4.5 appended each newer source's licence exactly as
        # doctrine/sources.json states it.
        self.assertEqual(fc["licence"], terms)
        self.assertIn("; Cloudflare Radar data CC BY-NC 4.0;", terms)
        self.assertEqual(fc["licence"].count("Cloudflare Radar"), 1)
        sources = {s["id"]: s for s in json.loads((ROOT / "doctrine" / "sources.json").read_text(encoding="utf-8"))["sources"]}
        for sid in ("iaea-ukraine-updates", "accessnow-stop", "citizenlab-test-lists", "odin-ornl",
                    "census-gazetteer-counties", "nasa-black-marble", "eia-930", "ornl-eaglei-history",
                    "faa-atcscc", "github-status", "bluesky-search", "gdelt-gkg",  # kit 0.5.12
                    "netblocks-bluesky",  # kit 0.6.5
                    "viasat-mss-status"):  # kit 0.6.7
            self.assertIn(sources[sid]["licence"], terms, sid)
        for name in ("IAEA", "Access Now", "Citizen Lab", "ODIN", "NASA Black Marble",
                     "Source: U.S. Energy Information Administration", "EAGLE-I"):
            self.assertIn(name, fc["attribution"])
        self.assertIn("CC BY-NC-SA 4.0", fc["attribution"])
        self.assertIn("CC BY-NC-SA 4.0", feed.SRC_OONI["licence"])
        self.assertIn("no data licence", feed.SRC_IODA["licence"].lower())
        self.assertEqual(sources["ioda-gatech"]["licence"], feed.SRC_IODA["licence"])
        texts = {
            "feed": json.dumps(fc),
            "doctrine/sources.json": (ROOT / "doctrine" / "sources.json").read_text(encoding="utf-8"),
            "site_src/index.html": (ROOT / "site_src" / "index.html").read_text(encoding="utf-8"),
        }
        # EAGLE-I's history really is CC BY 4.0 (its figshare record, read 13 Nov 2026; kit 0.4.7), and so is the World
        # Bank's copy of ITU's internet-use series (14 Nov 2026). Their own licence texts are the only places the words
        # may appear.
        # GFZ's Kp index is CC BY 4.0 as well (blackout/space_weather.py).
        # GCAT's satellite catalogue is CC BY 4.0 too: the GEO fleet map's owner codes (blackout/geo_fleet.py).
        from blackout import eaglei, geo_fleet, itu, space_weather
        for name, text in texts.items():
            self.assertNotIn("CC BY 4.0", text.replace(eaglei.LICENCE, "").replace(itu.LICENCE, "")
                             .replace(geo_fleet.GCAT_CREDIT, "").replace(space_weather.CREDIT, ""), name)

    def test_iodas_copyright_notice_is_quoted_exactly(self):
        # The notice as IODA's own answers of 30 Dec 2026 carry it, and the same sentences wherever Blackout names it.
        answers = sorted((ROOT / "tests" / "fixtures" / "long_probing").glob("*.json.gz"))
        self.assertTrue(answers)
        for p in answers:
            self.assertEqual(json.loads(gzip.decompress(p.read_bytes()))["copyright"], ioda.NOTICE, p.name)
        fc = feed.build_feed(blackout_cli.build_snapshot())
        page = " ".join((ROOT / "site_src" / "index.html").read_text(encoding="utf-8").split())
        series = trends.build(None, None, None, datetime(2026, 12, 30, tzinfo=timezone.utc))
        for name, text in {"feed": fc["attribution"], "page": page, "sources.json": feed.SRC_IODA["licence"]}.items():
            self.assertIn(ioda.LICENCE, text, name)
        self.assertIn(ioda.LICENCE.rstrip("."), series["sources"][0])
        self.assertIn(ioda.NOTICE, " ".join((ROOT / "NOTICE").read_text(encoding="utf-8").split()))

    def test_seed_corridor_needs_drops_within_two_hours(self):
        snap = blackout_cli.build_snapshot()
        self.assertEqual(snap["mode"], "seed")
        self.assertEqual(snap["tips"], [])
        self.assertEqual(len(snap["corridor_alerts"]), 1)
        ca = snap["corridor_alerts"][0]
        self.assertEqual(ca["corridor_id"], "red-sea-bab-el-mandeb")
        # Sudan's seed drop starts three hours before Yemen's and Djibouti's, so it is not concurrent (BO-IND-2).
        self.assertEqual(set(ca["countries"]), {"YE", "DJ"})

    def test_seed_feed_is_marked_test_and_lints(self):
        fc = feed.build_feed(blackout_cli.build_snapshot())
        self.assertEqual(fc["mode"], "seed")
        self.assertGreaterEqual(len(fc["features"]), 5)
        self.assertEqual({f["properties"]["status"] for f in fc["features"]}, {"test"})
        self.assertEqual(lint_errors(fc), {})
        for f in fc["features"]:
            self.assertFalse(any(s.get("source_type") == "suite_program" for s in f["properties"]["sources"]))

    def test_site_build_and_check_all(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            shutil.copytree(ROOT / "doctrine", tmp / "doctrine")
            shutil.copytree(ROOT / "site_src", tmp / "site_src")
            files = blackout_cli.build_site(tmp)
            self.assertIn("data/feed.geojson", files)
            self.assertIn("index.html", files)
            self.assertIn("tic-time.js", files)
            self.assertIn("tic-swx.js", files)
            self.assertIn("tic-swx.css", files)
            self.assertEqual(blackout_cli.check_all(tmp), [])
            # The map's own files: Natural Earth land for every country, shapes only for the countries drawn, the
            # method register, the house bar and vendored MapLibre with its licence (page rebuilt 12 Nov 2026).
            for name in ("data/world.geojson", "data/countries.geojson", "data/method.json", "tic-nav.js", "tic-nav.css",
                         "tic-related.js", "tic-related.css", "tic-fold.js", "tic-fold.css",
                         "map.js", "vendor/maplibre-gl/maplibre-gl.mjs", "vendor/maplibre-gl/maplibre-gl-worker.mjs",
                         "vendor/maplibre-gl/maplibre-gl.css", "vendor/maplibre-gl/LICENSE.txt"):
                self.assertIn(name, files)
            world = json.loads(files["data/world.geojson"])
            self.assertGreater(len(world["features"]), 200)
            self.assertIn("public domain", world["source"])
            snap = json.loads(files["data/snapshot.json"])
            drawn = {f["properties"]["cc"] for f in json.loads(files["data/countries.geojson"])["features"]}
            self.assertEqual(drawn, blackout_cli.map_countries(snap) & {c["cc"] for c in json.loads(
                (ROOT / "doctrine" / "kit" / "geo" / "countries.json").read_text(encoding="utf-8"))["countries"]})
            method = json.loads(files["data/method.json"])
            n_ind = len(json.loads((ROOT / "doctrine" / "indicators.json").read_text(encoding="utf-8"))["indicators"])
            self.assertEqual([i["id"] for i in method["indicators"]], [f"BO-IND-{n}" for n in range(1, n_ind + 1)])
            self.assertIn("Redistribution and use in source and binary forms", files["vendor/maplibre-gl/LICENSE.txt"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_page_keeps_the_csp_and_credits(self):
        """No inline styles or scripts, no CDN, CSP no wider than COP's (OpenFreeMap tiles and MapLibre's worker),
        the six tabs wired to their panels, and the map's credits on the page."""
        src = ROOT / "site_src"
        page = (src / "index.html").read_text(encoding="utf-8")
        self.assertNotRegex(page, r"\sstyle=")
        self.assertNotRegex(page, r"<script(?![^>]*\ssrc=)[^>]*>")
        # The one script from another host is the page view counter (tests/test_page_counter.py).
        self.assertEqual(re.findall(r"<(?:script|link)(?! rel=\"canonical\")[^>]+(?:src|href)=\"(https?://[^\"]+)", page),
                         ["https://static.cloudflareinsights.com/beacon.min.js"])
        for js in ("app.js", "map.js"):
            text = (src / js).read_text(encoding="utf-8")
            self.assertNotIn("innerHTML", text, js)
            self.assertNotRegex(text, r"import [^;]+ from \"https?://", js)
        csp = next(line for line in (src / "_headers").read_text(encoding="utf-8").splitlines()
                   if "Content-Security-Policy" in line)
        self.assertNotIn("unsafe-inline", csp)
        # OpenFreeMap tiles for the map; COP's health check for the house bar's freshness dots (tic-nav v2.0);
        # Cloudflare Web Analytics for the page view counter
        self.assertEqual(sorted(set(re.findall(r"https://[^\s;]+", csp))),
                         ["https://cloudflareinsights.com", "https://cop.theintelligence.company",
                          "https://noisefloor.theintelligence.company", "https://static.cloudflareinsights.com",
                          "https://tiles.openfreemap.org"])
        self.assertIn('data-health="on"', page)
        # "Elsewhere today" (tic-related.js from the hub): a hidden card the module fills from COP's index
        self.assertIn('<section class="card" id="tic-related" hidden></section>', page)
        self.assertIn('<script src="tic-related.js" defer></script>', page)
        self.assertIn("worker-src 'self' blob:", csp)
        for tab in ("overview", "outages", "censorship", "power", "routing", "cables", "providers", "satcom", "trends",
                    "method"):
            self.assertIn(f'id="tab-{tab}" aria-controls="panel-{tab}"', page)
            self.assertIn(f'id="panel-{tab}" aria-labelledby="tab-{tab}"', page)
        for credit in ("OpenFreeMap", "&copy; OpenMapTiles", "&copy; OpenStreetMap contributors", "Natural Earth"):
            self.assertIn(credit, page)
        self.assertTrue((src / "vendor" / "maplibre-gl" / "LICENSE.txt").exists())


class TestBannerDataNotes(unittest.TestCase):
    def test_the_page_skips_the_same_data_notes_as_the_feed(self):
        # 25 Nov 2026: one FAA "NO Advisory" note, which feed.problem_lanes places on no lane, raised the page's red
        # "Incomplete collection ... missing data is left out" banner although nothing was left out.
        page = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        block = page.split("const DATA_NOTES = [", 1)[1].split("];", 1)[0]
        pairs = re.findall(r'\["([^"]*)", "([^"]*)"\]', block)
        self.assertEqual(pairs, [(s, t) for s, t in feed.DATA_NOTES])
        for s, t in feed.DATA_NOTES:
            self.assertEqual(feed.problem_lanes({"source": s, "error": f"x: {t} y"}), set())
        self.assertIn("filter((p) => !isDataNote(p))", page)


class TestIoda(unittest.TestCase):
    def test_live_ioda_replay_measures_real_drops(self):
        out, stats = ioda.fetch_ioda_live(fetch=fixture_fetch, now=FIXTURE["now"])
        self.assertEqual((stats["countries_checked"], stats["incidents_measured"]), (3, 4))
        self.assertEqual(stats["problems"], [])
        by = {o["country"]: o for o in out}
        # Seychelles' darknet "48% drop" was 0.29 -> 0.15 sources a bin: under the floor, so SC is not kept at all.
        # Venezuela's two BGP events, 8 hours apart, are two incidents: 6.2% over 75 min and 19.6% over 710 min, both
        # under the 20% line (one span from the first start to the read measured 20.4%).
        self.assertEqual(set(by), {"TN"})
        self.assertEqual(len({o["id"] for o in out}), len(out))

        tn = by["TN"]  # active probing fell 38% for 65 min while BGP moved 8.6%
        self.assertEqual(tn["country_name"], "Tunisia")
        self.assertEqual((tn["bgp_drop_pct"], tn["probing_drop_pct"], tn["darknet_drop_pct"]), (8.6, 38.0, 7.3))
        self.assertEqual(tn["start_time"], "2026-11-12T00:25:00Z")
        self.assertEqual(tn["duration_minutes"], 65)
        self.assertEqual(tn["indicator_id"], "BO-IND-1")
        self.assertEqual(tn["ioda_score"], 558.4)


        # IODA's score is a magnitude, never shown as a percentage drop.
        self.assertTrue(all(o["drop_pct"] < 60 for o in out))

    def test_signal_drop_uses_seven_day_median_and_skips_gaps(self):
        start = 1_000_000_000
        step = 3600
        t0 = start - 7 * 86400
        values = [100.0] * (7 * 24) + [None, 50.0, 50.0, 50.0]
        m = ioda.signal_drop({"from": t0, "step": step, "values": values}, start, start + 4 * step)
        self.assertEqual(m["drop_pct"], 50.0)
        self.assertEqual(m["points"], 3)
        self.assertEqual(m["expected"], 4)  # one of the window's four steps had no value: coverage 0.75
        self.assertIsNone(m["zscore"])  # flat baseline: no spread, so no z-score rather than an invented one
        self.assertIsNone(ioda.signal_drop({"from": start, "step": step, "values": [50.0] * 4}, start, start + 4 * step))

    def test_incidents_keep_a_fresh_event_apart_from_a_standing_one(self):
        """The event patterns IODA listed on 9 Dec 2026 (offsets in seconds before the read, datasource, seconds)."""
        def evs(*rows):
            return [{"start": -ago, "end": -ago + dur, "datasource": ds, "score": 1.0} for ago, ds, dur in rows]
        # French Polynesia: active probing down for 5.9 days, then a BGP event 4.6 h before the read.
        pf = ioda.incidents(evs((510480, "ping-slash24", 510480), (16560, "bgp", 14100)))
        self.assertEqual([(g["start"], sorted(g["datasources"])) for g in pf],
                         [(-510480, ["ping-slash24"]), (-16560, ["bgp"])])
        # Paraguay: probing and BGP fell half an hour apart (one incident); a 40-minute BGP event 2.6 h after the
        # first BGP event ended is another.
        py = ioda.incidents(evs((64080, "ping-slash24", 64080), (62280, "bgp", 32100), (20880, "bgp", 2400)))
        self.assertEqual([(g["start"], g["end"], sorted(g["datasources"])) for g in py],
                         [(-64080, 0, ["bgp", "ping-slash24"]), (-20880, -18480, ["bgp"])])
        # Mali: one BGP fall reported as three events 40 minutes apart is one incident.
        ml = ioda.incidents(evs((354960, "bgp", 270600), (81720, "bgp", 55500), (23760, "bgp", 20100)))
        self.assertEqual([(g["start"], g["end"]) for g in ml], [(-354960, -3660)])

    def test_a_fresh_outage_inside_a_standing_event_is_measured_over_its_own_hours(self):
        # 7 Dec 2026 review: every event of a country was merged into one span. Iraq with a darknet event open for
        # 14 days and a 3-hour BGP and probing fall to 30% of normal came out BO-IND-4, "BGP no drop".
        now = 1_797_000_000 - 1_797_000_000 % 1800
        dark0, cut0 = now - 14 * 86400, now - 3 * 3600

        def ev(ds, start, dur, score):  # the fields of a recorded /outages/events row that the collector reads
            return {"location": "country/IQ", "start": start, "duration": dur, "datasource": ds, "score": score,
                    "location_name": "Iraq"}

        standing = ev("merit-nt", dark0, now - dark0, 90000.0)
        fresh = [ev("bgp", cut0, 3 * 3600, 800.0), ev("ping-slash24", cut0 + 600, 3 * 3600 - 600, 900.0)]

        def fetcher(events):
            def fetch(url):
                u = urllib.parse.urlparse(url)
                q = dict(urllib.parse.parse_qsl(u.query))
                if u.path.endswith("/outages/events"):
                    return {"data": events}
                self.assertNotIn("datasource", q)  # one read carries every signal
                t0 = int(q["from"]) - int(q["from"]) % 1800

                def val(ds, t):
                    if ds == "merit-nt":
                        return 500.0 if t < dark0 else 70.0
                    return 300.0 if t >= cut0 and len(events) > 1 else 1000.0
                return {"data": [[{"entityName": "Iraq", "datasource": ds, "from": t0, "step": 1800,
                                   "values": [val(ds, t) for t in range(t0, int(q["until"]), 1800)]}
                                  for ds in ("bgp", "ping-slash24", "merit-nt")]]}
            return fetch

        out, stats = ioda.fetch_ioda_live(fetch=fetcher([standing] + fresh), now=now)
        self.assertEqual((stats["countries_checked"], stats["incidents_measured"]), (1, 2))
        iq, = out
        self.assertEqual(iq["indicator_id"], "BO-IND-1")
        self.assertEqual((iq["bgp_drop_pct"], iq["probing_drop_pct"], iq["darknet_drop_pct"]), (70.0, 70.0, 0.0))
        self.assertEqual((iq["start_time"], iq["duration_minutes"]), (ioda._iso(cut0), 180))
        self.assertEqual(iq["ioda_datasources"], ["bgp", "ping-slash24"])
        self.assertIn("70.0% connectivity drop", iq["summary"])

        # With no fresh outage the standing darknet dip is still the country's record, as a single-signal dip.
        out, stats = ioda.fetch_ioda_live(fetch=fetcher([standing]), now=now)
        iq, = out
        self.assertEqual((iq["indicator_id"], iq["single_signal"]), ("BO-IND-4", "merit-nt"))
        self.assertEqual((iq["bgp_drop_pct"], iq["darknet_drop_pct"], iq["duration_minutes"]), (0.0, 86.0, 14 * 1440))

    def test_a_failed_signals_read_names_each_signal_and_publishes_nothing_for_it(self):
        def fetch(url):
            if urllib.parse.urlparse(url).path.endswith("/outages/events"):
                return FIXTURE["responses"]["events"]
            if "/country/VE" in url:
                raise TimeoutError("The read operation timed out")
            return fixture_fetch(url)
        out, stats = ioda.fetch_ioda_live(fetch=fetch, now=FIXTURE["now"])
        self.assertNotIn("VE", [o["country"] for o in out])
        # VE has two incidents in the recording: each failed read names all three signals
        self.assertEqual(sorted((p["country"], p["datasource"]) for p in stats["problems"]),
                         [("VE", "bgp")] * 2 + [("VE", "merit-nt")] * 2 + [("VE", "ping-slash24")] * 2)
        self.assertTrue(all(p["error"] == "TimeoutError: The read operation timed out" for p in stats["problems"]))
        full, _ = ioda.fetch_ioda_live(fetch=fixture_fetch, now=FIXTURE["now"])
        self.assertEqual(out, [o for o in full if o["country"] != "VE"])  # the other countries are unchanged

    def test_no_read_starts_after_the_lanes_deadline(self):
        with mock.patch.object(ioda, "_get_json", side_effect=AssertionError("read after the deadline")):
            with self.assertRaisesRegex(TimeoutError, "deadline had passed"):
                ioda._slow_get("https://example.invalid/x", deadline=0.0)
        with mock.patch.object(ioda, "_get_json", return_value={"data": []}) as got:
            ioda._slow_get("https://example.invalid/x")
        self.assertEqual(got.call_args.kwargs["timeout"], ioda.TIMEOUT_S)

    def test_a_lane_stops_asking_after_failed_reads_in_a_row(self):
        b = ioda.Breaker(after=3)
        down = urllib.error.URLError("[SSL: UNEXPECTED_EOF_WHILE_READING]")
        with mock.patch.object(ioda, "_get_json", side_effect=down) as got:
            for _ in range(3):
                with self.assertRaises(urllib.error.URLError):
                    ioda._slow_get("https://example.invalid/x", breaker=b)
            with self.assertRaisesRegex(ConnectionError, "stopped asking"):
                ioda._slow_get("https://example.invalid/x", breaker=b)
        self.assertEqual(got.call_count, 3)  # the fourth read was never sent
        b2 = ioda.Breaker(after=3)  # a success between failures starts the count again
        with mock.patch.object(ioda, "_get_json", side_effect=[down, down, {"data": []}, down, down]):
            for _ in range(5):
                try:
                    ioda._slow_get("https://example.invalid/x", breaker=b2)
                except urllib.error.URLError:
                    pass
        self.assertFalse(b2.tripped)

    def test_a_5xx_answer_is_tried_once_more(self):
        def err(code):
            return urllib.error.HTTPError("https://example.invalid/x", code, "x", {}, io.BytesIO(b""))
        with mock.patch.object(ioda, "_get_json", side_effect=[err(500), {"data": []}]) as got:
            self.assertEqual(ioda._slow_get("https://example.invalid/x"), {"data": []})
        self.assertEqual(got.call_count, 2)
        with mock.patch.object(ioda, "_get_json", side_effect=[err(500), err(503)]):
            with self.assertRaises(urllib.error.HTTPError):
                ioda._slow_get("https://example.invalid/x")
        with mock.patch.object(ioda, "_get_json", side_effect=[err(404)]) as got:  # a 4xx is not tried again
            with self.assertRaises(urllib.error.HTTPError):
                ioda._slow_get("https://example.invalid/x")
        self.assertEqual(got.call_count, 1)

    def test_low_count_signal_never_sets_the_headline(self):
        # DR Congo, 14 Nov 2026: darknet 1.92 -> 0.31 published as an 83.8% drop while BGP moved 1.1%.
        start, step = 1_000_000_000, 1800
        t0 = start - 7 * 86400
        dark = {"from": t0, "step": step, "values": [1.92] * (7 * 48) + [0.31] * 6, "datasource": "merit-nt"}
        m = ioda.signal_drop(dark, start, start + 6 * step)
        self.assertLess(m["baseline"], ioda.MIN_BASELINE["merit-nt"])
        recs = ioda.normalize_ioda_events([{**outage("CD", "2026-11-14T03:00:00Z", bgp=1.1, probing=1.6, minutes=180),
                                             "low_count": {"merit-nt": 1.92}}])
        self.assertEqual(recs, [])  # nothing left above 20%
        recs = ioda.normalize_ioda_events([{**outage("CD", "2026-11-14T03:00:00Z", bgp=30.0, probing=28.0),
                                             "low_count": {"merit-nt": 1.92}}])
        self.assertIn("darknet left out: its baseline median, 1.92, is under the floor of 20.", recs[0]["summary"])

    def test_darknet_alone_never_meets_bo_ind_1(self):
        recs = ioda.normalize_ioda_events([outage("AR", "2026-11-01T11:00:00Z", bgp=9.0, probing=10.0, darknet=60.0)])
        self.assertIsNone(recs[0]["indicator_id"])  # register: BO-IND-1 is BGP or active probing

    def test_baseline_uses_the_same_hours(self):
        # Traffic is 100 at night and 300 by day; a night-time event at night levels is no drop.
        start, step = 1_000_000_000 - (1_000_000_000 % 86400), 3600   # midnight UTC
        t0 = start - 7 * 86400
        day = [100.0] * 6 + [300.0] * 18
        s = {"from": t0, "step": step, "values": day * 7 + [100.0] * 6}
        self.assertEqual(ioda.signal_drop(s, start, start + 6 * step)["drop_pct"], 0.0)
        self.assertGreater(ioda.signal_drop(s, start, start + 6 * step, same_hours=False)["drop_pct"], 60.0)

    def test_normalize_never_fills_in_unmeasured_signals(self):
        recs = ioda.normalize_ioda_events([outage("NG", "2026-11-01T10:00:00Z", bgp=42.0, minutes=90)])
        self.assertEqual(len(recs), 1)
        ng = recs[0]
        self.assertIsNone(ng["probing_drop_pct"])
        self.assertIsNone(ng["baseline_zscore"])
        self.assertFalse(ng["corroborated"])
        self.assertEqual(ng["country_name"], "Nigeria")
        self.assertEqual(ng["indicator_id"], "BO-IND-1")

    def test_normalize_indicator_rules(self):
        recs = {r["country"]: r for r in ioda.normalize_ioda_events([
            outage("KZ", "2026-11-01T11:00:00Z", bgp=2.0, probing=0.0, darknet=34.0, minutes=45),
            outage("PE", "2026-11-01T11:00:00Z", bgp=30.0, probing=28.0, minutes=20),
            outage("CL", "2026-11-01T11:00:00Z", bgp=12.0, probing=10.0, minutes=90),
        ])}
        self.assertEqual(recs["KZ"]["indicator_id"], "BO-IND-4")
        self.assertIsNone(recs["PE"]["indicator_id"])  # 30% but only 20 minutes: below BO-IND-1
        self.assertNotIn("CL", recs)  # below 20%: not kept


class TestOoni(unittest.TestCase):
    IR_LIVE = {"result": {"anomaly_count": 4105, "confirmed_count": 3461, "failure_count": 1938, "ok_count": 13140,
                          "measurement_count": 22644}}

    def test_live_ooni_shape(self):
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(self.IR_LIVE)):
            rows, problems = ooni.fetch_ooni_live(countries=("IR",))
        self.assertEqual(problems, [])
        ir = rows[0]
        self.assertEqual(ir["anomaly_rate"], round((4105 + 3461) / 22644, 4))
        self.assertEqual(ir["ok_count"], 13140)
        self.assertEqual(ir["test_name"], "all tests")
        self.assertEqual(ir["window_days"], 7)
        self.assertIn("over the 7 days to", ir["summary"])

    def test_ooni_failure_is_reported_not_filled(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            rows, problems = ooni.fetch_ooni_live(countries=("IR",))
        self.assertEqual(rows, [])
        self.assertEqual(problems[0]["country"], "IR")

    def test_ok_count_not_invented(self):
        rows = ooni.normalize_ooni_rows([{"probe_cc": "BY", "day": "2026-11-01", "measurement_count": 1000,
                                          "confirmed_count": 120, "anomaly_count": 80}])
        self.assertIsNone(rows[0]["ok_count"])
        self.assertEqual(rows[0]["anomaly_rate"], 0.2)


class TestTipsAndJudgments(unittest.TestCase):
    TW_QUAKE = {"program": "elements", "item_id": "elements:usgs:tw1", "title": "M6.1 earthquake, off Toucheng",
                "tier": "anomaly", "kind": "observation", "status_class": "reported", "countries": ["TW"],
                "_geometry": {"type": "Point", "coordinates": [121.85, 24.80]}}

    def test_tip_without_location_cannot_meet_bo_ind_5(self):
        tip = {k: v for k, v in self.TW_QUAKE.items() if k != "_geometry"}
        corr = next(c for c in cables.CABLE_CORRIDORS if c["id"] == "taiwan-strait-luzon")
        self.assertEqual(cables.correlate_tips_to_corridor(corr, [tip]), [])

    def test_tip_distance_measured_from_its_geometry(self):
        outs = ioda.normalize_ioda_events([outage("TW", "2026-11-01T09:30:00Z", bgp=30.0, probing=27.0)])
        far = {**self.TW_QUAKE, "item_id": "far", "_geometry": {"type": "Point", "coordinates": [90.0, 0.0]}}
        alerts = cables.correlate_cable_corridors(outs, tips=[self.TW_QUAKE, far])
        self.assertEqual(len(alerts), 1)
        tw = alerts[0]
        self.assertEqual(tw["indicator_ids"], ["BO-IND-5"])
        self.assertEqual([t["item_id"] for t in tw["tips"]], ["elements:usgs:tw1"])
        self.assertLess(tw["tips"][0]["distance_km"], 10.0)
        self.assertNotIn("_geometry", tw["tips"][0])

    def test_artefacts_do_not_make_corridor_alerts(self):
        outs = ioda.normalize_ioda_events([
            outage("NG", "2026-11-01T10:00:00Z", bgp=1.0, probing=0.0, darknet=40.0),
            outage("GH", "2026-11-01T10:15:00Z", bgp=2.0, probing=30.0, darknet=0.0),
        ])
        self.assertEqual(cables.correlate_cable_corridors(outs), [])

    def test_darknet_only_dips_do_not_make_corridor_alerts(self):
        # 7 Dec 2026 review: darknet dips of 21-23% with BGP steady (under BO-IND-4's 25% line, so no indicator) in
        # Yemen, Djibouti and Saudi Arabia made a Red Sea corridor item, which the feed publishes as a judgment.
        outs = ioda.normalize_ioda_events([
            outage("YE", "2026-11-01T10:00:00Z", bgp=0.5, probing=1.0, darknet=23.0),
            outage("DJ", "2026-11-01T10:20:00Z", bgp=1.0, probing=0.0, darknet=21.0),
            outage("SA", "2026-11-01T10:40:00Z", darknet=22.0),  # BGP and active probing not measured
        ])
        self.assertEqual([o["indicator_id"] for o in outs], [None, None, None])
        self.assertEqual(cables.correlate_cable_corridors(outs), [])
        # Nor does a tip near the corridor make one of them a BO-IND-5 item.
        corr = next(c for c in cables.CABLE_CORRIDORS if c["id"] == "red-sea-bab-el-mandeb")
        tip = {**self.TW_QUAKE, "countries": ["DJ"],
               "_geometry": {"type": "Point", "coordinates": [corr["lon"], corr["lat"]]}}
        self.assertEqual(cables.correlate_cable_corridors(outs, tips=[tip]), [])

    def test_corridor_counts_and_names_bgp_and_probing_only(self):
        outs = ioda.normalize_ioda_events([
            outage("YE", "2026-11-01T10:00:00Z", bgp=31.0, probing=27.0, darknet=60.0),
            outage("DJ", "2026-11-01T10:20:00Z", bgp=3.0, probing=22.0),
        ])
        red, = [a for a in cables.correlate_cable_corridors(outs) if a["corridor_id"] == "red-sea-bab-el-mandeb"]
        self.assertEqual(red["indicator_ids"], ["BO-IND-2"])
        self.assertEqual(red["mean_drop_pct"], 26.5)  # (31 + 22) / 2: Yemen's 60% darknet drop is not in the mean
        self.assertIn("BGP or active-probing drops in YE (BGP -31.0%, active probing -27.0%), "
                      "DJ (active probing -22.0% only) (mean of each country's larger drop -26.5%)", red["summary"])

    RISING = {"hours": 3, "from": "2026-11-01T09:00:00Z", "measurements": 600, "confirmed": 90, "anomalies": 60,
              "rate": 0.25, "expected_measurements": 900.0, "baseline_rate": 0.08, "baseline_days": 5,
              "rising_blocking": True}

    def test_related_tips_do_not_raise_shutdown_likelihood(self):
        raw = {
            "mode": "live",
            "generated_at": "2026-11-01T12:00:00Z",
            "raw_outages": [outage("IR", "2026-11-01T09:00:00Z", bgp=31.2, probing=29.0, ooni_window=self.RISING)],
            "raw_ooni": [{"probe_cc": "IR", "day": "2026-11-01", "measurement_count": 4820, "confirmed_count": 940,
                          "anomaly_count": 610}],
            "raw_tips": [{"program": "vigil", "item_id": "vigil:claim:1", "title": "X claims Iran Telecom (IR)",
                          "tier": "anomaly", "kind": "observation", "status_class": "claimed", "countries": ["IR"]}],
        }
        snap = blackout_cli.build_snapshot(raw)
        self.assertEqual(len(snap["outages"][0]["related_tips"]), 1)
        fc = feed.build_feed(snap)
        self.assertEqual(lint_errors(fc), {})
        ir = next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith("blackout:outage:ir"))
        self.assertEqual(ir["status"], "actual")
        self.assertEqual(ir["hypothesis_id"], "BO-H-1A")
        # Blocking rose in the outage's own hours: supports a shutdown, published with no probability until Verdict
        # has scored the rule (16 Nov 2026).
        self.assertEqual((ir["kind"], ir["tier"], ir["direction"]), ("observation", "anomaly", "supports"))
        self.assertNotIn("probability", ir)
        self.assertIn("no probability", ir["summary"])
        self.assertFalse(any(s.get("source_type") == "suite_program" for s in ir["sources"]))

    def test_standing_censorship_is_not_evidence_about_an_outage(self):
        # Iran's 7-day rate meets BO-IND-3 every day; without a rise in the outage's own hours it supports nothing.
        flat = {**self.RISING, "rate": 0.31, "baseline_rate": 0.30, "rising_blocking": False}
        raw = {"mode": "live", "generated_at": "2026-11-01T12:00:00Z",
               "raw_outages": [outage("IR", "2026-11-01T09:00:00Z", bgp=31.2, probing=29.0, ooni_window=flat)],
               "raw_ooni": [{"probe_cc": "IR", "day": "2026-11-01", "measurement_count": 4820, "confirmed_count": 940,
                             "anomaly_count": 610}], "raw_tips": []}
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        ir = next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith("blackout:outage:ir"))
        self.assertEqual(ir["direction"], "neutral")
        self.assertIn("against 30.0% in the same hours of the 5 days before", ir["summary"])
        rate = next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith("blackout:ooni:ir"))
        self.assertEqual(rate["tier"], "routine")  # a standing condition against a fixed line

    def test_outage_window_compares_the_same_hours(self):
        def row(ts, m, c=0, a=0):
            return {"measurement_start_day": ts, "measurement_count": m, "confirmed_count": c, "anomaly_count": a}
        rows = [row(f"2026-10-{d:02d}T09:00:00Z", 30, a=1) for d in range(27, 32)]
        rows += [row("2026-11-01T09:00:00Z", 80, c=10, a=20)]
        w = ooni.outage_window(rows, "2026-11-01T09:10:00Z", 50)
        self.assertEqual((w["hours"], w["measurements"], w["expected_measurements"]), (1, 80, 30.0))
        self.assertTrue(w["rising_blocking"])  # 37.5% against 3.3%
        quiet = ooni.outage_window(rows[:-1] + [row("2026-11-01T09:00:00Z", 12, c=10)], "2026-11-01T09:10:00Z", 50)
        self.assertFalse(quiet["rising_blocking"])  # 12 measurements: too few to read
        self.assertIn("too few to read blocking", feed._ooni_window_text({"country": "XX", "country_name": "X"}, quiet))
        self.assertIn("was not read", feed._ooni_window_text({"country": "XX"}, None))

    def test_outage_window_names_the_tests_that_rose(self):
        def row(ts, test, m, a=0):
            return {"measurement_start_day": ts, "test_name": test, "measurement_count": m, "confirmed_count": 0,
                    "anomaly_count": a}
        rows = []
        for d in range(27, 32):
            t = f"2026-10-{d:02d}T09:00:00Z"
            rows += [row(t, "web_connectivity", 40, 2), row(t, "telegram", 4), row(t, "whatsapp", 4)]
        t = "2026-11-01T09:00:00Z"
        rows += [row(t, "web_connectivity", 60, 30), row(t, "telegram", 12, 9), row(t, "whatsapp", 9, 9),
                 row(t, "ndt", 20, 20)]
        w = ooni.outage_window(rows, "2026-11-01T09:10:00Z", 50)
        self.assertEqual(w["measurements"], 101)  # every test counts in the totals
        # WhatsApp has under 10 measurements in the outage hour; ndt names no service.
        self.assertEqual([x["test"] for x in w["rising_tests"]], ["websites", "Telegram"])
        text = feed._ooni_window_text({"country": "XX", "country_name": "X"}, w)
        self.assertIn("the rise shows in websites (50.0% of 60, 5.0% before); Telegram (75.0% of 12", text)
        self.assertNotIn("WhatsApp", text)

    def test_acknowledged_needs_a_registered_order_for_the_country_and_dates(self):
        order = {"country": "IR", "title": "Made-up test order", "url": "https://example.gov/order",
                 "issued": "2026-10-31", "start": "2026-11-01", "end": None}
        over = {**order, "title": "Made-up ended order", "end": "2026-10-31", "start": "2026-10-01"}
        raw = {"mode": "live", "generated_at": "2026-11-01T12:00:00Z", "raw_ooni": [], "raw_tips": [],
               "raw_outages": [outage("IR", "2026-11-01T09:00:00Z", bgp=31.2, probing=29.0)],
               "orders": [order, over, {**order, "country": "IQ"}]}
        snap = blackout_cli.build_snapshot(raw)
        self.assertEqual([x["title"] for x in snap["outages"][0]["acknowledged"]], ["Made-up test order"])
        fc = feed.build_feed(snap)
        self.assertEqual(lint_errors(fc), {})
        ir = next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith("blackout:outage:ir"))
        self.assertIn("Acknowledged: a government order", ir["summary"])
        self.assertEqual(ir["direction"], "neutral")  # the mark changes no judgment
        register = acknowledged.load()  # the committed register parses
        self.assertTrue(all(r["url"].startswith("https://www.mha.gov.in/") for r in register))
        self.assertEqual([r["issued"] for r in acknowledged.orders_for(register, "IN", "2026-10-10T03:00:00Z", 60)], ["2026-10-09"])
        self.assertEqual(acknowledged.orders_for(register, "IN", "2026-10-11T03:00:00Z", 60), [])

    def test_findings_link_by_country_and_overlapping_dates(self):
        payload = json.loads((ROOT / "tests" / "fixtures" / "ooni_findings" / "findings_2026-12-15.json").read_text(encoding="utf-8"))
        found = ooni.fetch_findings(fetch=lambda url: payload)
        self.assertEqual(len(found), 4)
        self.assertTrue(all(f["url"].startswith("https://explorer.ooni.org/findings/") for f in found))
        # Russia blocked Telegram from 20 Mar 2026, still open: any later Russian outage overlaps it.
        ru = ooni.findings_for(found, "RU", "2026-12-14T22:00:00Z", 180)
        self.assertEqual([f["title"] for f in ru], ["Russia blocked Telegram"])
        self.assertIsNone(ru[0]["end"])
        # India blocked Telegram 16-23 Jun 2026: an outage the day before is out, one on its last day is in.
        self.assertEqual(ooni.findings_for(found, "IN", "2026-06-15T10:00:00Z", 60), [])
        self.assertEqual(len(ooni.findings_for(found, "IN", "2026-06-23T10:00:00Z", 60)), 1)
        self.assertEqual(len(ooni.findings_for(found, "IN", "2026-06-15T22:00:00Z", 180)), 1)  # runs into the 16th
        self.assertEqual(ooni.findings_for(found, "IR", "2026-12-14T22:00:00Z", 60), [])
        self.assertEqual(ooni.findings_for(None, "RU", "2026-12-14T22:00:00Z", 60), [])
        with self.assertRaises(ValueError):
            ooni.normalize_findings({"error": "x"})
        # Unpublished drafts are never linked.
        self.assertEqual(ooni.normalize_findings({"incidents": [{**payload["incidents"][0], "published": False}]}), [])

    def test_findings_are_context_in_the_feed(self):
        link = {"id": "96225549500", "title": "Russia blocked Telegram", "start": "2026-03-20", "end": None,
                "url": "https://explorer.ooni.org/findings/96225549500"}
        raw = {"mode": "live", "generated_at": "2026-11-01T12:00:00Z",
               "raw_outages": [{**outage("RU", "2026-11-01T09:00:00Z", bgp=31.2, probing=29.0), "ooni_findings": [link]}],
               "raw_ooni": [], "raw_tips": []}
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        p = next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith("blackout:outage:ru"))
        self.assertIn('"Russia blocked Telegram" (from 2026-03-20, still open)', p["summary"])
        self.assertIn("Context only", p["summary"])
        self.assertEqual(p["direction"], "neutral")  # a Finding never changes the reading
        self.assertIn(link["url"], [s["url"] for s in p["sources"]])
        self.assertEqual(feed.problem_lanes({"source": "ooni-findings", "error": "down"}), set())

    def test_outage_without_ooni_is_an_observation(self):
        # IODA alone can't tell a shutdown from a power or physical fault: no judgment without BO-IND-3.
        # OONI under 50 measurements doesn't meet BO-IND-3 either.
        raw = {
            "mode": "live",
            "generated_at": "2026-11-01T12:00:00Z",
            "raw_outages": [outage("TN", "2026-11-01T09:00:00Z", bgp=8.6, probing=38.1),
                            outage("IR", "2026-11-01T09:00:00Z", bgp=31.2, probing=29.0)],
            "raw_ooni": [{"probe_cc": "IR", "day": "2026-11-01", "measurement_count": 40, "confirmed_count": 30,
                          "anomaly_count": 5}],
            "raw_tips": [],
        }
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        for cc in ("tn", "ir"):
            p = next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith(f"blackout:outage:{cc}"))
            self.assertEqual((p["kind"], p["tier"], p["direction"]), ("observation", "anomaly", "neutral"))
            self.assertEqual(p["indicator_id"], "BO-IND-1")
            self.assertNotIn("probability", p)
            self.assertIn("baseline_ref", p)
            self.assertIn("BO-H-1B", p["summary"])
        self.assertFalse(any(f["properties"]["kind"] == "assessment" for f in fc["features"]))

    def test_corridor_countries_are_not_called_shutdowns(self):
        raw = {
            "mode": "live",
            "generated_at": "2026-11-01T12:00:00Z",
            "raw_outages": [outage("YE", "2026-11-01T08:00:00Z", bgp=58.4, probing=54.1, minutes=210),
                            outage("DJ", "2026-11-01T08:15:00Z", bgp=28.5, probing=26.2, minutes=180),
                            outage("KZ", "2026-11-01T11:00:00Z", bgp=1.5, probing=0.0, darknet=33.0, minutes=45)],
        }
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        by = {f["properties"]["id"]: f["properties"] for f in fc["features"]}
        corr = by["blackout:corridor:red-sea-bab-el-mandeb:2026-11-01"]
        self.assertEqual((corr["kind"], corr["hypothesis_id"], corr["indicator_id"]), ("assessment", "BO-H-2A", "BO-IND-2"))
        ye = by["blackout:outage:ye:2026-11-01T08"]
        self.assertEqual((ye["kind"], ye["tier"], ye["hypothesis_id"]), ("observation", "anomaly", "BO-H-2A"))
        self.assertNotIn("probability", ye)
        kz = by["blackout:outage:kz:2026-11-01T11"]
        self.assertEqual((kz["kind"], kz["indicator_id"], kz["hypothesis_id"]), ("observation", "BO-IND-4", "BO-H-1C"))
        self.assertNotIn("probability", kz)


class SingleSignalTests(unittest.TestCase):
    """One moved signal is named, never called a connectivity drop; a darknet change seen in many countries
    at once is one note."""

    def test_one_moved_signal_is_named(self):
        recs = {r["country"]: r for r in ioda.normalize_ioda_events([
            outage("SE", "2026-11-22T04:11:00Z", bgp=0.0, probing=0.0, darknet=98.7, minutes=2460),
            outage("TV", "2026-11-24T00:00:00Z", bgp=37.3, minutes=300),
            outage("YE", "2026-11-01T08:00:00Z", bgp=58.4, probing=54.1, minutes=210)])}
        se, tv, ye = recs["SE"], recs["TV"], recs["YE"]
        self.assertEqual((se["single_signal"], tv["single_signal"], ye["single_signal"]), ("merit-nt", "bgp", None))
        self.assertIn("darknet (unsolicited traffic) down 98.7%", se["summary"])
        self.assertIn("Merit Network Telescope", se["summary"])
        self.assertIn("routed address space (BGP) down 37.3%", tv["summary"])
        for r in (se, tv):
            self.assertNotIn("connectivity drop", r["summary"])
        self.assertIn("58.4% connectivity drop", ye["summary"])
        self.assertEqual(feed.outage_title(se), "Sweden: single-signal dip, darknet (unsolicited traffic) down 98.7%")
        self.assertEqual(feed.outage_title(tv), "Tuvalu: routed address space (BGP) down 37.3%")
        self.assertIn("connectivity drop", feed.outage_title(ye))

    def _raw(self, dips):
        return {"mode": "live", "generated_at": "2026-11-23T21:26:00Z",
                "raw_outages": [outage(cc, start, bgp=0.0, probing=0.0, darknet=pct, minutes=minutes)
                                for cc, start, pct, minutes in dips]
                + [outage("YE", "2026-11-23T08:00:00Z", bgp=58.4, probing=54.1, minutes=210)]}

    def test_many_darknet_dips_at_once_are_one_note(self):
        dips = [("SE", "2026-11-22T04:11:00Z", 98.7, 2640), ("NL", "2026-11-22T04:11:00Z", 93.5, 2640),
                ("AZ", "2026-11-23T19:55:00Z", 93.2, 90), ("DE", "2026-11-23T20:30:00Z", 69.5, 60),
                ("JP", "2026-11-20T01:00:00Z", 80.0, 60)]  # JP's dip ended two days before the others opened
        fc = feed.build_feed(blackout_cli.build_snapshot(self._raw(dips)))
        self.assertEqual(lint_errors(fc), {})
        by = {f["properties"]["id"]: f for f in fc["features"]}
        note = by["blackout:telescope:merit-nt:2026-11-22T04"]
        p = note["properties"]
        self.assertIsNone(note["geometry"])
        self.assertEqual(p["countries"], ["AZ", "DE", "NL", "SE"])
        self.assertEqual((p["tier"], p["indicator_id"], p["hypothesis_id"], p["subject_id"]),
                         ("routine", "BO-IND-4", "BO-H-1C", "blackout:telescope:merit-nt"))
        self.assertIn("4 countries at once", p["title"])
        self.assertNotIn("connectivity drop", p["summary"] + p["title"])
        for cc in ("se", "nl", "az", "de"):
            self.assertFalse(any(i.startswith(f"blackout:outage:{cc}:") for i in by), cc)
        self.assertTrue(any(i.startswith("blackout:outage:jp:") for i in by))  # not open with the others
        self.assertTrue(any(i.startswith("blackout:outage:ye:") for i in by))  # BGP and probing: an outage

    def test_two_darknet_dips_stay_apart(self):
        dips = [("SE", "2026-11-22T04:11:00Z", 98.7, 2400), ("NL", "2026-11-22T04:11:00Z", 93.5, 2400)]
        fc = feed.build_feed(blackout_cli.build_snapshot(self._raw(dips)))
        ids = [f["properties"]["id"] for f in fc["features"]]
        self.assertFalse(any(i.startswith("blackout:telescope:") for i in ids))
        self.assertTrue(any(i.startswith("blackout:outage:se:") for i in ids))


class CorridorCoverageTests(unittest.TestCase):
    """A corridor judgment's coverage_fraction is the lowest of its countries' outages, not the confidence input."""

    def _item(self, coverage, tips):
        raw = {"mode": "live", "generated_at": "2026-11-01T12:00:00Z",
               "raw_outages": [outage("TW", "2026-11-01T09:30:00Z", bgp=30.0, probing=27.0, coverage=coverage)]}
        snap = blackout_cli.build_snapshot(raw)
        snap["corridor_alerts"] = cables.correlate_cable_corridors(snap["outages"], tips=tips) or [{
            "corridor_id": "taiwan-strait-luzon", "name": "Taiwan Strait and Luzon", "countries": ["TW"],
            "mean_drop_pct": 70.0, "start_time": "2026-11-01T09:30:00Z", "summary": "Drop.", "lat": 22.0, "lon": 120.0,
            "affected_count": 1, "indicator_ids": ["BO-IND-5"], "tips": []}]
        fc = feed.build_feed(snap)
        self.assertEqual(lint_errors(fc), {})
        return next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith("blackout:corridor:"))

    def test_with_and_without_tips(self):
        for tips, weight in (([TestTipsAndJudgments.TW_QUAKE], 0.9), ([], 0.85)):
            p = self._item({"signal": "bgp", "points": 11, "expected": 20}, tips)
            self.assertEqual(p["coverage_fraction"], 0.55)
            self.assertEqual(p["confidence"], feed._conf(1 + bool(tips), weight, 1 + bool(tips))["confidence"])
            self.assertNotIn("coverage_fraction", self._item(None, tips))  # not counted: no number is made up


class CoverageTests(unittest.TestCase):
    """coverage_fraction is the share of expected readings; an anomaly under 0.9 keeps its tier and says so."""

    def _items(self, coverage):
        raw = {"mode": "live", "generated_at": "2026-11-24T05:00:00Z",
               "raw_outages": [outage("TV", "2026-11-24T00:00:00Z", bgp=37.3, minutes=300, coverage=coverage)]}
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        return next(f["properties"] for f in fc["features"] if f["properties"]["id"].startswith("blackout:outage:tv:"))

    def test_an_anomaly_at_055_coverage_keeps_its_tier_and_names_it(self):
        p = self._items({"signal": "bgp", "points": 11, "expected": 20})
        self.assertEqual((p["tier"], p["coverage_fraction"]), ("anomaly", 0.55))
        self.assertIn("stands out on part of its window: routed address space (BGP) returned 11 of the 20 readings "
                      "expected in the event's hours (55%).", p["summary"])

    def test_full_coverage_says_nothing_and_unknown_coverage_is_left_out(self):
        p = self._items({"signal": "bgp", "points": 20, "expected": 20})
        self.assertEqual(p["coverage_fraction"], 1.0)
        self.assertNotIn("part of its window", p["summary"])
        self.assertNotIn("coverage_fraction", self._items(None))  # not counted: no number is made up

    def test_night_lights_name_a_part_clear_box(self):
        self.assertEqual(feed._part_clear(0.717), ", so part of the city went unmeasured that night")
        self.assertEqual(feed._part_clear(0.95), "")

ASN_FIX = json.loads((ROOT / "tests" / "fixtures" / "ioda_asn_live_2026-11-12.json").read_text(encoding="utf-8"))
ASN_EVENTS = json.loads((ROOT / "tests" / "fixtures" / "ioda_asn_events_2026-11-12.json").read_text(encoding="utf-8"))
STATUS = ROOT / "tests" / "fixtures" / "status"


def asn_fetch(fix: dict):
    """Serve recorded IODA ASN responses by endpoint (events per ASN, signals per ASN and datasource). A signals read
    with no datasource gets every recorded series of the network in one list, as IODA answers it (checked live
    16 Dec 2026 on AS14593: merit-nt, bgp and the ping-slash24 series, all at the recordings' 1800 s step)."""
    def fetch(url: str) -> dict:
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path.endswith("/outages/events"):
            return fix["responses"][f"events/{q['entityCode']}"]
        asn = u.path.rsplit('/', 1)[-1]
        if "datasource" in q:
            return fix["responses"][f"signals/{asn}/{q['datasource']}"]
        return {"data": [[s for k, v in fix["responses"].items() if k.startswith(f"signals/{asn}/")
                          for s in v["data"][0]]]}
    return fetch


def status_fetch(files: dict, fail: tuple = ()):
    """Serve recorded status feed bodies by URL; feeds named in fail raise like a network error."""
    by_url = {f["url"]: f["id"] for f in status_feeds.FEEDS}

    def fetch(url: str) -> bytes:
        fid = by_url[url]
        if fid in fail:
            raise OSError(f"{fid} down")
        return (STATUS / files[fid]).read_bytes()
    return fetch


LIVE_FEEDS = {"aws": "aws_all_2026-11-12.rss", "gcp": "gcp_incidents_2026-11-12.json",
              "azure": "azure_feed_2026-11-12.rss", "starlink": "starlink_history_2026-12-03.rss",
              "m365": "mscloud_posts_mac_2026-11-12.json",
              # Recorded 00:56-00:58 UTC 13 Nov 2026 (MANIFEST.json).
              "cloudflare": "cloudflare_unresolved_2026-11-13.json", "gworkspace": "gworkspace_incidents_2026-11-13.json",
              "apple": "apple_system_status_2026-11-13.json", "akamai": "akamai_history_2026-11-13.rss",
              "slack": "slack_current_2026-11-13.json", "zoom": "zoom_history_2026-11-13.rss",
              # Recorded 18:34 UTC 17 Nov 2026 (MANIFEST.json).
              "github": "github_history_2026-11-17.rss",
              # Recorded 21:56 UTC 20 Nov 2026 (MANIFEST.json).
              "viasat-mss": "viasat_mss_history_2026-11-20.rss"}
KPUNET = [{"asn": 32204, "provider": "kpunet", "label": "KPUNET"}]


class TestResolvedIncidents(unittest.TestCase):
    """Incidents that opened and ended between runs reach the history log (the kit's caught items)."""

    def test_recorded_feeds_give_only_incidents_ended_since(self):
        def got(fmt, name, since):
            return status_feeds.RESOLVED[fmt]((STATUS / name).read_bytes(), datetime.fromisoformat(since))

        slack = got("slack_json", "slack_history_2026-11-13.json", "2026-11-11T00:00:00+00:00")
        self.assertEqual([i["incident_id"] for i in slack], ["1583"])
        self.assertEqual(slack[0]["resolved_at"], "2026-11-11T18:58:05Z")
        self.assertEqual(got("slack_json", "slack_history_2026-11-13.json", "2026-11-12T00:00:00+00:00"), [])
        gcp = got("gcp_json", "gcp_incidents_2026-11-12.json", "2026-10-20T00:00:00+00:00")
        self.assertEqual([i["resolved_at"] for i in gcp], ["2026-10-20T12:08:00Z"])
        cf = got("cloudflare_json", "cloudflare_incidents_2026-11-27.json", "2026-11-26T00:00:00+00:00")
        self.assertTrue(all(status_feeds.cloudflare_core(i) and i["resolved_at"] >= "2026-11-26" for i in cf))
        self.assertTrue(cf)
        apple = got("apple_json", "apple_system_status_wayback_20250624202139.json", "2025-06-24T00:00:00+00:00")
        self.assertIn("1000004963", [i["incident_id"] for i in apple])
        self.assertNotIn("message", json.dumps(apple).replace("messageId", ""))
        gh = got("statuspage_rss", "github_history_2026-11-17.rss", "2026-11-16T00:00:00+00:00")
        self.assertTrue(gh)
        self.assertTrue(all(i["resolved_at"] >= "2026-11-16" and i["started_at"] <= i["resolved_at"] for i in gh))

    def test_aws_closed_event_keeps_the_id_it_had_while_open(self):
        item = ("<item><title>{t}</title><link>https://status.aws.amazon.com/</link><pubDate>{d}</pubDate>"
                "<guid>https://status.aws.amazon.com/#ec2-us-east-1_{n}</guid></item>")
        opened = item.format(t="Service impact: errors", d="Thu, 12 Nov 2026 01:00:00 GMT", n=1)
        closed = item.format(t="Service is operating normally: resolved", d="Thu, 12 Nov 2026 03:00:00 GMT", n=2)
        rss = lambda *x: f"<rss><channel>{''.join(x)}</channel></rss>".encode()
        since = datetime.fromisoformat("2026-11-12T00:00:00+00:00")
        was = status_feeds.parse_aws_rss(rss(opened))[0]
        done = status_feeds.resolved_aws_rss(rss(closed, opened), since)
        self.assertEqual([(i["incident_id"], i["resolved_at"]) for i in done],
                         [(was["incident_id"], "2026-11-12T03:00:00Z")])
        self.assertEqual(status_feeds.parse_aws_rss(rss(closed, opened)), [])
        self.assertEqual(status_feeds.resolved_aws_rss(rss(closed), since), [])

    def test_a_resolved_read_that_fails_leaves_the_feed_read(self):
        def fetch(url):
            if url.endswith("/history"):
                raise OSError("history down")
            return (STATUS / LIVE_FEEDS["slack"]).read_bytes()
        ended = []
        slack = [status_feeds.FEED_BY_ID["slack"]]
        _, feeds, problems = status_feeds.fetch_status_feeds(slack, fetch=fetch, resolved=ended)
        self.assertEqual((feeds[0]["read"], problems, ended), (True, [], []))

    def test_history_logs_an_incident_resolved_between_runs_once(self):
        slack = [status_feeds.FEED_BY_ID["slack"]]

        def fetch(url):
            name = "slack_history_2026-11-13.json" if url.endswith("/history") else LIVE_FEEDS["slack"]
            return (STATUS / name).read_bytes()
        ended = []
        incs, feeds, _ = status_feeds.fetch_status_feeds(
            slack, fetch=fetch, resolved=ended, now=datetime.fromisoformat("2026-11-11T20:00:00+00:00"))
        raw = {"mode": "live", "generated_at": "2026-11-11T20:00:00Z", "raw_outages": [], "raw_ooni": [],
               "raw_tips": [], "provider_incidents": incs, "provider_feeds": feeds, "provider_resolved": ended}
        snap = blackout_cli.build_snapshot(raw)
        caught = feed.resolved_features(snap)
        self.assertEqual([f["properties"]["valid_until"] for f in caught], ["2026-11-11T18:58:05Z"])
        self.assertIn("lists this incident as ended at", caught[0]["properties"]["summary"])
        root = Path(tempfile.mkdtemp())
        try:
            (root / "data").mkdir()
            (root / "site" / "data").mkdir(parents=True)
            (root / "data" / "snapshot.json").write_text(json.dumps(snap), encoding="utf-8")
            built = json.dumps(feed.build_feed(snap))
            logged = []
            for _ in range(2):
                (root / "site" / "data" / "feed.geojson").write_text(built, encoding="utf-8")
                with mock.patch.object(blackout_cli, "coverage") as count:   # the weekly count reads the network
                    self.assertEqual(blackout_cli.log_history(root), 0)
                count.assert_called_once()
                logged = [json.loads(s) for p in (root / "history" / "log").rglob("*.jsonl")
                          for s in p.read_text(encoding="utf-8").splitlines()]
            mine = [x for x in logged if x.get("seen_live") is False]
            self.assertEqual([x["change"] for x in mine], ["new", "ended"])
            self.assertEqual(mine[1]["ended_at"], "2026-11-11T18:58:05Z")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_coverage_counts_listed_incidents_and_backfills_the_missing_once(self):
        def fetch(url):
            if url != status_feeds.FEED_BY_ID["slack"]["history_url"]:
                raise OSError("not read in this test")
            return (STATUS / "slack_history_2026-11-13.json").read_bytes()
        root = Path(tempfile.mkdtemp())
        since = datetime.fromisoformat("2026-11-11T00:00:00+00:00")
        now = datetime.fromisoformat("2026-11-13T00:00:00+00:00")
        try:
            self.assertTrue(blackout_cli.coverage_due(root, now))
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                first = blackout_cli.coverage(root, since=since, backfill=True, now=now, fetch=fetch)
                second = blackout_cli.coverage(root, since=since, backfill=True, now=now, fetch=fetch)
            self.assertGreater(first["listed"], 0)
            self.assertEqual(first["stored"], 0)
            self.assertEqual(second["stored"], second["listed"])
            lines = (root / "history" / "backfill" / "provider-incidents.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), first["listed"])
            self.assertTrue(all(json.loads(x)["backfilled"] for x in lines))
            self.assertFalse(blackout_cli.coverage_due(root, now))
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestAsnWatch(unittest.TestCase):
    def test_watchlist_replay_is_flat(self):
        # 12 Nov 2026: all five watched networks flat, no IODA events (the expected baseline).
        recs, problems = asn_watch.fetch_asn_watch(asn_watch.WATCHLIST, fetch=asn_fetch(ASN_FIX), now=ASN_FIX["now"])
        self.assertEqual(problems, [])
        self.assertEqual([r["asn"] for r in recs], ["AS14593", "AS16509", "AS8075", "AS15169", "AS396982"])
        by = {r["asn"]: r for r in recs}
        self.assertEqual(by["AS14593"]["asn_name"], "AS14593 (SPACEX-STARLINK)")
        for r in recs:
            self.assertIsNone(r["indicator_id"])
            self.assertEqual((r["window_basis"], r["window_minutes"], r["ioda_events"]), ("last 3 h", 180, 0))
            self.assertLess(r["drop_pct"], 1.0)
        self.assertIsNone(by["AS15169"]["bgp_zscore"])  # flat BGP: no spread, so no z-score rather than an invented one

    def test_ioda_event_sets_the_window(self):
        wl = KPUNET + [{"asn": 141883, "provider": "bgpnet", "label": "BGPNET"}]
        recs, problems = asn_watch.fetch_asn_watch(wl, fetch=asn_fetch(ASN_EVENTS), now=ASN_EVENTS["now"])
        self.assertEqual(problems, [])
        kp, bn = recs
        self.assertEqual((kp["bgp_drop_pct"], kp["probing_drop_pct"]), (95.0, 95.8))
        self.assertEqual((kp["window_start"], kp["window_minutes"]), ("2026-11-11T23:40:00Z", 255))
        self.assertEqual(kp["window_basis"], "IODA outage events on this network")
        self.assertEqual(kp["indicator_id"], "BO-IND-6")
        # Began 2 Nov, before the 24 h lookback: its baseline is the 7 days before 2 Nov, not before the lookback.
        self.assertEqual(bn["window_start"], "2026-11-02T08:50:00Z")
        self.assertEqual(bn["bgp_drop_pct"], 100.0)
        self.assertIsNone(bn["probing_drop_pct"])  # no usable probing baseline: left unmeasured, not filled in

    def test_low_run_sets_the_window_without_an_event(self):
        # The recorded Starlink series with its last four 30-minute probing values cut by 20% (values only; the
        # response shape is IODA's own). IODA has no event, so the run of low points sets the window.
        fix = json.loads(json.dumps(ASN_FIX))
        s = fix["responses"]["signals/14593/ping-slash24"]["data"][0][0]
        s["values"][-4:] = [v * 0.8 for v in s["values"][-4:]]
        recs, problems = asn_watch.fetch_asn_watch([asn_watch.WATCHLIST[0]], fetch=asn_fetch(fix), now=fix["now"])
        r = recs[0]
        self.assertEqual(r["window_basis"], "points >= 5% under the 7-day median")
        first_low = s["from"] + (len(s["values"]) - 4) * s["step"]
        self.assertEqual(r["window_start"], ioda._iso(first_low))
        # The last 30-minute point runs past now, so the window stops at now: 111 min rather than 120.
        self.assertEqual(r["window_minutes"], (fix["now"] - first_low) // 60)
        self.assertEqual(r["window_minutes"], 111)
        self.assertEqual(r["indicator_id"], "BO-IND-6")
        self.assertGreaterEqual(r["probing_drop_pct"], 19.0)
        self.assertEqual(r["bgp_drop_pct"], 0.0)

    def test_failed_reads_go_to_problems_not_filled(self):
        base = asn_fetch(ASN_FIX)

        def fetch(url):
            if "/signals/raw/asn/8075" in url or "entityCode=16509" in url:
                raise OSError("timed out")
            return base(url)
        recs, problems = asn_watch.fetch_asn_watch(asn_watch.WATCHLIST, fetch=fetch, now=ASN_FIX["now"])
        self.assertNotIn("AS8075", [r["asn"] for r in recs])  # no signal read: no record at all
        self.assertIn("AS16509", [r["asn"] for r in recs])    # events failed, signals still measured
        self.assertEqual(sorted((p["asn"], p["datasource"]) for p in problems),
                         [("AS16509", "events"), ("AS8075", "bgp"), ("AS8075", "ping-slash24")])


ACCESS_FIX = json.loads((ROOT / "tests" / "fixtures" / "ioda_access_live.json").read_text(encoding="utf-8"))
BY_ASN = {w["asn"]: w for w in asn_watch.ACCESS_WATCHLIST}


class TestAccessNetworks(unittest.TestCase):
    """National access networks (BO-IND-24), replaying IODA's responses recorded 25 Dec 2026."""

    def _cut(self, asn: int, ds: str, n: int, factor: float) -> dict:
        """The recorded fixture with the last n numeric 30-minute values of one series multiplied by factor (values
        only; IODA leaves the newest, unfilled point null)."""
        fix = json.loads(json.dumps(ACCESS_FIX))
        s = fix["responses"][f"signals/{asn}/{ds}"]["data"][0][0]
        for i in [i for i, v in enumerate(s["values"]) if isinstance(v, (int, float))][-n:]:
            s["values"][i] *= factor
        return fix

    def test_recorded_run_reads_every_network(self):
        recs, problems = asn_watch.fetch_asn_watch(asn_watch.ACCESS_WATCHLIST, fetch=asn_fetch(ACCESS_FIX),
                                                   now=ACCESS_FIX["now"])
        self.assertEqual(problems, [])
        self.assertEqual(len(recs), len(asn_watch.ACCESS_WATCHLIST))
        self.assertEqual(len(asn_watch.ACCESS_WATCHLIST), 44)
        by = {r["asn"]: r for r in recs}
        for r in recs:
            self.assertEqual((r["tier"], r["country"]), ("access", BY_ASN[int(r["asn"][2:])]["country"]))
            if r["indicator_id"]:
                self.assertEqual(r["indicator_id"], "BO-IND-24")
                self.assertGreaterEqual(r["drop_pct"], asn_watch.ACCESS_DROP_PCT)
                self.assertGreaterEqual(r["window_minutes"], asn_watch.ACCESS_MIN_MINUTES)
        # Airtel Rwanda: IODA has no probing series for it, which is named and not a problem; its BGP was 16.3% under
        # the 7 days before for most of the day when recorded.
        rw = by["AS327708"]
        self.assertEqual((rw["no_series"], rw["indicator_id"], rw["bgp_drop_pct"]), (["ping-slash24"], "BO-IND-24", 16.3))
        # Taiwan Mobile's probing series is a few /24s (7-day median under 20): left unmeasured and named.
        tm = by["AS24158"]
        self.assertEqual(tm["low_count"], ["ping-slash24"])
        self.assertIsNone(tm["probing_drop_pct"])
        self.assertIn("too thin to measure", tm["summary"])

    def test_the_line_is_15_percent_for_an_hour(self):
        now = ACCESS_FIX["now"]
        one = [BY_ASN[15895]]  # Kyivstar, flat when recorded
        cases = {(3, 0.80): "BO-IND-24",  # 20% under for the last 90 minutes
                 (3, 0.90): None,         # 10% under: a provider network's line, not an access network's
                 (1, 0.50): None}         # half gone for one 30-minute point: too short
        for (n, f), want in cases.items():
            recs, _ = asn_watch.fetch_asn_watch(one, fetch=asn_fetch(self._cut(15895, "ping-slash24", n, f)), now=now)
            self.assertEqual(recs[0]["indicator_id"], want, (n, f))

    def test_snapshot_splits_access_from_provider_networks(self):
        fix = self._cut(15895, "ping-slash24", 3, 0.8)
        recs, _ = asn_watch.fetch_asn_watch([BY_ASN[15895]], fetch=asn_fetch(fix), now=fix["now"])
        raw = {"mode": "live", "generated_at": ioda._iso(fix["now"]), "raw_outages": [], "raw_ooni": [], "raw_tips": [],
               "asn_watch": recs, "provider_incidents": [], "provider_feeds": []}
        snap = blackout_cli.build_snapshot(raw)
        self.assertEqual((snap["asn_watch"], len(snap["access_watch"])), ([], 1))
        self.assertEqual(len(snap["access_watchlist"]), 44)
        self.assertEqual(snap["access_watchlist"][0], {"asn": "AS15895", "country": "UA", "label": "Kyivstar",
                                                       "country_name": "Ukraine"})
        self.assertIsNone(snap["provider_concurrency"])  # an access network is not a provider (BO-IND-8)
        fc = feed.build_feed(snap)
        self.assertEqual(lint_errors(fc), {})
        items = [f["properties"] for f in fc["features"] if f["properties"].get("indicator_id") == "BO-IND-24"]
        self.assertEqual(len(items), 1)
        p = items[0]
        self.assertEqual((p["countries"], p["place_basis"], p["direction"], p["kind"]), (["UA"], "named", "neutral", "observation"))
        self.assertTrue(p["id"].startswith("blackout:access-net:as15895:"))
        self.assertEqual(p["subject_id"], "blackout:access-net:as15895")
        self.assertIn("Kyivstar (AS15895), Ukraine", p["title"])


class TestStatusFeeds(unittest.TestCase):
    def test_an_incident_quiet_for_two_weeks_is_long_running_not_current(self):
        # Recorded feeds: AWS me-south-1 and me-central-1 last updated 15 Sep 2026, Akamai's edge issue 29 Oct.
        incs, feeds, problems = status_feeds.fetch_status_feeds(fetch=status_fetch(LIVE_FEEDS))
        raw = {"mode": "live", "generated_at": "2026-11-13T01:00:00Z", "raw_outages": [], "raw_ooni": [],
               "raw_tips": [], "provider_incidents": incs, "provider_feeds": feeds}
        snap = blackout_cli.build_snapshot(raw)
        quiet = {(i["feed"], i["quiet_days"]) for i in snap["provider_incidents"] if i["long_running"]}
        self.assertEqual(quiet, {("aws", 58), ("akamai", 14)})
        self.assertEqual(sum(1 for i in snap["provider_incidents"] if i["feed"] == "aws" and i["long_running"]), 2)
        current = [i for i in snap["provider_incidents"] if not i["long_running"]]
        self.assertTrue(all(i["quiet_days"] is None or i["quiet_days"] < status_feeds.QUIET_DAYS for i in current))
        fc = feed.build_feed(snap)
        self.assertEqual(lint_errors(fc), {})
        items = [f["properties"] for f in fc["features"] if f["properties"]["indicator_id"] == "BO-IND-7"]
        uae = next(p for p in items if "me-central-1" in p["title"])
        self.assertEqual(uae["tier"], "routine")
        self.assertTrue(uae["title"].endswith("(me-central-1) (open; no update in 58 days)"), uae["title"])
        self.assertIn("not as a current incident", uae["summary"])
        for p in items:
            self.assertEqual(p["tier"] == "routine", "no update in" in p["summary"], p["title"])
        # A time the feed doesn't give is never guessed: that incident counts as current.
        blind = status_feeds.mark_quiet([{"feed": "x", "updated_at": None, "started_at": None}], "2026-11-13T01:00:00Z")
        self.assertEqual((blind[0]["quiet_days"], blind[0]["long_running"]), (None, False))
        page = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        self.assertIn(f"const QUIET_DAYS = {status_feeds.QUIET_DAYS};", page)

    def test_aws_open_events_from_real_feed(self):
        incs = status_feeds.parse_aws_rss((STATUS / "aws_all_2026-11-12.rss").read_bytes())
        by = {i["locations"][0]: i for i in incs}
        # The Tokyo EC2 event ended with "Service is operating normally", so it is not open.
        self.assertEqual(set(by), {"me-central-1", "me-south-1"})
        uae = by["me-central-1"]
        self.assertEqual((uae["started_at"], uae["updated_at"]), ("2026-03-01T12:51:25Z", "2026-09-15T10:27:10Z"))
        self.assertEqual((uae["status"], uae["title"], uae["service"]),
                         ("Service disruption", "Increased Error Rates", "Multiple services"))
        self.assertEqual(uae["updates"], 24)
        self.assertEqual(by["me-south-1"]["started_at"], "2026-03-02T05:56:27Z")

    def test_gcp_open_only_without_end(self):
        self.assertEqual(status_feeds.parse_gcp_json((STATUS / "gcp_incidents_2026-11-12.json").read_bytes()), [])
        incs = status_feeds.parse_gcp_json((STATUS / "gcp_incidents_wayback_20250612200641.json").read_bytes())
        self.assertEqual(len(incs), 1)
        g = incs[0]
        self.assertEqual(g["started_at"], "2025-06-12T17:51:00Z")
        self.assertEqual(g["link"], "https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW")
        self.assertEqual((g["status"], g["severity"]), ("SERVICE_OUTAGE", "high"))
        self.assertIn("africa-south1", g["locations"])

    def test_azure_lists_current_items_only(self):
        self.assertEqual(status_feeds.parse_azure_rss((STATUS / "azure_feed_2026-11-12.rss").read_bytes()), [])
        a = status_feeds.parse_azure_rss((STATUS / "azure_feed_wayback_20240719153048.rss").read_bytes())
        self.assertEqual(len(a), 1)
        self.assertEqual((a[0]["title"], a[0]["started_at"]), ("Awareness - Virtual Machines", "2024-07-18T04:09:00Z"))
        self.assertIn("UAE North", a[0]["affected"])
        b = status_feeds.parse_azure_rss((STATUS / "azure_feed_wayback_20241227041223.rss").read_bytes())
        self.assertEqual(b[0]["started_at"], "2024-12-26T18:44:00Z")
        self.assertIn("South Central US", b[0]["affected"])

    def test_m365_public_post(self):
        # 12 Nov 2026, 23:28 UTC: the Microsoft 365 outage (MO1550821) as status.cloud.microsoft posted it.
        incs = status_feeds.parse_mscloud_json((STATUS / "mscloud_posts_mac_2026-11-12.json").read_bytes())
        self.assertEqual(len(incs), 1)
        m = incs[0]
        self.assertEqual((m["title"], m["status"]),
                         ("Users may be unable to connect to multiple Microsoft 365 services", "Service degradation"))
        self.assertIsNone(m["started_at"])  # the post gives no start; never guessed
        self.assertEqual(m["updated_at"], "2026-11-12T23:06:31Z")
        self.assertEqual(m["affected"][:3], ["Exchange Online", "Microsoft Teams", "SharePoint Online"])
        self.assertIn("Microsoft Purview", m["affected"])
        self.assertIn("Universal Print", m["affected"])
        # "Available" posts from the same API (its Azure and Power Platform posts, same minute) list nothing.
        for name in ("mscloud_posts_azure_2026-11-12.json", "mscloud_posts_ppac_2026-11-12.json"):
            self.assertEqual(status_feeds.parse_mscloud_json((STATUS / name).read_bytes()), [], name)
        # 00:45 UTC 13 Nov 2026: the same incident, next update, with an empty Title and a new Id.
        later = status_feeds.parse_mscloud_json((STATUS / "mscloud_posts_mac_2026-11-13.json").read_bytes())
        self.assertEqual([(i["title"], i["status"]) for i in later],
                         [("Users may be unable to connect to multiple Microsoft 365 services",
                           "Service degradation")])
        self.assertNotEqual(later[0]["incident_id"], m["incident_id"])
        self.assertIn("Exchange Online", later[0]["affected"])
        with self.assertRaises(ValueError):  # no Status: a changed shape, not "nothing open"
            status_feeds.parse_mscloud_json(b'{"Id": "x", "Title": "t"}')

    def test_statuspage_starlink_empty_and_unmaintained(self):
        rss = (STATUS / "starlink_history_2026-12-03.rss").read_bytes()
        self.assertEqual(status_feeds.parse_statuspage_rss(rss), [])
        self.assertEqual(status_feeds.FEED_BY_ID["starlink"]["format"], "statuspage_rss")
        self.assertNotIn("/api/", status_feeds.FEED_BY_ID["starlink"]["url"])  # robots.txt disallows /api/
        # Its one incident, timed in EDT: Apr 21 21:12 to Apr 22 21:15 EDT.
        done = status_feeds.resolved_statuspage_rss(rss, datetime.fromisoformat("2022-04-01T00:00:00+00:00"))
        self.assertEqual([(i["incident_id"], i["started_at"], i["resolved_at"]) for i in done],
                         [("ydvm52x5j16f", "2022-04-22T01:12:00Z", "2022-04-23T01:15:00Z")])
        self.assertEqual(status_feeds.resolved_statuspage_rss(rss, datetime.fromisoformat("2026-12-01T00:00:00+00:00")), [])
        self.assertEqual(status_feeds.parse_statuspage((STATUS / "starlink_summary_2026-11-12.json").read_bytes()), [])
        hist = json.loads((STATUS / "starlink_incidents_2026-11-12.json").read_text(encoding="utf-8"))["incidents"]
        self.assertEqual([i["created_at"][:10] for i in hist], ["2022-04-21"])  # its whole history
        self.assertEqual(status_feeds.FEED_BY_ID["starlink"]["grade"], "F6")
        gh = status_feeds.parse_statuspage((STATUS / "statuspage_github_summary_2026-11-12.json").read_bytes())
        self.assertEqual([(i["title"], i["status"]) for i in gh], [("Disruption with Email Delivery", "monitoring")])
        self.assertEqual(gh[0]["started_at"], "2026-11-12T19:36:45Z")

    def test_cloudflare_keeps_its_network_not_developer_products(self):
        live = (STATUS / "cloudflare_unresolved_2026-11-13.json").read_bytes()
        # 13 Nov 2026: three open, all minor and on developer products; none is kept.
        self.assertEqual([(i["severity"], i["products"]) for i in status_feeds.parse_statuspage(live)],
                         [("minor", ["Durable Objects"]), ("minor", ["Replicate"]), ("minor", ["Workers", "Queues"])])
        self.assertEqual(status_feeds.parse_cloudflare_json(live), [])
        # Cloudflare rates network incidents minor too, so the component decides (Wayback captures).
        nov = status_feeds.parse_cloudflare_json(
            (STATUS / "cloudflare_unresolved_wayback_20261103045807.json").read_bytes())
        self.assertEqual([(i["title"], i["products"], i["started_at"]) for i in nov],
                         [("Network Performance Issues in APJC", ["Network"], "2026-11-03T04:44:12Z")])
        sep = status_feeds.parse_cloudflare_json(
            (STATUS / "cloudflare_unresolved_wayback_20260928184514.json").read_bytes())
        self.assertEqual([i["products"] for i in sep], [["Network"], ["WARP"]])  # Cloudflare One Client left out
        self.assertEqual(sep[1]["link"], "https://www.cloudflarestatus.com/incidents/9g65dxfbcjln")
        # Rated major (the live response with that one value changed; the shape is Cloudflare's own): kept whatever
        # the component.
        data = json.loads(live)
        data["incidents"][0]["impact"] = "major"
        self.assertEqual([i["title"] for i in status_feeds.parse_cloudflare_json(json.dumps(data).encode())],
                         ["Durable Objects increased error rates in North America"])
        # The names are Cloudflare's own: every core component exists on its page, and the data-centre pattern
        # matches exactly the components in its regional groups.
        summ = json.loads((STATUS / "cloudflare_summary_2026-11-13.json").read_text(encoding="utf-8"))
        comps = {c["id"]: c for c in summ["components"]}
        groups = {c["id"]: c["name"] for c in summ["components"] if c.get("group")}
        leaves = [c for c in summ["components"] if not c.get("group")]
        self.assertLessEqual(status_feeds.CLOUDFLARE_CORE, {c["name"] for c in leaves})
        self.assertIn("1.1.1.1", comps[next(c["id"] for c in leaves if c["name"] == "Recursive DNS")]["description"])
        regional = {c["name"] for c in leaves if groups.get(c["group_id"]) != "Cloudflare Sites and Services"}
        self.assertGreater(len(regional), 300)
        self.assertEqual({c["name"] for c in leaves if status_feeds.CLOUDFLARE_DC_RE.search(c["name"])}, regional)

    def test_gworkspace_reads_like_google_cloud(self):
        body = (STATUS / "gworkspace_incidents_2026-11-13.json").read_bytes()
        self.assertEqual(status_feeds.parse_gworkspace_json(body), [])  # all 32 closed on 13 Nov 2026
        data = json.loads(body)
        self.assertEqual(len(data), 32)
        for inc in data:  # the fields parse_gcp_json reads are all there
            self.assertLessEqual({"id", "begin", "end", "external_desc", "most_recent_update", "affected_products",
                                  "uri", "status_impact", "severity", "service_name"}, set(inc))
        # The incident page this link names answered 200 on 13 Nov 2026.
        self.assertEqual(status_feeds.WORKSPACE_LINK_BASE + data[0]["uri"],
                         "https://www.google.com/appsstatus/dashboard/incidents/BoKRw5LNb3Vb2NadUJRU")

    def test_apple_groups_an_outage_and_reads_pacific_time(self):
        live = (STATUS / "apple_system_status_2026-11-13.json").read_bytes()
        self.assertEqual(status_feeds.parse_apple_json(live), [])  # the 10 Nov 2026 outage, resolved
        resolved = {(s["serviceName"], e["messageId"]) for s in json.loads(live)["services"] for e in s["events"]}
        self.assertEqual(len(resolved), 8)
        # 00:10 UTC 11 Nov 2026 (Wayback), during that outage: one Outage posted on seven services, and Find My.
        raw = (STATUS / "apple_system_status_wayback_20261111001007.json").read_bytes()
        incs = {i["incident_id"]: i for i in status_feeds.parse_apple_json(raw)}
        self.assertEqual(set(incs), {"1000005965", "2000005780"})  # Apple Music and Podcasts (9 Nov) resolved
        ic = incs["1000005965"]
        self.assertEqual(ic["title"], "Outage on Game Center, Photos, iCloud Account & Sign In and 4 more")
        self.assertEqual((ic["status"], ic["severity"]), ("ongoing", "Outage"))
        self.assertEqual(ic["affected"], ["Game Center", "Photos", "iCloud Account & Sign In", "iCloud Calendar",
                                          "iCloud Contacts", "iCloud Mail", "iWork for iCloud"])
        self.assertEqual((ic["started_at"], ic["updated_at"]), ("2026-11-10T22:49:00Z", "2026-11-11T00:07:00Z"))
        self.assertEqual((incs["2000005780"]["title"], incs["2000005780"]["started_at"]),
                         ("Issue on Find My", "2026-11-10T22:50:00Z"))
        for e in (e for s in json.loads(raw)["services"] for e in s["events"]):  # Apple's wording is never kept
            self.assertNotIn(e["message"], json.dumps(list(incs.values())))
        # 24 Jun 2025 (PDT): one messageId listed as Issue on some services and Outage on others is an Outage;
        # FaceTime and iMessage are resolved though they have no endDate.
        jun = {i["incident_id"]: i for i in status_feeds.parse_apple_json(
            (STATUS / "apple_system_status_wayback_20250624202139.json").read_bytes())}
        self.assertEqual(set(jun), {"2000004700", "1000004965"})
        self.assertEqual((jun["2000004700"]["severity"], jun["2000004700"]["started_at"]),
                         ("Outage", "2025-06-24T18:36:00Z"))
        self.assertIn("iCloud Web Apps (iCloud.com)", jun["2000004700"]["affected"])
        # Upcoming maintenance is not an incident.
        self.assertEqual(status_feeds.parse_apple_json(
            (STATUS / "apple_system_status_wayback_20240720130517.json").read_bytes()), [])
        # Apple's local times read as US Pacific agree with its epoch times on every event recorded here.
        self.assertEqual(status_feeds.apple_time("11/10/2026 14:49 PST"), status_feeds._parse_time("2026-11-10T22:49:00Z"))
        self.assertEqual(status_feeds.apple_time("06/24/2025 11:36 PDT"), status_feeds._parse_time("2025-06-24T18:36:00Z"))
        self.assertIsNone(status_feeds.apple_time("11/10/2026 14:49 EST"))  # another zone: not guessed
        n = 0
        for name in ("apple_system_status_2026-11-13.json", "apple_system_status_wayback_20261111001007.json",
                     "apple_system_status_wayback_20250624202139.json",
                     "apple_system_status_wayback_20240720130517.json"):
            for e in (e for s in json.loads((STATUS / name).read_bytes())["services"] for e in s["events"]):
                self.assertEqual(status_feeds.apple_time(e["startDate"]).timestamp() * 1000, e["epochStartDate"])
                n += 1
        self.assertEqual(n, 34)

    def test_akamai_rss_open_matches_its_status_page(self):
        rss = (STATUS / "akamai_history_2026-11-13.rss").read_bytes()
        incs = {i["incident_id"]: i for i in status_feeds.parse_akamai_rss(rss)}
        # Akamai's own page, read a minute later, lists the same two as unresolved.
        page = (STATUS / "akamai_status_page_2026-11-13.html").read_text(encoding="utf-8")
        unresolved = re.findall(r'class="unresolved-incident [^"]*"[\s\S]*?href="/incidents/([a-z0-9]+)"', page)
        self.assertEqual(sorted(unresolved), ["j6wjy0jkxgfq", "m5cqzkvd7ldg"])
        self.assertEqual(set(incs), set(unresolved))
        mail, edge = incs["j6wjy0jkxgfq"], incs["m5cqzkvd7ldg"]
        self.assertEqual((mail["title"], mail["status"], mail["started_at"], mail["updated_at"], mail["updates"]),
                         ("Email Systems Widespread Outage", "investigating", "2026-11-12T20:53:00Z",
                          "2026-11-12T23:37:00Z", 3))
        # Its newest update is a plain "Update"; the status shown is the last one Akamai set.
        self.assertEqual((edge["status"], edge["started_at"], edge["updates"]),
                         ("monitoring", "2026-10-25T13:44:00Z", 4))
        self.assertEqual(mail["link"], "https://www.akamaistatus.com/incidents/j6wjy0jkxgfq")
        # Customer Security Advisories: four in the feed, all resolved. One set back to open (that one status word
        # changed; the feed is otherwise Akamai's own) is still left out.
        text = rss.decode("utf-8")
        self.assertEqual(text.count("<title>Customer Security Advisory"), 4)
        head, sep, tail = text.partition("<title>Customer Security Advisory")
        reopened = (head + sep + tail.replace("&lt;strong&gt;Resolved&lt;/strong&gt;",
                                              "&lt;strong&gt;Update&lt;/strong&gt;", 1)).encode("utf-8")
        self.assertEqual(len(status_feeds.parse_statuspage_rss(reopened)), 3)
        self.assertEqual(set(i["incident_id"] for i in status_feeds.parse_akamai_rss(reopened)), set(unresolved))
        with self.assertRaises(ValueError):  # updates that can't be read: a changed shape, not "nothing open"
            status_feeds.parse_statuspage_rss(b"<rss><channel><item><title>x</title><description>&lt;p&gt;y"
                                              b"&lt;/p&gt;</description></item></channel></rss>")

    def test_zoom_rss_skips_maintenance_and_matches_summary(self):
        rss = (STATUS / "zoom_history_2026-11-13.rss").read_bytes()
        incs = status_feeds.parse_statuspage_rss(rss)
        # Zoom's summary.json, read a minute earlier, listed the same one open incident.
        summ = status_feeds.parse_statuspage((STATUS / "zoom_summary_2026-11-13.json").read_bytes())
        self.assertEqual([i["incident_id"] for i in incs], [i["incident_id"] for i in summ])
        self.assertEqual([i["incident_id"] for i in incs], ["8n4n9nsqcl33"])
        z = incs[0]
        self.assertEqual((z["status"], z["started_at"]), ("identified", "2026-11-12T19:24:00Z"))  # 11:24 PST
        self.assertEqual(summ[0]["started_at"], "2026-11-12T19:24:50Z")  # the same minute
        # 20 of the 25 items are maintenance notices (Scheduled, In progress, Completed), none listed; of the 5
        # incidents, 4 are resolved.
        items = re.findall(r"<item>[\s\S]*?</item>", rss.decode("utf-8"))
        self.assertEqual(len(items), 25)
        self.assertEqual(sum("THIS IS A SCHEDULED EVENT" in it or "&lt;strong&gt;Completed" in it for it in items), 20)
        self.assertEqual(sum("&lt;strong&gt;Resolved" in it for it in items), 4)

    def test_slack_open_is_active(self):
        cur = (STATUS / "slack_current_2026-11-13.json").read_bytes()
        self.assertEqual(json.loads(cur)["status"], "ok")
        self.assertEqual(status_feeds.parse_slack_json(cur), [])
        hist = json.loads((STATUS / "slack_history_2026-11-13.json").read_text(encoding="utf-8"))
        self.assertEqual({(i["type"], i["status"]) for i in hist}, {("incident", "resolved")})
        # No capture with an open Slack incident exists, so the newest real one (11 Nov 2026) goes into the real
        # current envelope; resolved it lists nothing, and as "active" (Slack's documented open status) it is open.
        env = json.loads(cur)
        env["active_incidents"] = [hist[0]]
        self.assertEqual(status_feeds.parse_slack_json(json.dumps(env).encode()), [])
        env["active_incidents"] = [{**hist[0], "status": "active"}]
        (s,) = status_feeds.parse_slack_json(json.dumps(env).encode())
        self.assertEqual((s["title"], s["severity"], s["started_at"], s["updated_at"]),
                         ("Trouble loading Slack and saving changes.", "incident", "2026-11-11T15:24:01Z",
                          "2026-11-11T18:58:05Z"))
        self.assertEqual(s["link"], "https://slack-status.com/2026-11/b8bb993128ac94f5")
        self.assertIn("Messaging", s["affected"])
        with self.assertRaises(ValueError):
            status_feeds.parse_slack_json(b'{"status": "ok"}')

    def test_every_feed_is_registered(self):
        srcs = {x["id"]: x for x in json.loads((ROOT / "doctrine" / "sources.json").read_text(encoding="utf-8"))["sources"]}
        for f in status_feeds.FEEDS:
            self.assertIn(f["provider"], status_feeds.PROVIDER_LABELS, f["id"])
            self.assertIn(f["format"], status_feeds.PARSERS, f["id"])
            self.assertEqual((srcs[f["source_id"]]["url"], srcs[f["source_id"]]["grade"]), (f["url"], f["grade"]))
        page = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
        for lbl in set(status_feeds.PROVIDER_LABELS.values()) - {"Salesforce"}:
            self.assertIn(lbl, page)

    def test_feed_with_a_dtd_is_refused(self):
        with self.assertRaises(ValueError):
            status_feeds.parse_azure_rss(b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "x">]><rss>&a;</rss>')

    def test_failed_feed_is_listed_not_filled(self):
        incs, feeds_read, problems = status_feeds.fetch_status_feeds(fetch=status_fetch(LIVE_FEEDS, fail=("azure",)))
        st = {f["id"]: f for f in feeds_read}
        self.assertEqual((st["azure"]["read"], st["azure"]["open"]), (False, None))
        self.assertEqual((st["aws"]["read"], st["aws"]["open"]), (True, 2))
        self.assertEqual((st["gcp"]["open"], st["starlink"]["open"]), (0, 0))
        self.assertEqual([p["feed"] for p in problems], ["azure"])
        self.assertEqual(st["m365"]["open"], 1)
        self.assertEqual({k: st[k]["open"] for k in ("cloudflare", "gworkspace", "apple", "akamai", "slack", "zoom", "github",
                                                     "viasat-mss")},
                         {"cloudflare": 0, "gworkspace": 0, "apple": 0, "akamai": 2, "slack": 0, "zoom": 1, "github": 0,
                          "viasat-mss": 0})
        self.assertEqual({i["feed"] for i in incs}, {"aws", "m365", "akamai", "zoom"})


class TestProviderNoteTier(unittest.TestCase):
    # Start and last-update times of notices the providers left open in December 2026.
    NOTICES = [("akamai", "pzz0wgbr70h6", "2026-12-20T14:16:00Z", "2026-12-20T14:16:00Z"),
               ("akamai", "vmj2bszgktcj", "2026-12-14T17:04:00Z", "2026-12-14T18:14:00Z"),
               ("akamai", "3kbxzql2y9hv", "2026-12-10T15:36:00Z", "2026-12-11T15:53:00Z"),
               ("cloudflare", "qknwl1v68721", "2026-12-18T07:25:49Z", "2026-12-21T15:35:44Z")]

    def _tiers(self, generated):
        incs = [{"feed": f, "provider": f, "incident_id": i, "title": i, "status": "investigating",
                 "started_at": s, "updated_at": u, "link": "https://example.invalid/"}
                for f, i, s, u in self.NOTICES if u <= generated]
        feats = feed._provider_features({"provider_incidents": status_feeds.mark_quiet(incs, generated)},
                                        generated, generated, "actual")
        return {f["properties"]["id"].rsplit(":", 1)[1]: f["properties"]["tier"] for f in feats}

    def test_replay_of_21_to_27_december_drops_standing_notices(self):
        for day in range(23, 28):
            self.assertEqual(set(self._tiers(f"2026-12-{day}T12:00:00Z").values()), {"routine"}, day)
        self.assertEqual(self._tiers("2026-12-21T16:00:00Z")["qknwl1v68721"], "anomaly")  # updated that hour
        self.assertEqual(self._tiers("2026-12-21T16:00:00Z")["pzz0wgbr70h6"], "routine")

    def test_an_outage_the_provider_is_still_updating_stays_an_anomaly(self):
        incs, _, _ = status_feeds.fetch_status_feeds(fetch=status_fetch(LIVE_FEEDS))
        m365 = [i for i in incs if i["feed"] == "m365"]
        feats = feed._provider_features(
            {"provider_incidents": status_feeds.mark_quiet(m365, "2026-11-12T21:30:00Z")},
            "2026-11-12T21:30:00Z", "2026-11-13T21:30:00Z", "actual")
        self.assertEqual({f["properties"]["tier"] for f in feats}, {"anomaly"})


class TestProviderFeed(unittest.TestCase):
    def _snap(self, feeds=None):
        asn_recs, _ = asn_watch.fetch_asn_watch(KPUNET, fetch=asn_fetch(ASN_EVENTS), now=ASN_EVENTS["now"])
        incs, feeds_read, _ = status_feeds.fetch_status_feeds(fetch=status_fetch(feeds or LIVE_FEEDS))
        raw = {"mode": "live", "generated_at": "2026-11-12T21:30:00Z", "raw_outages": [], "raw_ooni": [],
               "raw_tips": [], "asn_watch": asn_recs, "provider_incidents": incs, "provider_feeds": feeds_read}
        return blackout_cli.build_snapshot(raw)

    def test_provider_items_are_observations_and_lint(self):
        snap = self._snap()
        self.assertEqual(len(snap["asn_watchlist"]), 5)
        fc = feed.build_feed(snap)
        self.assertEqual(lint_errors(fc), {})
        prov = [f["properties"] for f in fc["features"] if f["properties"].get("warning_problem_id") == "BO-WP-3"]
        self.assertEqual(sorted(p["indicator_id"] for p in prov), ["BO-IND-6"] + ["BO-IND-7"] * 6 + ["BO-IND-8"])
        for p in prov:  # an incident its provider hasn't updated in a day is routine, not an anomaly
            quiet = p["indicator_id"] == "BO-IND-7" and "no update in" in p["summary"]
            self.assertEqual((p["kind"], p["tier"], p["direction"], p["status_class"]),
                             ("observation", "routine" if quiet else "anomaly", "neutral", "reported"))
            self.assertNotIn("probability", p)
            self.assertIn("baseline_ref", p)
        aws = [p for p in prov if p["indicator_id"] == "BO-IND-7" and p["sources"][0]["id"] == "aws-health"]
        self.assertEqual({p["title"] for p in aws},
                         {"AWS: Increased Error Rates (me-central-1) (open; no update in 58 days)",
                          "AWS: Increased Error Rates (me-south-1) (open; no update in 58 days)"})
        for p in aws:
            self.assertIn("does not assess its cause", p["summary"])
            self.assertEqual(p["sources"][0]["publisher"], "Amazon Web Services")
            self.assertEqual(p["sources"][0]["id"], "aws-health")
            self.assertTrue(p["sources"][0]["url"].startswith("https://"))
        net = next(p for p in prov if p["indicator_id"] == "BO-IND-6")
        self.assertEqual(net["id"], "blackout:provider-net:as32204:2026-11-11T23")
        self.assertIn("BO-H-3D", net["summary"])
        ms = next(p for p in prov if p["indicator_id"] == "BO-IND-7" and p["sources"][0]["id"] == "m365-status")
        self.assertEqual(ms["title"],
                         "Microsoft 365: Users may be unable to connect to multiple Microsoft 365 services")
        self.assertIn("Exchange Online", ms["summary"])
        self.assertEqual(ms["sources"][0]["url"], "https://status.cloud.microsoft/")
        # 12 Nov 2026: Akamai's email incident (20:53 UTC, which Akamai tied to the Microsoft Outlook outage) and
        # Zoom's Microsoft-integrations degradation (19:24 UTC) began 89 min apart: BO-IND-8, an observation.
        conc = snap["provider_concurrency"]
        self.assertEqual((conc["providers"], conc["provider_labels"]), (["akamai", "zoom"], ["Akamai", "Zoom"]))
        self.assertEqual((conc["window_start"], conc["window_end"]), ("2026-11-12T19:24:00Z", "2026-11-12T20:53:00Z"))
        self.assertIsNone(conc["caution"])
        ak = next(p for p in prov if p["indicator_id"] == "BO-IND-7" and p["sources"][0]["id"] == "akamai-status")
        self.assertEqual(ak["sources"][0]["url"], "https://www.akamaistatus.com/incidents/j6wjy0jkxgfq")
        self.assertEqual(ak["ncf"], ["provide_internet_content_services"])

    def test_archived_open_incidents_lint(self):
        feeds = {**LIVE_FEEDS, "gcp": "gcp_incidents_wayback_20250612200641.json",
                 "azure": "azure_feed_wayback_20240730171154.rss"}
        fc = feed.build_feed(self._snap(feeds))
        self.assertEqual(lint_errors(fc), {})
        ids = [f["properties"]["id"] for f in fc["features"]]
        self.assertIn("blackout:provider-status:gcp:ow5i3ppk96rdumcb1ssw", ids)
        self.assertIn("blackout:provider-status:azure:"
                      "network-infrastructure-issues-accessing-a-subset-of-microsoft-services", ids)

    def test_archived_apple_and_cloudflare_incidents_lint(self):
        feeds = {**LIVE_FEEDS, "apple": "apple_system_status_wayback_20261111001007.json",
                 "cloudflare": "cloudflare_unresolved_wayback_20261103045807.json"}
        fc = feed.build_feed(self._snap(feeds))
        self.assertEqual(lint_errors(fc), {})
        by = {f["properties"]["id"]: f["properties"] for f in fc["features"]}
        ap = by["blackout:provider-status:apple:1000005965"]
        self.assertEqual(ap["title"], "Apple: Outage on Game Center, Photos, iCloud Account & Sign In and 4 more")
        self.assertIn("iCloud Mail", ap["summary"])
        self.assertIn("Terms of Use", ap["sources"][0]["licence"])  # Apple's terms, not "no licence stated"
        cf = by["blackout:provider-status:cloudflare:j25w3rpv45gs"]
        self.assertEqual(cf["title"], "Cloudflare: Network Performance Issues in APJC")
        self.assertEqual(cf["ncf"], ["provide_internet_routing", "provide_internet_content_services"])
        self.assertEqual(cf["sources"][0]["licence"], "No licence stated; title, times, affected areas and link only")

    def test_concurrency_needs_two_providers_within_two_hours(self):
        # Internal logic on records already parsed; the onset times are set by hand.
        def drop(provider, start):
            return {"provider": provider, "label": provider.title(), "asn": "AS1", "indicator_id": "BO-IND-6",
                    "window_start": start}

        def inc(provider, start, feed_id):
            return {"provider": provider, "provider_label": provider.title(), "title": "x", "feed": feed_id,
                    "started_at": start, "link": "https://example.invalid/"}
        gen = "2026-11-12T22:00:00Z"
        old_aws = inc("amazon", "2026-03-01T12:51:25Z", "aws")
        self.assertIsNone(status_feeds.concurrency([drop("google", "2026-11-12T10:00:00Z")], [old_aws], gen))
        self.assertIsNone(status_feeds.concurrency(
            [drop("google", "2026-11-12T10:00:00Z"), drop("google", "2026-11-12T10:30:00Z")], [], gen))
        c = status_feeds.concurrency([drop("amazon", "2026-11-12T10:00:00Z"), drop("google", "2026-11-12T20:00:00Z")],
                                     [inc("microsoft", "2026-11-12T11:30:00Z", "azure"), old_aws], gen)
        self.assertEqual(c["providers"], ["amazon", "microsoft"])
        self.assertEqual(c["provider_labels"], ["Amazon", "Microsoft"])
        self.assertEqual((c["window_start"], c["window_end"]), ("2026-11-12T10:00:00Z", "2026-11-12T11:30:00Z"))
        self.assertIsNone(c["caution"])  # Azure reported an incident, so not IODA alone
        ioda_only = status_feeds.concurrency(
            [drop("amazon", "2026-11-12T10:00:00Z"), drop("microsoft", "2026-11-12T10:30:00Z")], [], gen)
        self.assertIn("BO-H-3D", ioda_only["caution"])
        snap = self._snap()
        snap["provider_concurrency"] = c
        fc = feed.build_feed(snap)
        self.assertEqual(lint_errors(fc), {})
        p = next(f["properties"] for f in fc["features"] if f["properties"].get("indicator_id") == "BO-IND-8")
        self.assertEqual((p["kind"], p["hypothesis_id"], p["direction"]), ("observation", "BO-H-3C", "neutral"))
        self.assertIn("don't by themselves show a shared cause", p["summary"])


RADAR = ROOT / "tests" / "fixtures" / "radar"
RADAR_NOW = "2026-11-13T00:50:00Z"     # just after the responses were recorded
RADAR_EARLY = "2026-11-08T12:00:00Z"   # while the Ukraine annotation was open


def radar_fetch(fail: tuple = (), anomalies: str = "traffic_anomalies_verified_7d_2026-11-13.json",
                annotations: str = "annotations_outages_7d_2026-11-13.json"):
    """Serve recorded Radar responses by endpoint; endpoints named in fail raise like a network error."""
    files = {radar.OUTAGES_URL: ("annotations", annotations),
             radar.ANOMALIES_URL: ("anomalies", anomalies)}

    def fetch(url: str) -> dict:
        key, name = files[url]
        if key in fail:
            raise OSError(f"radar {key} down")
        return json.loads((RADAR / name).read_text(encoding="utf-8"))
    return fetch


def _utc(iso: str):
    return radar._t(iso)


class TestRadar(unittest.TestCase):
    def _rate_limited(self, answers):
        """Run radar._get against a fake opener that answers 429 (with an optional Retry-After) before a body."""
        import email.message
        import os
        import urllib.error
        from unittest import mock
        calls, waits = [], []

        class Body:
            def __init__(self, data): self.data = data
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n=-1): return self.data

        def opener(req, timeout=None):
            calls.append(req.full_url)
            a = answers[len(calls) - 1]
            if isinstance(a, int):
                raise urllib.error.HTTPError(req.full_url, a, "Too Many Requests", email.message.Message(), None)
            if isinstance(a, str):
                hdrs = email.message.Message()
                hdrs["Retry-After"] = a
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", hdrs, None)
            return Body(json.dumps(a).encode())

        with mock.patch.dict(os.environ, {radar.TOKEN_ENV: "test-token"}):
            try:
                return radar._get("https://example.test/radar", opener=opener, sleep=waits.append), calls, waits
            except urllib.error.HTTPError as exc:
                return exc, calls, waits

    def test_rate_limit_is_retried(self):
        # 14 Nov 2026, 13:46 UTC: anomalies and route leaks answered 429 and the run listed two problems.
        got, calls, waits = self._rate_limited([429, "7", {"success": True}])
        self.assertEqual(got, {"success": True})
        self.assertEqual(len(calls), 3)
        self.assertEqual(waits, [radar.RETRY_PAUSES_S[0], 7.0])  # Radar's own Retry-After wins when it gives seconds
        got, calls, waits = self._rate_limited(["600", {"success": True}])
        self.assertEqual(waits, [radar.RETRY_MAX_WAIT_S])

    def test_rate_limit_gives_up_and_other_errors_are_not_retried(self):
        got, calls, waits = self._rate_limited([429, 429, 429, 429])
        self.assertEqual((getattr(got, "code", None), len(calls), waits), (429, 4, list(radar.RETRY_PAUSES_S)))
        got, calls, waits = self._rate_limited([403])
        self.assertEqual((getattr(got, "code", None), len(calls), waits), (403, 1, []))

    def test_recent_window_and_verified_only(self):
        r, problems = radar.fetch_radar(fetch=radar_fetch(), now=_utc(RADAR_NOW))
        self.assertEqual(problems, [])
        self.assertEqual(r["read"], {"annotations": True, "anomalies": True})
        self.assertEqual(r["annotations"], [])  # Ukraine (8 Nov) and Claro Dominicana (6 Nov) ended over 72 h before
        got = [(a["uuid"][:8], a["asn"], a["country"], a["end"]) for a in r["anomalies"]]
        self.assertEqual(got, [("5e240406", 15378, "RU", None),
                               ("7a4b565a", 15378, "RU", "2026-11-10T04:00:00Z"),
                               ("8ddd8f4a", 48492, "IQ", None)])
        # The unfiltered response holds UNVERIFIED ones too (Algeria AS327712, a second Tele2 record); never kept.
        r_all, _ = radar.fetch_radar(fetch=radar_fetch(anomalies="traffic_anomalies_all_7d_2026-11-13.json"),
                                     now=_utc(RADAR_NOW))
        self.assertEqual([a["uuid"] for a in r_all["anomalies"]], [a["uuid"] for a in r["anomalies"]])

    def test_annotations_cause_and_hypothesis(self):
        r, _ = radar.fetch_radar(fetch=radar_fetch(), now=_utc(RADAR_EARLY))
        self.assertEqual([(a["radar_id"], a["cause"], a["type"]) for a in r["annotations"]],
                         [("1748", "POWER_OUTAGE", "REGIONAL"), ("1747", "TECHNICAL_PROBLEM", "NETWORK")])
        # Claro Dominicana's anomaly carries outageId 1747, so the annotation stands for it.
        self.assertNotIn(6400, [a["asn"] for a in r["anomalies"]])
        mx = next(a for a in r["anomalies"] if a["asn"] == 28548)
        self.assertEqual(mx["asn_name"], "izzi telecom")  # Radar's "izzi telecom (AS28548)", AS number not repeated
        raw = {"mode": "live", "generated_at": RADAR_EARLY, "raw_outages": [], "raw_ooni": [], "raw_tips": [],
               "radar": r}
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        items = {f["properties"]["id"]: f for f in fc["features"]}
        ua = items["blackout:radar-outage:1748"]["properties"]
        self.assertEqual(ua["title"], "Dnipropetrovsk, Ukraine: power outage, regional (Cloudflare Radar)")
        self.assertEqual((ua["kind"], ua["status_class"], ua["indicator_id"], ua["hypothesis_id"], ua["direction"]),
                         ("observation", "reported", "BO-IND-9", "BO-H-1B", "supports"))
        self.assertIn("Russian strikes on energy infrastructure", ua["summary"])
        self.assertEqual(ua["requirement_ids"], ["BO-PIR-1", "BO-PIR-7"])  # a power cause also answers the power PIR
        self.assertEqual(ua["sources"][0]["url"], "https://x.com/CloudflareRadar/status/2119759535682535615")
        self.assertIn("CC BY-NC 4.0", ua["sources"][0]["licence"])
        do = items["blackout:radar-outage:1747"]["properties"]
        self.assertEqual(do["title"], "Dominican Republic, AS6400 Claro Dominicana: technical problem, network (Cloudflare Radar)")
        self.assertEqual((do["hypothesis_id"], do["direction"]), ("BO-H-1A", "refutes"))  # a fault, not an order
        ga_uuid = next(a["uuid"] for a in r["anomalies"] if a["country"] == "GA")
        ga = items[f"blackout:radar-anomaly:{ga_uuid}"]["properties"]
        self.assertEqual((ga["indicator_id"], ga["hypothesis_id"], ga["direction"]), ("BO-IND-10", "BO-H-1A", "neutral"))
        self.assertEqual(ga["sources"][0]["url"], "https://radar.cloudflare.com/ga")

    def test_a_platform_outage_names_no_place_and_says_so(self):
        # Recorded 02:42 UTC 14 Nov 2026: Microsoft 365 (1749, PLATFORM, no locations) open; Ukraine (1748) ended 8 Nov.
        r, problems = radar.fetch_radar(fetch=radar_fetch(annotations="annotations_outages_7d_2026-11-14.json"),
                                        now=_utc("2026-11-14T02:42:00Z"))
        self.assertEqual(problems, [])
        self.assertEqual([(a["radar_id"], a["type"], a["countries"], a["end"]) for a in r["annotations"]],
                         [("1749", "PLATFORM", [], None)])
        raw = {"mode": "live", "generated_at": "2026-11-14T02:42:00Z", "raw_outages": [], "raw_ooni": [],
               "raw_tips": [], "radar": r}
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        ms = next(f for f in fc["features"] if f["properties"]["id"] == "blackout:radar-outage:1749")
        self.assertEqual(ms["properties"]["title"],
                         "Platform outage, no place named: technical problem (Cloudflare Radar)")
        self.assertIsNone(ms["geometry"])
        self.assertIn("Microsoft 365", ms["properties"]["summary"])
        page = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        self.assertIn(f'"{feed.PLATFORM_WHERE}"', page)  # the page says it the same way
        self.assertNotIn("(a.countries || []).join(\", \")}: ", page)  # no title that can start with ':'

    def test_an_outage_named_by_network_only_takes_the_networks_country_and_says_so(self):
        # Recorded 20 Nov 2026 (tests/fixtures/trends): 1752 names no location, only AS15796 (SALT-CH), whose
        # asnsDetails location is CH. It was published as "Location not given, AS15796" before the network's country was used.
        import gzip
        data = json.loads(gzip.open(ROOT / "tests" / "fixtures" / "trends" / "radar_outages.json.gz", "rt",
                                    encoding="utf-8").read())
        anns = radar.parse_outages(data, _utc("2026-11-19T00:00:00Z"))
        salt = next(a for a in anns if a["radar_id"] == "1752")
        self.assertEqual((salt["countries"], salt["country_basis"], salt["asn_names"]),
                         (["CH"], "network", {"15796": "SALT-CH"}))
        own = [a for a in anns if a["country_basis"] == "location"]
        self.assertTrue(own)
        ms = next((a for a in anns if a["radar_id"] == "1749"), None)  # platform outage, no network: still no place
        if ms:
            self.assertEqual((ms["countries"], ms["country_basis"]), ([], None))
        r = {"annotations": [salt], "anomalies": [], "read": {"annotations": True, "anomalies": True},
             "recent_hours": radar.RECENT_HOURS}
        raw = {"mode": "live", "generated_at": "2026-11-19T00:00:00Z", "raw_outages": [], "raw_ooni": [],
               "raw_tips": [], "radar": r}
        fc = feed.build_feed(blackout_cli.build_snapshot(raw))
        self.assertEqual(lint_errors(fc), {})
        p = next(f for f in fc["features"] if f["properties"]["id"] == "blackout:radar-outage:1752")["properties"]
        self.assertEqual(p["subject_id"], "blackout:radar-outage:1752")  # COP's ledger key is unchanged
        self.assertEqual((p["countries"], p["place_basis"]), (["CH"], "named"))
        self.assertTrue(p["title"].startswith("Switzerland (network's country), AS15796 SALT-CH:"), p["title"])
        self.assertIn("not a measured place", p["summary"])
        # Trends place it the same way.
        from blackout import trends
        self.assertEqual(trends._radar_countries(next(a for a in data["result"]["annotations"] if str(a["id"]) == "1752")),
                         ["CH"])

    def test_unread_endpoint_and_missing_token(self):
        r, problems = radar.fetch_radar(fetch=radar_fetch(fail=("anomalies",)), now=_utc(RADAR_NOW))
        self.assertEqual((r["read"]["anomalies"], r["anomalies"]), (False, []))
        self.assertEqual([p["endpoint"] for p in problems], ["anomalies"])
        with mock.patch.dict("os.environ", {radar.TOKEN_ENV: ""}):
            r, problems = radar.fetch_radar(now=_utc(RADAR_NOW))  # no token: nothing is fetched at all
        self.assertEqual(r["read"], {"annotations": False, "anomalies": False})
        self.assertTrue(all("CLOUDFLARE_RADAR_TOKEN is not set" in p["error"] for p in problems))


class TestCollect(unittest.TestCase):
    def test_last_iaea_reading_comes_from_the_last_live_snapshot_only(self):
        last = json.loads(ZNPP_LAST)
        for snap, want in (({"mode": "live", "znpp": last}, last), ({"mode": "live", "znpp": None, "znpp_last_good": last}, last),
                           ({"mode": "seed", "znpp": last}, None), ({"mode": "live", "znpp": None}, None)):
            with mock.patch.object(blackout_cli, "_published_json", return_value=snap):
                self.assertEqual(blackout_cli.previous_znpp(), want)
        with mock.patch.object(blackout_cli, "_published_json", side_effect=OSError("down")):
            self.assertIsNone(blackout_cli.previous_znpp())

    def test_page_words_a_failed_read_plainly_and_counts_in_plain_plurals(self):
        app = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        for old in ("problem(s)", "update(s)"):
            self.assertNotIn(old, app)
        self.assertIn('${listWords(main)} could not be read in this run', app)
        self.assertIn('plural(i.updates, "update")', app)
        self.assertIn("S.snap.znpp_last_good ? znppLastGood(S.snap.znpp_last_good)", app)
        self.assertIn(".map((p) => plainError(p.error))", app)
        self.assertNotIn("too coarse to flag:", (ROOT / "blackout" / "satcom.py").read_text(encoding="utf-8"))

    @mock.patch.object(blackout_cli.satcom, "fetch_traffic", side_effect=OSError("satcom down"))
    @mock.patch.object(blackout_cli.netblocks, "fetch", side_effect=OSError("bluesky appview down"))
    def test_live_collect_never_falls_back_to_seed(self, _netblocks, _satcom):
        tmp = Path(tempfile.mkdtemp())
        try:
            with mock.patch.object(blackout_cli, "ROOT", tmp), \
                    mock.patch.object(ioda, "fetch_ioda_live", side_effect=OSError("ioda down")), \
                    mock.patch.object(ooni, "fetch_ooni_live", side_effect=OSError("ooni down")), \
                    mock.patch.object(asn_watch, "fetch_asn_watch", side_effect=OSError("ioda asn down")), \
                    mock.patch.object(status_feeds, "fetch_status_feeds", side_effect=OSError("feeds down")), \
                    mock.patch.object(radar, "fetch_radar", side_effect=OSError("radar down")),                     mock.patch.object(bgp, "fetch_bgp", side_effect=OSError("radar bgp down")),                     mock.patch.object(iaea, "fetch_znpp", side_effect=OSError("iaea down")),                     mock.patch.object(stop, "fetch_stop", side_effect=OSError("sheet down")), mock.patch.object(odin, "fetch_odin", side_effect=OSError("odin down")), mock.patch.object(blackmarble, "fetch_blackmarble", side_effect=OSError("nasa down")), mock.patch.object(blackout_cli, "previous_nights", return_value=None), mock.patch.object(citizenlab, "fetch_testlists", side_effect=OSError("github down")), mock.patch.object(eia, "fetch_eia", side_effect=OSError("eia down")), \
                    mock.patch.multiple(blackout_cli, previous_eia_hours=mock.Mock(return_value=None), previous_ioda=mock.Mock(return_value=None),
                                        previous_trends=mock.Mock(return_value=None),
                                        previous_netblocks=mock.Mock(return_value=None),
                                        previous_znpp=mock.Mock(return_value=json.loads(ZNPP_LAST))), \
                    mock.patch.object(faa, "fetch_faa", side_effect=OSError("faa down")),                     mock.patch.object(bluesky, "fetch_bluesky", side_effect=OSError("bluesky down")),                     mock.patch.object(blackout_cli, "previous_gdelt_counts", return_value=None),                     mock.patch.object(gdelt, "fetch_gdelt", side_effect=OSError("gdelt down")),                     mock.patch.object(blackout_cli.trends, "fetch", side_effect=OSError("trends down")):
                snap = blackout_cli.collect(live=True)
            self.assertEqual(snap["mode"], "live")
            self.assertEqual((snap["outages"], snap["censorship"], snap["corridor_alerts"]), ([], [], []))
            self.assertEqual((snap["asn_watch"], snap["provider_incidents"], snap["provider_feeds"]), ([], [], []))
            self.assertIsNone(snap["provider_concurrency"])
            self.assertEqual({p["source"] for p in snap["collection"]["problems"]},
                             {"ioda", "ooni", "tips", "ioda-asn", "ioda-region", "status", "radar", "radar:bgp", "iaea", "stop", "odin", "blackmarble", "eia", "citizenlab",
                              "faa", "bluesky", "gdelt", "trends", "netblocks", "satcom"})
            self.assertIsNone(snap["satcom"]["traffic"])            # the register is shown; no traffic read
            self.assertEqual(len(snap["satcom"]["networks"]), 117)
            self.assertIsNone(snap["radar"])
            self.assertIsNone(snap["bgp"])
            self.assertIsNone(snap["znpp"])
            # The failed IAEA read keeps the last published reading for the page, dated, and no feed item from it.
            self.assertEqual(snap["znpp_last_good"], json.loads(ZNPP_LAST))
            self.assertFalse(any("znpp" in (f["properties"].get("id") or "")
                                 for f in feed.build_feed(snap)["features"]))
            self.assertIsNone(snap["stop"])
            self.assertIsNone(snap["odin"])
            self.assertIsNone(snap["nightlights"])
            self.assertIsNone(snap["testlists"])
            self.assertIsNone(snap.get("eia"))
            self.assertIsNone(snap["faa"])
            self.assertIsNone(snap["bluesky"])
            self.assertIsNone(snap["gdelt"])
            self.assertIsNone(snap["netblocks"])
            self.assertFalse((tmp / "data" / "netblocks.json").exists())
            self.assertFalse((tmp / "data" / gdelt.CARRY_NAME).exists())  # nothing read, nothing carried
            self.assertTrue((tmp / "data" / "snapshot.json").exists())
            self.assertFalse((tmp / "data" / eia.CARRY_NAME).exists())  # no hours read, none carried
        finally:
            shutil.rmtree(tmp, ignore_errors=True)



class SourceBudgetTests(unittest.TestCase):
    """A source that never answers is let go at its time budget and listed as a problem."""

    def tearDown(self):
        blackout_cli.LET_GO.clear()  # main() exits at once when a source was let go; tests never reach it

    def test_a_source_that_never_answers_is_let_go(self):
        never = threading.Event()
        budget = blackout_cli._Budget(total_s=30, per_source_s=0.2)
        with self.assertRaises(blackout_cli.SourceTimeout) as cm:
            budget.run("netblocks", never.wait, 5)
        self.assertIn("time budget", str(cm.exception))
        self.assertLess(budget.seconds["netblocks"], 2)
        self.assertEqual(budget.run("faa", lambda x: x * 2, 21), 42)  # the next source still runs
        self.assertIn("faa", budget.seconds)
        self.assertEqual(blackout_cli.LET_GO, ["netblocks"])
        never.set()

    def test_errors_pass_through_and_a_spent_collection_starts_nothing(self):
        budget = blackout_cli._Budget(total_s=0.3, per_source_s=10)
        with self.assertRaises(OSError):
            budget.run("ioda", mock.Mock(side_effect=OSError("ioda down")))
        hold = threading.Event()
        with self.assertRaises(blackout_cli.SourceTimeout):
            budget.run("radar", hold.wait, 5)  # cut at what the collection had left, not its own 10 s
        with self.assertRaises(blackout_cli.SourceTimeout) as cm:
            budget.run("trends", lambda: "never called")
        self.assertIn("not started", str(cm.exception))
        self.assertEqual(budget.seconds["trends"], 0.0)
        hold.set()

    def test_live_collect_lists_a_hung_source_and_carries_on(self):
        hang = threading.Event()
        tmp = Path(tempfile.mkdtemp())
        down = [(ioda, "fetch_ioda_live"), (ooni, "fetch_ooni_live"), (asn_watch, "fetch_asn_watch"),
                (status_feeds, "fetch_status_feeds"), (radar, "fetch_radar"), (bgp, "fetch_bgp"),
                (iaea, "fetch_znpp"), (stop, "fetch_stop"), (odin, "fetch_odin"), (blackmarble, "fetch_blackmarble"),
                (citizenlab, "fetch_testlists"), (eia, "fetch_eia"), (faa, "fetch_faa"), (bluesky, "fetch_bluesky"),
                (gdelt, "fetch_gdelt"), (blackout_cli.trends, "fetch"), (blackout_cli.satcom, "fetch_traffic")]
        try:
            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(blackout_cli, "ROOT", tmp))
                stack.enter_context(mock.patch.object(blackout_cli, "SOURCE_BUDGET_S", 0.3))
                for mod, name in down:
                    stack.enter_context(mock.patch.object(mod, name, side_effect=OSError(f"{name} down")))
                for name in ("previous_ioda", "previous_nights", "previous_eia_hours", "previous_gdelt_counts", "previous_trends",
                             "previous_netblocks", "previous_znpp"):
                    stack.enter_context(mock.patch.object(blackout_cli, name, return_value=None))
                stack.enter_context(mock.patch.object(blackout_cli.netblocks, "fetch",
                                                      side_effect=lambda: hang.wait(5)))
                snap = blackout_cli.collect(live=True)
            nb = [p for p in snap["collection"]["problems"] if p["source"] == "netblocks"]
            self.assertEqual(len(nb), 1)
            self.assertIn("SourceTimeout", nb[0]["error"])
            self.assertIsNone(snap["netblocks"])
            self.assertFalse((tmp / "data" / "netblocks.json").exists())
            self.assertIn("trends", {p["source"] for p in snap["collection"]["problems"]})  # ran after it
            self.assertLess(snap["collection"]["seconds"]["netblocks"], 2)
        finally:
            hang.set()
            shutil.rmtree(tmp, ignore_errors=True)


class DurationTextTests(unittest.TestCase):
    """Durations read at a glance (design review of 13 Nov 2026: Seychelles showed "for 3376 min")."""

    def test_minutes_hours_days(self):
        from blackout.ioda import duration_text
        cases = {45: "45 min", 60: "1 h", 75: "1 h 15 min", 599: "9 h 59 min", 600: "10 h", 3376: "56 h",
                 4320: "3 d", 4380: "3 d 1 h"}
        for minutes, text in cases.items():
            self.assertEqual(duration_text(minutes), text)

    def test_page_formats_durations_the_same_way(self):
        js = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function durText(minutes)", js)
        self.assertNotIn("duration_minutes} min", js)


class TestTelescopeCard(unittest.TestCase):
    """The page counts the telescope-side event once, however many countries' darknet dipped."""

    def test_the_folded_dips_count_once_and_other_outages_stay(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        outages = [{"country": "SE", "single_signal": "merit-nt"}, {"country": "NL", "single_signal": "merit-nt"},
                   {"country": "NL", "single_signal": None}, {"country": "TN", "single_signal": "merit-nt"}]
        code = (js[js.index("function outageSplit("):js.index("function setCount(")]
                + f"const o = {json.dumps(outages)}; const a = outageSplit(o, {{countries: ['SE', 'NL']}});"
                + "console.log(JSON.stringify([a.count, a.folded.length, a.shown.length, outageSplit(o, null).count]));")
        out = subprocess.run([node, "-e", code], capture_output=True, text=True, check=True, encoding="utf-8").stdout
        self.assertEqual(json.loads(out), [3, 2, 2, 4])


class TestUnreadSources(unittest.TestCase):
    """A source that failed whole reads as not read, never as nothing found. On 13-14 Dec 2026 IODA timed out in 17
    runs in a row while the page said "No country meets an IODA indicator in this run"."""

    def run_js(self, snap: dict) -> dict:
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        code = (js[js.index("function unreadSources("):js.index("function model(")]
                + js[js.index("function readingGap("):js.index("function renderReading(")]
                + f"const u = unreadSources({json.dumps(snap)}); console.log(JSON.stringify({{u, gap: readingGap(u)}}));")
        return json.loads(subprocess.run([node, "-e", code], capture_output=True, text=True, check=True,
                                         encoding="utf-8").stdout)

    def snap(self, *problems, **extra) -> dict:
        return {"mode": "live", "radar": {"read": {"annotations": True, "anomalies": True}},
                "collection": {"problems": list(problems)}, **extra}

    def test_a_failed_ioda_read_is_unknown_not_zero(self):
        got = self.run_js(self.snap({"source": "ioda", "error": "TimeoutError: The read operation timed out"},
                                    {"source": "ioda-asn", "error": "SourceSkipped: skipped"}))
        self.assertEqual(got["u"], {"ioda": True, "iodaNetworks": True, "iodaRegions": False, "ooni": False, "radar": False})
        self.assertIn("unknown, not zero", got["gap"])

    def test_one_missing_country_or_network_is_not_a_failed_source(self):
        got = self.run_js(self.snap({"source": "ioda", "country": "TN", "datasource": "bgp", "error": "x"},
                                    {"source": "ioda-asn", "asn": "AS14593", "datasource": "bgp", "error": "x"},
                                    {"source": "satcom:ioda", "asn": "AS800", "error": "x"}))
        self.assertFalse(any(got["u"].values()))
        self.assertEqual(got["gap"], "")

    def power_problems(self, snap: dict) -> list:
        """powerProblems from app.js under node, with the page helpers it calls stubbed to plain text."""
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        code = ("const muted = (...k) => k.join(''); const timeEl = (t) => `<${t}>`;"
                + js[js.index("function plainError("):js.index("\n}\n", js.index("function plainError(")) + 3]
                + js[js.index("const LONG_UNREAD_MS"):js.index("function plainError(")]
                + f"const S = {{snap: {json.dumps(snap)}}};"
                + "console.log(JSON.stringify(['odin', 'eia'].map(powerProblems)));")
        return json.loads(subprocess.run([node, "-e", code], capture_output=True, text=True, check=True,
                                         encoding="utf-8").stdout)

    def test_a_power_source_down_for_days_says_since_when(self):
        err = {"source": "odin:odin-county", "error": "HTTPError: HTTP Error 404: Not Found"}
        long_gone = {"mode": "live", "generated_at": "2026-12-16T16:37:15Z",
                     "collection": {"problems": [err], "last_ok": {"odin-ornl": "2026-12-11T17:45:51Z"}}}
        odin, eia = self.power_problems(long_gone)
        self.assertEqual(odin, ["Not read since <2026-12-11T17:45:51Z>: the source answered with an error (HTTP 404). "
                                "Until it answers again, what it would show is unknown, not zero."])
        self.assertEqual(eia, [])  # no problem on that lane: nothing said
        one_run = {**long_gone, "collection": {"problems": [err], "last_ok": {"odin-ornl": "2026-12-16T13:45:00Z"}}}
        self.assertEqual(self.power_problems(one_run)[0],
                         ["Not read this run: the source answered with an error (HTTP 404)."])

    def test_a_seed_build_claims_no_failed_read(self):
        self.assertEqual(self.run_js({"mode": "seed"}), {"u": {}, "gap": ""})

    def test_page_words_each_empty_list_by_whether_it_was_read(self):
        js = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        self.assertIn('m.unread.ioda ? "IODA could not be read this run, so Blackout can\'t say', js)
        self.assertIn('m.unread.ioda ? "IODA could not be read this run, so the cable corridors', js)
        self.assertIn("IODA's country series and, below them, its region series", (ROOT / "site_src" / "index.html").read_text(encoding="utf-8"))


class TestOutageReading(unittest.TestCase):
    """Today's reading separates drops that met BO-IND-1 from single-signal dips (24 Nov 2026)."""

    def reading(self, total, ind1):
        import json
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
        start = js.index("function outageReading(")
        end = js.index("function renderReading(")
        code = ("const fmt = (v) => String(v);" + chr(10) + js[start:end]
                + chr(10) + f"console.log(JSON.stringify(outageReading({total}, {ind1})));")
        out = subprocess.run([node, "-e", code], capture_output=True, text=True, check=True, encoding="utf-8").stdout
        parts = json.loads(out)
        return None if parts is None else "".join(p if isinstance(p, str) else p["b"] for p in parts)

    def test_none_at_bo_ind_1_says_so_plainly(self):
        self.assertEqual(self.reading(15, 0),
                         "No outage met Blackout’s outage rule; 15 single-signal dips measured by IODA")
        self.assertEqual(self.reading(1, 0),
                         "No outage met Blackout’s outage rule; 1 single-signal dip measured by IODA")

    def test_some_at_bo_ind_1_come_first_then_the_rest_are_single_source(self):
        self.assertEqual(self.reading(15, 2), "2 outages met the outage rule, and 13 single-signal dips did not, measured by IODA")
        self.assertEqual(self.reading(2, 1), "1 outage met the outage rule, and 1 single-signal dip did not, measured by IODA")

    def test_all_at_bo_ind_1_have_no_single_source_part(self):
        self.assertEqual(self.reading(3, 3), "3 outages met the outage rule, measured by IODA")

    def test_no_drops_leave_the_part_out_and_no_shutdown_or_likelihood_is_claimed(self):
        self.assertIsNone(self.reading(0, 0))
        text = " ".join([self.reading(15, 0), self.reading(15, 2), self.reading(3, 3)]).lower()
        for word in ("shutdown", "likely", "probab"):
            self.assertNotIn(word, text)


class TestSourceHealth(unittest.TestCase):
    """The feed's health block: which source lanes were read this run (14 Nov 2026)."""

    def snap(self, *problems, last_ok=None):
        s = blackout_cli.build_snapshot()
        s["collection"] = {"problems": list(problems), "last_ok": last_ok or {}}
        return s

    def test_every_item_lane_is_in_the_health_block(self):
        fc = feed.build_feed(self.snap())
        lanes = {(f["properties"].get("sources") or [{}])[0].get("id") for f in fc["features"]}
        self.assertTrue(lanes)
        self.assertLessEqual(lanes, set(fc["health"]))
        self.assertTrue(all(v["state"] == "fresh" and v["last_ok"] == fc["generated_at"] for v in fc["health"].values()))
        self.assertEqual(lint_errors(fc), {})

    def test_each_problem_lands_on_its_own_lane(self):
        cases = {"ioda": "ioda-gatech", "ioda-asn": "ioda-gatech", "ooni": "ooni-api",
                 "radar:annotations": "cloudflare-radar", "radar:anomalies": "cloudflare-radar",
                 "radar:bgp-hijacks": "cloudflare-radar-bgp", "radar:bgp": "cloudflare-radar-bgp",
                 "status:aws": "aws-health", "iaea:iaea-rss": "iaea-ukraine-updates", "stop": "accessnow-stop",
                 "odin:odin-status": "odin-ornl", "blackmarble:tile-VNP46A2": "nasa-black-marble",
                 "eia:eia-region-data": "eia-930", "faa": "faa-atcscc", "bluesky": "bluesky-search",
                 "bluesky:chase": "bluesky-search", "gdelt": "gdelt-gkg", "gdelt:gkg-window": "gdelt-gkg",
                 "netblocks": "netblocks-bluesky", "netblocks:author-feed": "netblocks-bluesky"}
        for source, lane in cases.items():
            h = feed.source_health(self.snap({"source": source, "error": "HTTPError: HTTP Error 503"}))
            self.assertEqual({k for k, v in h.items() if v["state"] == "failing"}, {lane}, source)

    def _asn_snap(self, *problems, read=4):
        snap = self.snap(*problems)
        snap["asn_watch"] = [{"asn": 100 + i} for i in range(read)]
        return snap

    def test_a_partial_watched_network_read_leaves_the_ioda_lane_fresh(self):
        p = {"source": "ioda-asn", "asn": 100, "datasource": "events", "error": "TimeoutError: 60 s"}
        h = feed.source_health(self._asn_snap(p))
        self.assertEqual(h["ioda-gatech"]["state"], "fresh")
        self.assertEqual(h["ioda-gatech"]["failures"], 0)

    def test_no_watched_network_read_still_fails_the_ioda_lane(self):
        p = {"source": "ioda-asn", "error": "TimeoutError: 60 s"}
        h = feed.source_health(self._asn_snap(p, read=0))
        self.assertEqual(h["ioda-gatech"]["state"], "failing")
        self.assertEqual(h["ioda-gatech"]["failures"], 1)

    def test_a_failed_country_read_still_fails_the_ioda_lane(self):
        h = feed.source_health(self._asn_snap({"source": "ioda", "error": "TimeoutError: 60 s"},
                                              {"source": "ioda-asn", "asn": 100, "error": "x"}))
        self.assertEqual(h["ioda-gatech"]["state"], "failing")

    def test_the_whole_status_collector_failing_fails_every_status_lane(self):
        h = feed.source_health(self.snap({"source": "status", "error": "boom"}))
        self.assertEqual({k for k, v in h.items() if v["state"] == "failing"}, set(feed.STATUS_LANES.values()))

    def test_an_unplaced_problem_fails_every_lane(self):
        h = feed.source_health(self.snap({"source": "something-new", "error": "boom"}))
        self.assertTrue(all(v["state"] == "failing" for v in h.values()))

    def test_tips_citizen_lab_and_data_notes_fail_nothing(self):
        h = feed.source_health(self.snap(
            {"source": "tips:cop", "error": "timeout"}, {"source": "citizenlab", "error": "timeout"},
            {"source": "odin:odin-county", "error": "county FIPS not in the Gazetteer: 99999"},
            {"source": "eia:eia-places", "error": "XYZ has no point in eia.PLACES"}))
        self.assertTrue(all(v["state"] == "fresh" for v in h.values()))

    def test_an_early_token_warning_fails_nothing(self):
        import base64
        from datetime import datetime, timedelta, timezone
        from blackout import blackmarble
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        claim = json.dumps({"exp": int((now + timedelta(days=13)).timestamp())}).encode()
        tok = f"x.{base64.urlsafe_b64encode(claim).decode().rstrip('=')}.x"
        _, problems = blackmarble.fetch_blackmarble(now=now, tok=tok, max_new=0)
        self.assertEqual([p["endpoint"] for p in problems], ["earthdata-token"])
        h = feed.source_health(self.snap(*[{"source": f"blackmarble:{p['endpoint']}", "error": p["error"]}
                                           for p in problems]))
        self.assertEqual(h["nasa-black-marble"]["state"], "fresh")
        h = feed.source_health(self.snap({"source": "blackmarble:earthdata-token",
                                          "error": "EARTHDATA_TOKEN is not set; no night lights read"}))
        self.assertEqual(h["nasa-black-marble"]["state"], "failing")

    def test_a_failed_lane_keeps_its_last_success(self):
        h = feed.source_health(self.snap({"source": "ooni", "error": "boom"},
                                         last_ok={"ooni-api": "2026-11-14T16:20:00Z"}))
        self.assertEqual(h["ooni-api"]["last_ok"], "2026-11-14T16:20:00Z")
        self.assertNotEqual(h["ooni-api"]["last_ok"], h["ooni-api"]["checked_at"])
        self.assertEqual(h["ooni-api"]["problems"], 1)
        h = feed.source_health(self.snap({"source": "ooni", "error": "boom"}))
        self.assertIsNone(h["ooni-api"]["last_ok"])

    def test_the_kit_history_log_reads_the_block(self):
        sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))
        try:
            from tic_doctrine import history
        except ImportError:
            self.skipTest("this kit has no history module yet")
        fc = feed.build_feed(self.snap({"source": "ooni", "error": "boom"}))
        ok = history.lanes_ok(fc["health"])
        self.assertNotIn("ooni-api", ok)
        self.assertIn("ioda-gatech", ok)



class TestRevision21(unittest.TestCase):
    """Feed contract revision 2.1 (kit 0.6.0, step 4.1 of the feed-contract migration, 18 Nov 2026)."""

    def snap(self, *problems, last_ok=None, failures=None):
        s = blackout_cli.build_snapshot()
        s["collection"] = {"problems": list(problems), "last_ok": last_ok or {}, "failures": failures or {}}
        return s

    def test_header_states_2_1_and_its_health_is_clean_at_2_1(self):
        fc = feed.build_feed(self.snap({"source": "ooni", "error": "HTTPError: HTTP Error 503"},
                                       {"source": "something-new", "error": "boom"}))
        self.assertEqual(fc["contract_rev"], "2.2")
        self.assertRegex(fc["kit"], r"^\d+\.\d+\.\d+$")
        header = {k: v for k, v in fc.items() if k != "features"}
        self.assertEqual([m for _, sev, m in contract.check_header(header) if sev == "error"], [])

    def test_a_failing_lane_counts_its_runs_in_a_row_and_names_its_error(self):
        h = feed.source_health(self.snap({"source": "ooni", "error": "HTTPError: HTTP Error 503"},
                                         failures={"ooni-api": 2, "ioda-gatech": 4}))
        self.assertEqual(h["ooni-api"]["state"], "failing")
        self.assertEqual(h["ooni-api"]["failures"], 3)
        self.assertIn("HTTP Error 503", h["ooni-api"]["last_error"])
        self.assertEqual(h["ioda-gatech"]["failures"], 0)       # read well again: the count resets
        self.assertIsNone(h["ioda-gatech"]["last_error"])
        self.assertEqual(h["ooni-api"]["problems"], 1)           # the older key stays beside the new ones

    def test_every_item_has_an_undated_subject_and_a_named_lane(self):
        fc = feed.build_feed(self.snap())
        self.assertTrue(fc["features"])
        for f in fc["features"]:
            p = f["properties"]
            self.assertTrue(p["subject_id"] == p["id"] or contract.SUBJECT_RE.match(p["subject_id"]), p["id"])
            self.assertIsNone(contract.DATED_RE.search(p["subject_id"]), p["subject_id"])
            self.assertIn(p["sources"][0]["lane"], fc["health"])
            if f.get("geometry"):
                self.assertIsInstance(p["sea_areas"], list)
        self.assertEqual(lint_errors(fc), {})

    def test_an_ooni_day_rollover_is_an_update_to_one_subject_not_new_and_ended(self):
        from datetime import datetime, timezone
        from tic_doctrine import history
        s1 = self.snap()
        cc = next(c for c in s1["censorship"] if c["anomaly_rate"] >= 0.15 and c["measurement_count"] >= 50)
        s1["censorship"] = [cc]
        fc1 = feed.build_feed(s1)
        sub = next(f["properties"]["subject_id"] for f in fc1["features"]
                   if f["properties"]["id"].startswith("blackout:ooni:"))
        state, _ = history.update({}, fc1, fc1["health"], datetime(2026, 11, 18, 13, tzinfo=timezone.utc))
        s2 = json.loads(json.dumps(s1))
        s2["censorship"][0]["day"] = "2099-01-02"
        s2["generated_at"] = s1["generated_at"].replace(s1["generated_at"][:4], str(int(s1["generated_at"][:4]) + 1))
        fc2 = feed.build_feed(s2)
        _, lines = history.update(state, fc2, fc2["health"], datetime(2026, 11, 19, 13, tzinfo=timezone.utc))
        ooni = [ln for ln in lines if ln.get("subject_id") == sub or ln["id"].startswith("blackout:ooni:")]
        self.assertEqual([ln["change"] for ln in ooni if ln["change"] in ("new", "ended")], [])


if __name__ == "__main__":
    unittest.main()
