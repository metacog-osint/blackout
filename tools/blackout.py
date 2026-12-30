"""Blackout CLI: collect, build, and check.

    python tools/blackout.py collect [--live]
    python tools/blackout.py build
    python tools/blackout.py check
    python tools/blackout.py history     # log what changed since the last run, resolved provider incidents included
    python tools/blackout.py coverage    # provider incidents listed against stored (history runs it weekly)
    python tools/blackout.py archive     # live data to history/ (retention archives)
    python tools/blackout.py archive-full --dir D   # NetBlocks posts with excerpts into D (the private archive's copy)
    python tools/blackout.py retire-legacy --dir D  # remove the old public history/netblocks-posts.jsonl once D holds it
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
import shutil
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))

from blackout import acknowledged, archive, asn_watch, bgp, blackmarble, bluesky, cables, citizenlab, eaglei, eia, faa, feed, gdelt, geo_fleet, iaea, ioda, ioda_region, itu, netblocks, noisefloor_context, odin, ooni, quarters, radar, satcom, static_reading, space_weather, status_feeds, stop, trends  # noqa: E402
from tic_doctrine import contract, history, registers, tips as doctrine_tips  # noqa: E402
from tic_doctrine import feeds as tic_feeds  # noqa: E402

# Made-up records for building and testing the pipeline offline. Everything built from them is published with
# status "test" and a banner on the page; `collect --live` never falls back to them.
SEED_SNAPSHOT = {
    "mode": "seed",
    "generated_at": "2026-11-01T12:00:00Z",
    "raw_outages": [
        {
            "id": "ioda-ye-2026-11-01T08",
            "country": "YE",
            "asn": "AS30873",
            "asn_name": "Public Telecommunication Corporation (YemenNet)",
            "bgp_drop_pct": 58.4,
            "probing_drop_pct": 54.1,
            "duration_minutes": 210,
            "start_time": "2026-11-01T08:00:00Z",
        },
        {
            "id": "ioda-dj-2026-11-01T08",
            "country": "DJ",
            "asn": "AS30990",
            "asn_name": "Djibouti Telecom SA",
            "bgp_drop_pct": 28.5,
            "probing_drop_pct": 26.2,
            "duration_minutes": 180,
            "start_time": "2026-11-01T08:15:00Z",
        },
        {
            "id": "ioda-sd-2026-11-01T05",
            "country": "SD",
            "asn": "AS37197",
            "asn_name": "Sudatel Telecom Group",
            "bgp_drop_pct": 46.0,
            "probing_drop_pct": 43.8,
            "duration_minutes": 360,
            "start_time": "2026-11-01T05:00:00Z",
        },
        {
            "id": "ioda-ir-2026-11-01T09",
            "country": "IR",
            "asn": "AS44244",
            "asn_name": "Iran Cell Service and Communication Company",
            "bgp_drop_pct": 31.2,
            "probing_drop_pct": 29.0,
            "duration_minutes": 120,
            "start_time": "2026-11-01T09:00:00Z",
        },
    ],
    "raw_ooni": [
        {
            "probe_cc": "IR",
            "day": "2026-11-01",
            "test_name": "web_connectivity,telegram,signal",
            "measurement_count": 4820,
            "confirmed_count": 940,
            "anomaly_count": 610,
        },
        {
            "probe_cc": "RU",
            "day": "2026-11-01",
            "test_name": "web_connectivity,tor,psiphon",
            "measurement_count": 6150,
            "confirmed_count": 820,
            "anomaly_count": 530,
        },
        {
            "probe_cc": "MM",
            "day": "2026-11-01",
            "test_name": "web_connectivity,telegram,whatsapp",
            "measurement_count": 1120,
            "confirmed_count": 210,
            "anomaly_count": 145,
        },
    ],
    # No seed tips: they come only from a live run, because each is another program's own item.
    "raw_tips": [],
    # No seed provider data either: a made-up incident at a real provider is too easy to mistake for a real one.
    # The provider watch fills only in a live run (or a fixture replay in the tests).
}


# Black Marble nights already read are carried from the last published snapshot (Blackout's own earlier
# measurements), so a run reads only the nights it doesn't hold, at most NIGHTS_PER_RUN of them; a first run fills
# the 14-night baseline over a few runs rather than all at once.
NIGHTS_PER_RUN = 4


def _published_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Blackout/0.2 (+https://theintelligence.company)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read(50_000_000).decode("utf-8"))


def previous_health(url: str = f"{feed.SITE}/data/feed.geojson") -> dict:
    """{lane: health entry} from the last published live feed, so a lane that fails now keeps its last success and
    counts its failed runs in a row."""
    try:
        doc = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published feed not read; a failed source's last success is unknown: {exc}",
              file=sys.stderr)
        return {}
    if doc.get("mode") != "live":
        return {}
    return {k: v for k, v in (doc.get("health") or {}).items() if isinstance(v, dict)}


def previous_last_ok(url: str = f"{feed.SITE}/data/feed.geojson") -> dict:
    """{lane: last_ok} from the last published feed's health block."""
    return {k: v["last_ok"] for k, v in previous_health(url).items() if v.get("last_ok")}


def previous_znpp(url: str = f"{feed.SITE}/data/snapshot.json") -> dict | None:
    """The last IAEA reading a live run published, for the page to show, dated, when this run's read fails. It never
    reaches the feed: a failed lane still publishes no item."""
    try:
        snap = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published snapshot not read; no earlier IAEA reading to show: {exc}",
              file=sys.stderr)
        return None
    if snap.get("mode") != "live":
        return None
    return snap.get("znpp") or snap.get("znpp_last_good") or None


def previous_ioda(url: str = f"{feed.SITE}/data/snapshot.json") -> dict | None:
    """The bursts and the met outages the last live run left for this one (ioda.fetch_ioda_live's `carry`)."""
    try:
        snap = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published snapshot not read; no outage's earlier peak is known: {exc}",
              file=sys.stderr)
        return None
    return snap.get("ioda_carry") if snap.get("mode") == "live" else None


def previous_nights(url: str = f"{feed.SITE}/data/snapshot.json") -> dict | None:
    try:
        snap = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published snapshot not read; Black Marble starts afresh: {exc}",
              file=sys.stderr)
        return None
    if snap.get("mode") != "live":
        return None
    return {c["id"]: c.get("nights") or [] for c in (snap.get("nightlights") or {}).get("cities") or []}


# EIA-930 hours past EIA's correction period are carried the same way, from their own published file (kept out of
# snapshot.json, which the page loads), so a run reads live only the newest days and any older day the file lacks.
def previous_eia_hours(url: str = f"{feed.SITE}/data/{eia.CARRY_NAME}") -> dict | None:
    try:
        doc = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published EIA-930 hours not read; every day is read live: {exc}",
              file=sys.stderr)
        return None
    if not isinstance(doc, dict) or doc.get("format") != eia.CARRY_FORMAT or doc.get("mode") != "live":
        return None
    return doc


# GDELT's per-file matches are carried the same way (data/gdelt-counts.json), so a run reads only the GKG files it
# doesn't hold instead of 7 days of them.
def previous_gdelt_counts(url: str = f"{feed.SITE}/data/{gdelt.CARRY_NAME}") -> dict | None:
    try:
        doc = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published GDELT counts not read; the usual starts afresh: {exc}",
              file=sys.stderr)
        return None
    if not isinstance(doc, dict) or doc.get("format") != gdelt.CARRY_FORMAT or doc.get("mode") != "live":
        return None
    return doc


# A daily-series or NetBlocks file the run did not rebuild keeps the last published copy, marked stale (stale_copy),
# so the page shows the last good series with a stale mark rather than nothing.
def previous_trends(url: str = f"{feed.SITE}/data/{trends.NAME}") -> dict | None:
    try:
        doc = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published trends.json not read; none kept: {exc}", file=sys.stderr)
        return None
    if not isinstance(doc, dict) or doc.get("format") != trends.FORMAT or doc.get("mode") != "live":
        return None
    return doc


def previous_netblocks(now: datetime, url: str = f"{feed.SITE}/data/{netblocks.NAME}") -> dict | None:
    """The last published netblocks.json, with each excerpt cut again at `now` (excerpts stay EXCERPT_HOURS only)."""
    try:
        doc = _published_json(url)
    except Exception as exc:
        print(f"[blackout:collect] last published netblocks.json not read; none kept: {exc}", file=sys.stderr)
        return None
    if not isinstance(doc, dict) or doc.get("format") != netblocks.FORMAT or doc.get("mode") != "live":
        return None
    return {**doc, "posts": [netblocks.public_post(p, now) for p in doc.get("posts") or [] if isinstance(p, dict)]}


def stale_copy(doc: dict | None, now: datetime, reason: str) -> dict | None:
    """`doc` as last published (its generated_at unchanged), marked stale: this run did not rebuild it, and why."""
    if not doc:
        return None
    return {**doc, "stale": {"reason": reason[:200], "kept_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}}


def _problem_text(problems: list[dict], source: str) -> str:
    return next((p.get("error") or "" for p in problems if p.get("source") == source), "") or "not rebuilt this run"


NEW_GDELT_NAME = "gdelt-new.json"  # data/, git-ignored, not published: the files read this run, for `archive`


def archive_all(root: Path = ROOT) -> list[str]:
    """Run the retention archives (blackout/archive.py) from data/ into history/. Returns the errors; every archive is
    tried even if one fails. Nothing is written for a seed build."""
    data, hist = root / "data", root / "history"
    snap_path = data / "snapshot.json"
    if not snap_path.exists():
        return [f"{snap_path} not found: nothing to archive"]
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    if snap.get("mode") != "live":
        print("[blackout:archive] seed build: nothing archived")
        return []

    def load(name):
        p = data / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    errs = []
    steps = [("Black Marble nights", lambda: archive.archive_nights(hist, snap)),
             ("ODIN counties", lambda: archive.archive_odin(hist, snap)),
             ("Bluesky counts", lambda: archive.archive_bluesky(hist, snap)),
             ("GDELT files", lambda: archive.archive_gdelt(
                 hist, (load(NEW_GDELT_NAME) or {}).get("files"), (load(gdelt.CARRY_NAME) or {}).get("files"),
                 sorted(set((load(NEW_GDELT_NAME) or {}).get("missing") or [])
                        | set((load(gdelt.CARRY_NAME) or {}).get("missing") or [])))),
             ("trend days", lambda: archive.archive_trends(hist, load(trends.NAME))),
             ("NetBlocks posts", lambda: archive.archive_netblocks(hist, load(netblocks.NAME)))]
    for label, fn in steps:
        try:
            print(f"[blackout:archive] {label}: {fn()} lines written")
        except Exception as exc:  # noqa: BLE001 - reported, and the other archives still run
            errs.append(f"{label}: {type(exc).__name__}: {exc}")
    return errs


def build_snapshot(raw: dict | None = None) -> dict:
    """Normalize raw collector output. Outages and live IODA records arrive per country; tips keep their geometry
    only long enough to measure corridor distances."""
    raw = raw or SEED_SNAPSHOT
    raw_tips = list(raw.get("raw_tips", []))
    outages = raw["outages"] if "outages" in raw else ioda.normalize_ioda_events(raw.get("raw_outages", []))
    for o in outages:
        o["related_tips"] = cables.related_tips(o, raw_tips)
    orders = raw["orders"] if "orders" in raw else acknowledged.load()
    for o in outages:
        o["acknowledged"] = acknowledged.orders_for(orders, o["country"], o["start_time"], o.get("duration_minutes"))
    censorship = ooni.normalize_ooni_rows(raw.get("raw_ooni", []))
    corridor_alerts = cables.correlate_cable_corridors([ioda.present(o) for o in outages], tips=raw_tips)
    tips_out = []
    for t in raw_tips:
        pts = cables.tip_points(t)
        clean = {k: v for k, v in t.items() if k not in ("_geometry", "geometry")}
        if pts:  # one point for the map; distances were measured on the full geometry above
            clean["lat"], clean["lon"] = pts[0]
        tips_out.append(clean)
    watched = list(raw.get("asn_watch") or [])
    asn_records = [r for r in watched if r.get("tier") != "access"]   # provider networks (BO-IND-6, BO-IND-8)
    access_records = [r for r in watched if r.get("tier") == "access"]  # national access networks (BO-IND-24)
    generated = raw.get("generated_at", "2026-11-01T12:00:00Z")
    incidents = status_feeds.mark_quiet(list(raw.get("provider_incidents") or []), generated)
    return {
        "mode": raw.get("mode", "seed"),
        "generated_at": generated,
        # The file's own terms, so a copy taken without the page or the feed still carries them: the feed's licence
        # and attribution word for word, and what OONI's ShareAlike term asks of figures adapted from its data.
        "licence": feed.LICENCE,
        "attribution": feed.ATTRIBUTION,
        "ooni_derived": feed.OONI_DERIVED,
        "outages": outages,
        "censorship": censorship,
        "corridor_alerts": corridor_alerts,
        "corridors": cables.CABLE_CORRIDORS,
        "tips": tips_out,
        "asn_watchlist": [{"asn": f"AS{w['asn']}", "provider": w["provider"], "label": w["label"]}
                          for w in asn_watch.WATCHLIST],
        "asn_watch": asn_records,
        "access_watchlist": [{"asn": f"AS{w['asn']}", "country": w["country"], "label": w["label"],
                              "country_name": ioda.resolve_country(w["country"])[0]}
                             for w in asn_watch.ACCESS_WATCHLIST],
        "access_watch": access_records,
        "region_outages": list(raw.get("region_outages") or []),  # IODA region outages (BO-IND-23); live runs only
        "provider_feeds": list(raw.get("provider_feeds") or []),
        "provider_incidents": incidents,
        "provider_resolved": list(raw.get("provider_resolved") or []),
        "provider_concurrency": status_feeds.concurrency(asn_records, incidents, generated),
        "radar": raw.get("radar"),
        "bgp": raw.get("bgp"),
        "znpp": raw.get("znpp"),
        # Shown on the page, dated, when this run's IAEA read failed; the feed never reads it.
        "znpp_last_good": None if raw.get("znpp") else raw.get("znpp_last_good"),
        "stop": raw.get("stop"),
        "internet_use": itu.snapshot_part(),  # ITU, annual, from the committed table: context only
        # Satellite networks: the whole register (page-safe fields) and, on live runs, each one's traffic now.
        "satcom": satcom.snapshot_part(traffic=raw.get("satcom_traffic")),
        # Each ODIN state gets EAGLE-I's base rate for its month (blackout/eaglei_rates.json; None if absent).
        "odin": eaglei.attach(json.loads(json.dumps(raw["odin"]))) if raw.get("odin") else None,
        "nightlights": raw.get("nightlights"),
        # The carried EIA-930 hours go to their own file (collect), never into the snapshot.
        "eia": {k: v for k, v in raw["eia"].items() if k != eia.CARRY_KEY} if raw.get("eia") else None,
        "testlists": raw.get("testlists"),
        "faa": raw.get("faa"),  # FAA ATCSCC ground stops (BO-IND-17); live runs only
        "bluesky": raw.get("bluesky"),  # public Bluesky post counts (BO-IND-18); live runs only
        # GDELT outage headlines (BO-IND-19); the carried per-file matches go to their own file, never the snapshot.
        "gdelt": {k: v for k, v in raw["gdelt"].items() if k not in (gdelt.CARRY_KEY, gdelt.NEW_KEY)} if raw.get("gdelt") else None,
        "netblocks": raw.get("netblocks"),  # NetBlocks' recent posts, parsed (BO-IND-20); live runs only
        # What the next run must still know: IODA's bursts, and the incidents that met BO-IND-1 with their peak reading.
        "ioda_carry": raw.get("ioda_carry"),
        "collection": raw.get("collection", {}),
    }


SOURCE_BUDGET_S = 300   # one source's whole read: a backstop over each module's own deadline (24 Nov 2026)
SOURCE_BUDGETS_S: dict[str, float] = {"satcom": 480, "ioda-asn": 180, "ioda-region": 120, "noisefloor": 60, "space-weather": 60, "geo-fleet": 60}  # by problem name. SATCOM: 117
#   one-series Radar requests with 429 waits; 162 s in a local live run (24 Nov 2026), and collections reached 818 s.
#   IODA ASN watch: two IODA reads a network, the five networks at once; 5.8 s when IODA answers at once, but an
#   uncached read took about 43 s from 13 Dec 2026, and the old 90 s budget let it go (asn_watch.DEADLINE_S).
#   IODA regions: up to 40 lookups and 25 signals reads, 8 at a time, under ioda_region.DEADLINE_S (90 s); 8.3 s on
#   17 Dec 2026 when IODA answered at once.
COLLECT_BUDGET_S = 900  # every source together. update.yml's job stops at 20 min; setup and tests took about 2 min and
#                         the steps after the collection 45-60 s (24 Nov 2026), so this leaves about 2 min. Raised from
#                         780 s on 16 Dec 2026, when IODA's slow answers (ioda, ioda-asn) took up to 400 s of it.
# The sources read one after another, in this order. Each source's budget leaves RESERVE_S (RESERVES_S by name) for
# every source still to come, so a slow or hung source early in the order can no longer use the time of the healthy
# sources after it: in four runs of 26 Nov 2026 a hung IODA (ioda-asn 300 s) and EIA's 180 s deadline left FAA,
# Bluesky, GDELT, Citizen Lab, tips, NetBlocks and trends unread or cut short.
COLLECT_ORDER = ("ioda", "ooni-window", "ooni-findings", "ooni", "ioda-asn", "ioda-region", "status", "radar", "radar:bgp", "satcom", "stop", "odin",
                 "blackmarble", "faa", "bluesky", "gdelt", "citizenlab", "tips", "netblocks", "trends", "noisefloor", "space-weather", "geo-fleet")
RESERVE_S = 10.0                      # every source but trends took 0.1-10.6 s in the runs of 25-26 Nov 2026
# satcom: 115-191 s in the runs of 16 Dec 2026; the 17:29Z run left it 138 s after IODA's two lanes and it was let go.
RESERVES_S: dict[str, float] = {"trends": 120.0, "satcom": 180.0}  # trends: 12-61 s, reading IODA and Radar again; IODA's read
#                                                    may now wait up to ioda.TIMEOUT_S (90 s) when IODA is slow
# Read beside the others from the start of the collection: each has its own host and needs nothing the others read.
# EIA-930 ran to its 180 s deadline in every run of 26 Nov 2026; the IAEA's Wayback reads took 17-60 s.
BACKGROUND = ("eia", "iaea")


class SourceTimeout(TimeoutError):
    """A source still reading at its time budget. It is let go (its thread is never waited for) and listed under
    collection.problems like a source that failed, so it publishes nothing this run."""


class SourceSkipped(RuntimeError):
    """A source not read this run, for the reason given (for example: the same service did not answer the source
    before it). Listed under collection.problems like a source that failed."""


def _timed_out(exc: BaseException) -> bool:
    """True when a read failed by waiting too long (a socket timeout, a URLError around one, or a time budget)."""
    return (isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
            or "timed out" in str(exc).lower())


LET_GO: list[str] = []  # sources let go at their budget in this process; `collect` then exits without waiting for them


class _Budget:
    """Runs each live source in its own daemon thread, waits for it no longer than its budget (and no longer than the
    collection has left, less the time kept for the sources still to come), and logs how long each took, so a slow
    run names its source."""

    def __init__(self, total_s: float | None = None, per_source_s: float | None = None,
                 overrides: dict | None = None, clock=time.monotonic, order=(), reserve_s: float = 0.0,
                 reserves: dict | None = None):
        self.total_s = COLLECT_BUDGET_S if total_s is None else total_s
        self.per_source_s = SOURCE_BUDGET_S if per_source_s is None else per_source_s
        self.overrides = SOURCE_BUDGETS_S if overrides is None else overrides
        self.clock = clock
        self.t0 = clock()
        self.seconds: dict[str, float] = {}
        self.order = tuple(order)      # the sources run one after another, for the time kept for those still to come
        self.reserve_s = reserve_s     # kept for each of them (reserves: by name)
        self.reserves = reserves or {}
        self._started: dict[str, tuple] = {}  # sources reading beside the others (start), until `wait` collects them

    def kept_after(self, source: str) -> float:
        """The seconds kept for the sources after `source` in the order that have not run yet."""
        later = self.order[self.order.index(source) + 1:] if source in self.order else self.order
        return sum(self.reserves.get(s, self.reserve_s) for s in later if s not in self.seconds)

    def _thread(self, source: str, fn, args, kwargs):
        box: dict = {}

        def target():
            try:
                box["value"] = fn(*args, **kwargs)
            except BaseException as exc:  # noqa: BLE001 - raised again in the collecting thread
                box["error"] = exc
            finally:
                box["done"] = self.clock()
        return threading.Thread(target=target, name=f"collect:{source}", daemon=True), box

    def skip(self, source: str, reason: str):
        """Records `source` as not read this run, for `reason`, and raises SourceSkipped."""
        self.seconds[source] = 0.0
        print(f"[blackout:collect] {source}: skipped, {reason}", file=sys.stderr, flush=True)
        raise SourceSkipped(f"skipped: {reason}")

    def run(self, source: str, fn, *args, **kwargs):
        left = self.total_s - (self.clock() - self.t0)
        kept = self.kept_after(source)
        budget = min(self.overrides.get(source, self.per_source_s), left - kept)
        if budget <= 0:
            self.seconds[source] = 0.0
            if left <= 0:
                why = f"the collection's {self.total_s:g} s time budget was spent"
            else:
                why = f"the collection's last {left:.0f} s were kept for the sources after it"
            print(f"[blackout:collect] {source}: not started, {why}", file=sys.stderr)
            raise SourceTimeout(f"not started: {why}")
        worker, box = self._thread(source, fn, args, kwargs)
        start = self.clock()
        worker.start()
        worker.join(budget)
        return self._result(source, worker, box, start, budget)

    def start(self, source: str, fn, *args, **kwargs) -> None:
        """Starts `source` reading beside the others; `wait(source)` collects it within its own budget, counted from
        now, and within the collection's."""
        worker, box = self._thread(source, fn, args, kwargs)
        self._started[source] = (worker, box, self.clock())
        print(f"[blackout:collect] {source}: started beside the others", file=sys.stderr, flush=True)
        worker.start()

    def wait(self, source: str):
        worker, box, start = self._started.pop(source)
        budget = min(self.overrides.get(source, self.per_source_s), self.total_s - (start - self.t0))
        worker.join(max(start + budget - self.clock(), 0))
        return self._result(source, worker, box, start, budget)

    def _result(self, source: str, worker, box: dict, start: float, budget: float):
        late = worker.is_alive()
        took = (self.clock() if late else box.get("done", self.clock())) - start
        self.seconds[source] = round(took, 1)
        print(f"[blackout:collect] {source}: {took:.1f} s" + (f" (let go at its {budget:.0f} s budget)" if late
                                                             else ""), file=sys.stderr, flush=True)
        if late:
            LET_GO.append(source)
            raise SourceTimeout(f"no answer within its {budget:.0f} s time budget; let go")
        if "error" in box:
            raise box["error"]
        return box["value"]


def collect(live: bool = False) -> dict:
    """Seed (offline test) or live collection. A live run starts empty: a source that fails publishes nothing and is
    listed under collection.problems, so the page shows no data for it rather than made-up data."""
    eia_hours = None  # the EIA-930 hours to carry to the next run (data/eia-hours.json); live runs only
    gdelt_counts = None  # the GDELT per-file matches to carry (data/gdelt-counts.json); live runs only
    gdelt_new = None  # the GDELT files read this run, in full, for the retention archive (never published)
    trends_doc = None  # the 60-day daily series per country (data/trends.json); live runs only
    noisefloor_doc = None  # Noisefloor's readings beside Starlink's countries (page only); live runs only
    swx_doc = None  # space weather in the outages' own hours (page only); live runs only
    geo_fleet_doc = None  # Orbit's GEO region events for GEO operators' satellites (page only); live runs only
    netblocks_doc = None  # every NetBlocks post, parsed (data/netblocks.json); live runs only
    if not live:
        snap = json.loads(json.dumps(SEED_SNAPSHOT))
    else:
        now = datetime.now(timezone.utc)
        snap = {"mode": "live", "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "raw_ooni": [], "raw_tips": [],
                "outages": [], "collection": {"problems": []}}
        prev = previous_health()
        snap["collection"]["last_ok"] = {k: v["last_ok"] for k, v in prev.items() if v.get("last_ok")}
        snap["collection"]["failures"] = {k: v["failures"] for k, v in prev.items()
                                          if isinstance(v.get("failures"), int)}
        problems = snap["collection"]["problems"]
        budget = _Budget(order=COLLECT_ORDER, reserve_s=RESERVE_S, reserves=RESERVES_S)
        snap["collection"]["seconds"] = budget.seconds  # each source's time this run, for the next slow run's log
        eia_hours = previous_eia_hours()  # kept as it was if this run reads nothing
        budget.start("eia", eia.fetch_eia, carry=eia_hours)  # BACKGROUND: collected after the others
        budget.start("iaea", iaea.fetch_znpp)
        ioda_error = None  # why IODA's country read failed, if it did: the ASN watch asks the same service

        def outage_windows(outages):  # (window by outage index, problems); runs in its own thread, touches nothing
            got, bad = {}, []
            for i, o in enumerate(outages):
                try:
                    got[i] = ooni.fetch_outage_window(o["country"], o["start_time"], o["duration_minutes"], now=now)
                except Exception as exc:  # not read: the feed says so, never "no blocking"
                    bad.append({"source": "ooni", "country": o["country"],
                                "error": f"outage window: {type(exc).__name__}: {exc}"[:200]})
            return got, bad
        snap["ioda_carry"] = previous_ioda()  # kept as it was if IODA can't be read this run
        try:
            snap["outages"], stats = budget.run("ioda", ioda.fetch_ioda_live, carry=snap["ioda_carry"])
            snap["ioda_carry"] = stats.pop("carry", snap["ioda_carry"])
            problems += [{"source": "ioda", **p} for p in stats.pop("problems")]
            snap["collection"]["ioda"] = stats
            # OONI in each BO-IND-1 outage's own country and hours: the event-tied second line (ooni.outage_window).
            tied = [o for o in snap["outages"] if o.get("indicator_id") == "BO-IND-1"][:10]
            if tied:
                try:
                    got, bad = budget.run("ooni-window", outage_windows, tied)
                    for i, w in got.items():
                        tied[i]["ooni_window"] = w
                    problems += bad
                except Exception as exc:  # none read: each outage says OONI was not read
                    problems.append({"source": "ooni", "error": f"outage window: {type(exc).__name__}: {exc}"[:200]})
            # OONI's published Findings whose country and dates overlap an outage: a link, context only.
            listed = [o for o in snap["outages"] if o.get("indicator_id")]
            if listed:
                try:
                    found = budget.run("ooni-findings", ooni.fetch_findings)
                    for o in listed:
                        o["ooni_findings"] = ooni.findings_for(found, o["country"], o["start_time"],
                                                               o.get("duration_minutes"))
                except Exception as exc:  # context only: outages publish without the links
                    problems.append({"source": "ooni-findings", "error": f"{type(exc).__name__}: {exc}"[:200]})
        except Exception as exc:
            ioda_error = exc
            print(f"[blackout:collect] IODA failed; no outages published: {exc}", file=sys.stderr)
            problems.append({"source": "ioda", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["raw_ooni"], ooni_problems = budget.run("ooni", ooni.fetch_ooni_live)
            problems += [{"source": "ooni", **p} for p in ooni_problems]
        except Exception as exc:
            print(f"[blackout:collect] OONI failed; no OONI rows published: {exc}", file=sys.stderr)
            problems.append({"source": "ooni", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            # The watched networks ask the same service: skip them when IODA failed the country's events read (each
            # of their reads would wait or fail the same way). A country lane that stopped asking part-way (ioda.Breaker)
            # does not skip them: on 16 Dec 2026 IODA failed 42 country signal reads and then answered all five networks.
            if ioda_error is not None:
                why = "did not answer" if _timed_out(ioda_error) else "failed"
                budget.skip("ioda-asn", f"IODA {why} its country read earlier in this run "
                                        f"({type(ioda_error).__name__}: {ioda_error})"[:160])
            snap["asn_watch"], asn_problems = budget.run("ioda-asn", asn_watch.fetch_asn_watch)
            problems += [{"source": "ioda-asn", **p} for p in asn_problems]
        except Exception as exc:
            print(f"[blackout:collect] IODA ASN watch failed; nothing published for it: {exc}", file=sys.stderr)
            problems.append({"source": "ioda-asn", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            # Outages inside one region (BO-IND-23), skipped like the watched networks when IODA failed the country
            # read. Countries with a BO-IND-1 outage this run are left out: their country item covers them.
            if ioda_error is not None:
                why = "did not answer" if _timed_out(ioda_error) else "failed"
                budget.skip("ioda-region", f"IODA {why} its country read earlier in this run "
                                           f"({type(ioda_error).__name__}: {ioda_error})"[:160])
            listed = {o["country"] for o in snap["outages"] if o.get("indicator_id") == "BO-IND-1"}
            snap["region_outages"], rstats = budget.run("ioda-region", ioda_region.fetch_region_live, listed)
            problems += [{"source": "ioda-region", **p} for p in rstats.pop("problems")]
            snap["collection"]["ioda_region"] = rstats
        except Exception as exc:
            print(f"[blackout:collect] IODA regions failed; none published: {exc}", file=sys.stderr)
            problems.append({"source": "ioda-region", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            ended: list = []
            snap["provider_incidents"], snap["provider_feeds"], feed_problems = budget.run(
                "status", lambda: status_feeds.fetch_status_feeds(resolved=ended))
            snap["provider_resolved"] = list(ended)
            problems += [{"source": f"status:{p['feed']}", **p} for p in feed_problems]
        except Exception as exc:
            print(f"[blackout:collect] provider status feeds failed; none published: {exc}", file=sys.stderr)
            problems.append({"source": "status", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["radar"], radar_problems = budget.run("radar", radar.fetch_radar)
            problems += [{"source": f"radar:{p['endpoint']}", "error": p["error"]} for p in radar_problems]
        except Exception as exc:
            print(f"[blackout:collect] Cloudflare Radar failed; nothing published from it: {exc}", file=sys.stderr)
            problems.append({"source": "radar", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["bgp"], bgp_problems = budget.run("radar:bgp", bgp.fetch_bgp)
            problems += [{"source": f"radar:{p['endpoint']}", "error": p["error"]} for p in bgp_problems]
        except Exception as exc:
            print(f"[blackout:collect] Radar BGP failed; nothing published from it: {exc}", file=sys.stderr)
            problems.append({"source": "radar:bgp", "error": f"{type(exc).__name__}: {exc}"[:200]})
        satcom_daily = None  # each satellite network's daily percent of normal, for trends.json only
        try:  # satellite networks' traffic against their own 28-day normal (blackout/satcom.py); measurements only
            first_day = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=trends.DAYS - 1)
            snap["satcom_traffic"], satcom_daily, sat_problems = budget.run("satcom", satcom.fetch_traffic, now,
                                                                            trend_first=first_day)
            problems += sat_problems
        except Exception as exc:
            print(f"[blackout:collect] SATCOM lane failed; no satellite readings: {exc}", file=sys.stderr)
            problems.append({"source": "satcom", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["stop"], stop_problems = budget.run("stop", stop.fetch_stop)
            problems += [{"source": "stop", "error": p["error"]} for p in stop_problems]
        except Exception as exc:
            print(f"[blackout:collect] STOP sheet failed; no shutdown history: {exc}", file=sys.stderr)
            problems.append({"source": "stop", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["odin"], odin_problems = budget.run("odin", odin.fetch_odin)
            problems += [{"source": f"odin:{p['endpoint']}", "error": p["error"]} for p in odin_problems]
        except Exception as exc:
            print(f"[blackout:collect] ODIN failed; no US county outages: {exc}", file=sys.stderr)
            problems.append({"source": "odin", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["nightlights"], bm_problems = budget.run("blackmarble", blackmarble.fetch_blackmarble,
                                                          history=previous_nights(), max_new=NIGHTS_PER_RUN)
            problems += [{"source": f"blackmarble:{p['endpoint']}", "error": p["error"]} for p in bm_problems]
        except Exception as exc:
            print(f"[blackout:collect] Black Marble failed; no night lights: {exc}", file=sys.stderr)
            problems.append({"source": "blackmarble", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["faa"], faa_problems = budget.run("faa", faa.fetch_faa, now)
            problems += [{"source": "faa", "error": f"{p['endpoint']}: {p['error']}"} for p in faa_problems]
        except Exception as exc:
            print(f"[blackout:collect] FAA advisories failed; no ground stops: {exc}", file=sys.stderr)
            problems.append({"source": "faa", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            snap["bluesky"], bs_problems = budget.run("bluesky", bluesky.fetch_bluesky, now)
            problems += [{"source": f"bluesky:{p['endpoint']}", "error": p["error"]} for p in bs_problems]
        except Exception as exc:
            print(f"[blackout:collect] Bluesky failed; no public post counts: {exc}", file=sys.stderr)
            problems.append({"source": "bluesky", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            gdelt_counts = previous_gdelt_counts()  # kept as it was if this run reads nothing
            snap["gdelt"], gd_problems = budget.run("gdelt", gdelt.fetch_gdelt, now, carry=gdelt_counts)
            gdelt_counts = (snap["gdelt"] or {}).pop(gdelt.CARRY_KEY, None) or gdelt_counts
            gdelt_new = (snap["gdelt"] or {}).pop(gdelt.NEW_KEY, None)
            problems += [{"source": f"gdelt:{p['endpoint']}", "error": p["error"]} for p in gd_problems]
        except Exception as exc:
            print(f"[blackout:collect] GDELT failed; no news headline counts: {exc}", file=sys.stderr)
            problems.append({"source": "gdelt", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:  # what OONI tested: Citizen Lab's lists for the OONI countries and any country with an outage
            ccs = {(r.get("probe_cc") or r.get("country") or "") for r in snap.get("raw_ooni") or []}
            ccs |= {o.get("country") or "" for o in snap.get("raw_outages") or []}
            snap["testlists"], cl_problems = budget.run("citizenlab", citizenlab.fetch_testlists, ccs)
            problems += [{"source": "citizenlab", "error": p["error"]} for p in cl_problems]
        except Exception as exc:
            print(f"[blackout:collect] Citizen Lab test lists failed; none shown: {exc}", file=sys.stderr)
            problems.append({"source": "citizenlab", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:
            interests_doc = json.loads((ROOT / "doctrine" / "interests.json").read_text(encoding="utf-8"))
            items, tip_problems = budget.run("tips", doctrine_tips.gather, interests_doc)
            problems += [{"source": f"tips:{p.get('source')}", "error": p.get("error")} for p in tip_problems]
            geom_by_id = {i.get("id"): i.get("_geometry") for i in items if i.get("id")}
            found = doctrine_tips.tips(items, interests_doc)
            for t in found:  # the kit's tips carry no location; take it from the producer's own item
                if geom_by_id.get(t.get("item_id")):
                    t["_geometry"] = geom_by_id[t["item_id"]]
            snap["raw_tips"] = found
        except Exception as exc:
            print(f"[blackout:collect] suite tips failed; none used: {exc}", file=sys.stderr)
            problems.append({"source": "tips", "error": f"{type(exc).__name__}: {exc}"[:200]})
        nb_posts = None
        try:  # NetBlocks' whole public Bluesky account, parsed; the archive keeps posts the account later drops
            posts, nb_problems = budget.run("netblocks", netblocks.fetch)
            problems += [{"source": f"netblocks:{p['endpoint']}", "error": p["error"]} for p in nb_problems]
            kept = archive.netblocks_kept(ROOT / "history")
            netblocks_doc = netblocks.document(posts, nb_problems, now, kept=kept)
            snap["netblocks"] = netblocks.snapshot_part(netblocks_doc, now)
            nb_posts = netblocks_doc["posts"] if netblocks_doc["complete"] else None
        except Exception as exc:
            print(f"[blackout:collect] NetBlocks failed; no NetBlocks reports: {exc}", file=sys.stderr)
            problems.append({"source": "netblocks", "error": f"{type(exc).__name__}: {exc}"[:200]})
        try:  # the daily series per country, read again from IODA's and Radar's own archives (blackout/trends.py)
            trends_doc, tr_problems = budget.run("trends", trends.fetch, now, netblocks_posts=nb_posts,
                                                 satcom_daily=satcom_daily, previous=previous_trends)
            problems += tr_problems
        except Exception as exc:
            print(f"[blackout:collect] trends failed; the last good trends.json is kept, marked stale: {exc}",
                  file=sys.stderr)
            problems.append({"source": "trends", "error": f"{type(exc).__name__}: {exc}"[:200]})
        # Noisefloor's GPS interference readings beside Starlink's countries (page only). A failure is written in the
        # document itself and never in `problems`: it is context, so no lane's health and nothing in the feed moves.
        if noisefloor_context.countries(snap.get("satcom_traffic")):
            try:
                noisefloor_doc = budget.run("noisefloor", noisefloor_context.fetch, now, snap["satcom_traffic"])
            except Exception as exc:
                print(f"[blackout:collect] Noisefloor not read; no context on the Satellite tab: {exc}", file=sys.stderr)
                noisefloor_doc = noisefloor_context.failed(now, exc)
        # Space weather in the hours of each outage and satellite report (page only), failures in its own document.
        try:
            swx_doc = budget.run("space-weather", space_weather.fetch, now, snap)
        except Exception as exc:
            print(f"[blackout:collect] Noisefloor's space weather not read; no context beside outages: {exc}", file=sys.stderr)
            swx_doc = space_weather.failed(now, exc)
        # Orbit's GEO region events for the GEO operators' satellites (page only), failures likewise in its own document.
        try:
            geo_fleet_doc = budget.run("geo-fleet", geo_fleet.fetch, now)
        except Exception as exc:
            print(f"[blackout:collect] Orbit's GEO region files not read; no fleet events on the Satellite tab: {exc}",
                  file=sys.stderr)
            geo_fleet_doc = geo_fleet.failed(now, exc)
        # The sources read beside the others since the start (BACKGROUND), each within its own budget.
        try:
            snap["znpp"], znpp_problems = budget.wait("iaea")
            problems += [{"source": f"iaea:{p['endpoint']}", "error": p["error"]} for p in znpp_problems]
        except Exception as exc:
            print(f"[blackout:collect] IAEA updates failed; nothing published from them: {exc}", file=sys.stderr)
            problems.append({"source": "iaea", "error": f"{type(exc).__name__}: {exc}"[:200]})
        if not snap.get("znpp"):
            snap["znpp_last_good"] = previous_znpp()
        try:
            snap["eia"], eia_problems = budget.wait("eia")
            eia_hours = (snap["eia"] or {}).pop(eia.CARRY_KEY, None) or eia_hours
            problems += [{"source": f"eia:{p['endpoint']}", "error": p["error"]} for p in eia_problems]
        except Exception as exc:
            print(f"[blackout:collect] EIA-930 failed; no US demand gaps: {exc}", file=sys.stderr)
            problems.append({"source": "eia", "error": f"{type(exc).__name__}: {exc}"[:200]})
        if trends_doc is None:  # not rebuilt this run: keep the last good series, marked stale, never a 404
            trends_doc = stale_copy(previous_trends(), now, _problem_text(problems, "trends"))
        if netblocks_doc is None:
            netblocks_doc = stale_copy(previous_netblocks(now), now, _problem_text(problems, "netblocks"))
    normalized = build_snapshot(snap)
    data_dir = ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "snapshot.json").write_text(
        json.dumps(normalized, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    hours_path = data_dir / eia.CARRY_NAME
    if eia_hours:
        hours_path.write_text(_compact(eia_hours), encoding="utf-8", newline="\n")
    elif hours_path.exists():  # never publish an older run's hours beside a new snapshot that has none
        hours_path.unlink()
    counts_path = data_dir / gdelt.CARRY_NAME
    if gdelt_counts:
        counts_path.write_text(_compact(gdelt_counts), encoding="utf-8", newline="\n")
    elif counts_path.exists():
        counts_path.unlink()
    trends_path = data_dir / trends.NAME
    if trends_doc:
        trends_path.write_text(trends.dumps(trends_doc), encoding="utf-8", newline="\n")
    elif trends_path.exists():  # a live run keeps the last good series, marked stale (above); a seed run has none
        trends_path.unlink()
    nf_path = data_dir / noisefloor_context.NAME
    if noisefloor_doc:
        nf_path.write_text(_compact(noisefloor_doc), encoding="utf-8", newline="\n")
    elif nf_path.exists():
        nf_path.unlink()
    swx_path = data_dir / space_weather.NAME
    if swx_doc:
        swx_path.write_text(_compact(swx_doc), encoding="utf-8", newline="\n")
    elif swx_path.exists():
        swx_path.unlink()
    gf_path = data_dir / geo_fleet.NAME
    if geo_fleet_doc:
        gf_path.write_text(_compact(geo_fleet_doc), encoding="utf-8", newline="\n")
    elif gf_path.exists():
        gf_path.unlink()
    nb_path = data_dir / netblocks.NAME
    nb_full = data_dir / netblocks.FULL_NAME  # local only: read by `archive-full`, never copied to site/
    if netblocks_doc:
        nb_path.write_text(_compact(netblocks_doc), encoding="utf-8", newline="\n")
    elif nb_path.exists():
        nb_path.unlink()
    if netblocks_doc and not netblocks_doc.get("stale"):  # this run's posts, with excerpts; none from a kept copy
        nb_full.write_text(_compact({"generated_at": netblocks_doc["generated_at"],
                                     "posts": sorted(posts, key=lambda p: p.get("posted_at") or "")}),
                           encoding="utf-8", newline="\n")
    elif nb_full.exists():
        nb_full.unlink()
    new_path = data_dir / NEW_GDELT_NAME  # local only: read by `archive`, never copied to site/
    if gdelt_new:
        new_path.write_text(_compact(gdelt_new), encoding="utf-8", newline="\n")
    elif new_path.exists():
        new_path.unlink()
    return normalized


def _compact(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"


def world_shapes(countries: dict, step: float = 0.1) -> dict:
    """Every country outline from the kit's Natural Earth admin-0 file (public domain), snapped to `step` degrees:
    the page's land at world zoom and its whole base map when OpenFreeMap can't be reached (as COP does)."""
    feats = []
    for c in countries["countries"]:
        polys = []
        for ring in c["rings"]:
            out = []
            for x, y in ring:
                pt = [round(round(x / step) * step, 2), round(round(y / step) * step, 2)]
                if not out or out[-1] != pt:
                    out.append(pt)
            if len(out) >= 4:
                if out[0] != out[-1]:
                    out.append(out[0])
                polys.append([out])
        if polys:
            feats.append({"type": "Feature", "properties": {"cc": c["cc"]},
                          "geometry": {"type": "MultiPolygon", "coordinates": polys}})
    return {"type": "FeatureCollection", "source": countries["source"] + f"; snapped to {step} degrees for world zoom",
            "features": feats}


def map_countries(snap: dict) -> set[str]:
    """Countries the page may shade or outline: published IODA outages, every OONI row, Cloudflare Radar items."""
    ccs = {o["country"] for o in snap.get("outages") or [] if o.get("indicator_id")}
    ccs |= {c["country"] for c in snap.get("censorship") or []}
    r = snap.get("radar") or {}
    ccs |= {cc for a in r.get("annotations") or [] for cc in a.get("countries") or []}
    ccs |= {a["country"] for a in r.get("anomalies") or [] if a.get("country")}
    b = snap.get("bgp") or {}
    ccs |= {cc for h in b.get("notable_hijacks") or [] for cc in h.get("victim_countries") or []}
    ccs |= {lk["leak_country"] for lk in b.get("notable_leaks") or [] if lk.get("leak_country")}
    if snap.get("znpp"):
        ccs.add("UA")
    return ccs


def country_shapes(countries: dict, wanted: set[str]) -> dict:
    """Full-resolution outlines (the kit's own thinning) of only the countries the page draws, with their bounds."""
    out = [{"type": "Feature", "properties": {"cc": c["cc"], "name": c["name"], "bbox": c["bbox"]},
            "geometry": {"type": "MultiPolygon", "coordinates": [[ring] for ring in c["rings"]]}}
           for c in countries["countries"] if c["cc"] in wanted]
    return {"type": "FeatureCollection", "source": countries["source"], "features": out}


def method_doc(root: Path) -> dict:
    """The registers the page's Method tab lists: indicators, warning problems and sources with their licences."""
    ind = json.loads((root / "doctrine" / "indicators.json").read_text(encoding="utf-8"))
    src = json.loads((root / "doctrine" / "sources.json").read_text(encoding="utf-8"))
    return {
        "indicators": [{"id": i["id"], "text": i["text"]} for i in ind["indicators"]],
        "warning_problems": [{"id": w["id"], "title": w["title"]} for w in ind["warning_problems"]],
        "sources": [{k: s.get(k) for k in ("id", "name", "url", "licence", "grade", "use")} for s in src["sources"]],
    }


def published_snapshot(snap: dict, health: dict) -> dict:
    """The snapshot as the site serves it: each lane's last_ok and failures are this run's, from the feed's health
    block. The working copy in data/ keeps the previous run's under the same names, because source_health counts on
    from them."""
    if not snap.get("collection"):
        return snap
    return {**snap, "collection": {**snap["collection"],
                                   "last_ok": {k: v["last_ok"] for k, v in health.items() if v.get("last_ok")},
                                   "failures": {k: v["failures"] for k, v in health.items()}}}


def build_site(root: Path = ROOT) -> dict[str, str]:
    snap_path = root / "data" / "snapshot.json"
    snap = json.loads(snap_path.read_text(encoding="utf-8")) if snap_path.exists() else build_snapshot()
    feed_doc = feed.build_feed(snap)
    countries = json.loads((root / "doctrine" / "kit" / "geo" / "countries.json").read_text(encoding="utf-8"))

    files = {
        "data/snapshot.json": json.dumps(published_snapshot(snap, feed_doc["health"]), indent=2, ensure_ascii=False) + "\n",
        "data/feed.geojson": json.dumps(feed_doc, indent=2, ensure_ascii=False) + "\n",
        "data/world.geojson": _compact(world_shapes(countries)),
        "data/countries.geojson": _compact(country_shapes(countries, map_countries(snap))),
        "data/method.json": json.dumps(method_doc(root), indent=1, ensure_ascii=False) + "\n",
        # the quarterly digest (quarterly.html) from the settled days in history/, which the repository carries
        f"data/{quarters.NAME}": json.dumps(quarters.build(
            quarters.read_rows(root / "history" / archive.TRENDS_FILE),
            {c["cc"]: c["name"] for c in countries["countries"]}), indent=1, ensure_ascii=False) + "\n",
    }
    # The EIA-930 hours the next run carries (collect wrote them beside the snapshot); published from live runs only.
    hours_src = root / "data" / eia.CARRY_NAME
    if snap.get("mode") == "live" and hours_src.exists():
        files[f"data/{eia.CARRY_NAME}"] = hours_src.read_text(encoding="utf-8")
    elif (root / "site" / "data" / eia.CARRY_NAME).exists():
        (root / "site" / "data" / eia.CARRY_NAME).unlink()
    counts_src = root / "data" / gdelt.CARRY_NAME  # GDELT's per-file matches, likewise
    if snap.get("mode") == "live" and counts_src.exists():
        files[f"data/{gdelt.CARRY_NAME}"] = counts_src.read_text(encoding="utf-8")
    elif (root / "site" / "data" / gdelt.CARRY_NAME).exists():
        (root / "site" / "data" / gdelt.CARRY_NAME).unlink()
    trends_src = root / "data" / trends.NAME  # the daily series per country; published from live runs only
    if snap.get("mode") == "live" and trends_src.exists():
        files[f"data/{trends.NAME}"] = trends_src.read_text(encoding="utf-8")
    elif (root / "site" / "data" / trends.NAME).exists():
        (root / "site" / "data" / trends.NAME).unlink()
    nf_src = root / "data" / noisefloor_context.NAME  # context for the Satellite tab; published from live runs only
    if snap.get("mode") == "live" and nf_src.exists():
        files[f"data/{noisefloor_context.NAME}"] = nf_src.read_text(encoding="utf-8")
    elif (root / "site" / "data" / noisefloor_context.NAME).exists():
        (root / "site" / "data" / noisefloor_context.NAME).unlink()
    swx_src = root / "data" / space_weather.NAME  # space weather beside outages and satellite reports; live runs only
    if snap.get("mode") == "live" and swx_src.exists():
        files[f"data/{space_weather.NAME}"] = swx_src.read_text(encoding="utf-8")
    elif (root / "site" / "data" / space_weather.NAME).exists():
        (root / "site" / "data" / space_weather.NAME).unlink()
    gf_src = root / "data" / geo_fleet.NAME  # GEO fleets and Orbit's events, for the Satellite tab; live runs only
    if snap.get("mode") == "live" and gf_src.exists():
        files[f"data/{geo_fleet.NAME}"] = gf_src.read_text(encoding="utf-8")
    elif (root / "site" / "data" / geo_fleet.NAME).exists():
        (root / "site" / "data" / geo_fleet.NAME).unlink()
    nb_src = root / "data" / netblocks.NAME  # every NetBlocks post parsed, with its link (excerpt: recent posts only)
    if snap.get("mode") == "live" and nb_src.exists():
        files[f"data/{netblocks.NAME}"] = nb_src.read_text(encoding="utf-8")
    elif (root / "site" / "data" / netblocks.NAME).exists():
        (root / "site" / "data" / netblocks.NAME).unlink()
    src_dir = root / "site_src"
    if src_dir.exists():
        for p in sorted(src_dir.rglob("*")):
            if p.is_file():
                files[p.relative_to(src_dir).as_posix()] = (p.read_bytes() if p.suffix == ".png"
                                                            else p.read_text(encoding="utf-8"))

    # The page's copy of the kit's functions (app.js imports emptyResult from it).
    files["tic-doctrine.js"] = (root / "doctrine" / "kit" / "js" / "tic-doctrine.js").read_text(encoding="utf-8")

    if "index.html" in files:  # a dated reading in the page itself, for a reader without JavaScript
        files["index.html"] = static_reading.fill(files["index.html"], snap, feed_doc, root / "history" / "log")

    out_dir = root / "site"
    out_dir.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            dest.write_bytes(text)
        else:
            dest.write_text(text, encoding="utf-8", newline="\n")
    # Subscribable feeds (kit 0.6.36): Atom and JSON Feed of every item, one pair for the anomalies and warnings, and
    # one per kind of item (the second part of the item id), under site/feeds/.
    tic_feeds.build(feed_doc, out_dir / "feeds", site=feed.SITE, title="Blackout", by=[("kind", "id:2")],
                    views=[("anomalies", "tier", ["anomaly", "warning"])], known={"kind": list(FEED_KINDS)})
    return files


# The kinds of item (the second part of an item id) that get a feed of their own even when none is in the feed this
# run, so a subscription never breaks.
FEED_KINDS = ("outage", "region-outage", "access-net", "ooni", "corridor", "radar-outage", "radar-anomaly", "bgp-hijack", "bgp-leak",
              "provider-status", "provider-net", "provider-concurrent", "public", "netblocks", "faa", "night-lights",
              "us-power", "us-demand", "znpp-power", "satcom", "satcom-short", "telescope", "burst")


def check_all(root: Path = ROOT) -> list[str]:
    errs = registers.check(root / "doctrine")
    regs = registers.ids(root / "doctrine")
    feed_path = root / "site" / "data" / "feed.geojson"
    if not feed_path.exists() or not (root / "site" / "feeds" / "index.json").exists():
        build_site(root)
    errs += [f"feeds: {e}" for e in tic_feeds.check_dir(root / "site" / "feeds")]
    feed_doc = json.loads(feed_path.read_text(encoding="utf-8"))
    for feat in feed_doc.get("features", []):
        fid = (feat.get("properties") or {}).get("id", "?")
        for std, sev, msg in contract.check(feat, regs):
            if sev == "error":
                errs.append(f"{fid}: {std}: {msg}")
    # The header too: a feed that states contract_rev 2.1 is held to the 2.1 health shape (kit 0.6.0).
    header = {k: v for k, v in feed_doc.items() if k != "features"}
    for std, sev, msg in contract.check_header(header):
        if sev == "error":
            errs.append(f"feed header: {std}: {msg}")
    return errs


def private_netblocks(cmd: str, private: Path, root: Path = ROOT) -> int:
    """archive-full and retire-legacy: NetBlocks' posts with their excerpts, kept outside every published folder.
    Prints counts only (this repo's logs are public)."""
    legacy = root / "history" / archive.NETBLOCKS_FILE
    private = private.resolve()
    for public in (root / "history", root / "site", root / "site_src"):
        if public.resolve() in [private, *private.parents]:
            print(f"::error::--dir must not be under {public.name}/: the excerpts are never archived in public")
            return 1
    if cmd == "archive-full":
        src = root / "data" / netblocks.FULL_NAME
        posts = json.loads(src.read_text(encoding="utf-8"))["posts"] if src.exists() else None
        n = archive.netblocks_full(private, posts, legacy)
        print(f"[blackout:archive-full] NetBlocks posts: {n['posts']} new"
              + ("" if posts is not None else " (the lane was not read this run)")
              + f", {n['legacy']} taken from the old public file")
        return 0
    try:
        k = archive.retire_netblocks_legacy(private, legacy)
    except RuntimeError as exc:
        print(f"::error::{exc}")
        return 1
    print(f"[blackout:retire-legacy] old public history/{archive.NETBLOCKS_FILE}: "
          + (f"removed ({k} posts, all in the private copy)" if k else "not present"))
    return 0


COVERAGE_DAYS = 7          # the weekly stored-against-listed count of provider incidents


def _listed_ended(since: datetime, fetch) -> tuple[list[dict], list[str]]:
    """(incidents each provider's own history lists as ended at or after `since`, ids of feeds read). Only the feeds
    whose format can tell which incidents ended (status_feeds.RESOLVED); a feed that fails is left out."""
    ended, read = [], []
    for f in status_feeds.FEEDS:
        if f["format"] not in status_feeds.RESOLVED:
            continue
        try:
            found = status_feeds.RESOLVED[f["format"]](fetch(f.get("history_url") or f["url"]), since)
        except Exception as exc:
            print(f"[blackout:coverage] {f['id']}: not read: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
            continue
        read.append(f["id"])
        ended += [{**i, "feed": f["id"], "provider": f["provider"], "provider_label": f["label"]} for i in found]
    return ended, read


def coverage(root: Path = ROOT, since: datetime | None = None, backfill: bool = False, now: datetime | None = None,
             fetch=status_feeds._get) -> dict:
    """Count the incidents each provider lists as ended since `since` (a week ago by default) against those in the
    history log, and append the counts to history/provider-coverage.jsonl. With `backfill`, the missing ones are
    appended to history/backfill/provider-incidents.jsonl as ended history lines marked `backfilled`."""
    now = now or datetime.now(timezone.utc)
    since = since or now - timedelta(days=COVERAGE_DAYS)
    ended, read = _listed_ended(since, fetch)
    hist = root / "history"
    stored = {x["id"] for x in history.read_days(hist, since.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d"))}
    extra = hist / "backfill" / "provider-incidents.jsonl"
    if extra.exists():
        stored |= {json.loads(l)["id"] for l in extra.read_text(encoding="utf-8").splitlines() if l.strip()}
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    features = feed.resolved_features({"mode": "live", "generated_at": stamp, "provider_resolved": ended})
    missing = [f for f in features if f["properties"]["id"] not in stored]
    lanes = {f["id"]: f["source_id"] for f in status_feeds.FEEDS}
    per_feed = {}
    for i in read:
        mine = [f for f in features if f["properties"]["id"].startswith(f"blackout:provider-status:{i}:")]
        per_feed[i] = {"listed": len(mine), "stored": sum(f["properties"]["id"] in stored for f in mine)}
    row = {"at": stamp, "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "listed": len(features),
           "stored": len(features) - len(missing), "feeds": per_feed,
           "missing": sorted(f["properties"]["id"] for f in missing)}
    hist.mkdir(parents=True, exist_ok=True)
    with (hist / "provider-coverage.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    if backfill and missing:
        extra.parent.mkdir(parents=True, exist_ok=True)
        ends = {f"blackout:provider-status:{e['feed']}:": e for e in ended}
        with extra.open("a", encoding="utf-8", newline="\n") as fh:
            for f in missing:
                pid = f["properties"]["id"]
                feed_id = pid.split(":")[2]
                line = {"format": history.FORMAT, "at": stamp, "change": "ended", "id": pid, "subject_id": pid,
                        "program": "blackout", "lane": lanes[feed_id], "ended_at": f["properties"].get("valid_until"),
                        "seen_live": False, "backfilled": True, "item": f}
                fh.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"coverage: {row['stored']} of {row['listed']} listed provider incidents stored since {row['since']}"
          + (f"; {len(missing)} backfilled" if backfill else ""))
    return row


def coverage_due(root: Path, now: datetime) -> bool:
    p = root / "history" / "provider-coverage.jsonl"
    if not p.exists():
        return True
    last = json.loads(p.read_text(encoding="utf-8").strip().splitlines()[-1])["at"]
    return now - datetime.fromisoformat(last.replace("Z", "+00:00")) >= timedelta(days=COVERAGE_DAYS)


def log_history(root: Path = ROOT) -> int:
    """The kit's history step (tic-history/1) on the built feed, with the provider incidents that ended since the
    last run passed as `caught`: fills last_change on the feed and writes site/data/ended.geojson."""
    feed_path = root / "site" / "data" / "feed.geojson"
    built = json.loads(feed_path.read_text(encoding="utf-8"))
    snap = json.loads((root / "data" / "snapshot.json").read_text(encoding="utf-8"))
    now = history.run_time(built)
    caught = feed.resolved_features(snap)
    lines = history.run(built, root / "history", now, built.get("health"), caught=caught,
                        lane_of=history.mapped_lane({}), fill=True, edits=True)
    compact = {"ensure_ascii": False, "separators": (",", ":")}
    feed_path.write_text(json.dumps(built, **compact), encoding="utf-8", newline="\n")
    state = history.load_state(root / "history")
    ended = history.ended_collection(root / "history", state, now, history.ENDED_DAYS, built.get("program"))
    (root / "site" / "data" / "ended.geojson").write_text(json.dumps(ended, **compact), encoding="utf-8",
                                                          newline="\n")
    n = {c: sum(1 for x in lines if x["change"] == c) for c in ("new", "changed", "edited", "ended")}
    between = sum(1 for x in lines if x["change"] == "ended" and x.get("seen_live") is False)
    print(f"history: {n['new']} new, {n['changed']} changed, {n['edited']} edited, {n['ended']} ended ({between} resolved between runs); "
          f"{len(state.get('open') or {})} open; {len(ended['features'])} ended in the last {history.ENDED_DAYS} days")
    if snap.get("mode") == "live" and coverage_due(root, now):
        try:
            coverage(root, now=now)
        except Exception as exc:  # the count is a check; it never fails the history step
            print(f"::warning::provider coverage count failed: {type(exc).__name__}: {exc}"[:300])
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Blackout connectivity & cable outage monitor.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c_col = sub.add_parser("collect")
    c_col.add_argument("--live", action="store_true")
    sub.add_parser("build")
    sub.add_parser("archive")
    sub.add_parser("history")
    c_cov = sub.add_parser("coverage")
    c_cov.add_argument("--since", help="ISO 8601 UTC; default a week ago")
    c_cov.add_argument("--backfill", action="store_true", help="store the listed incidents the log lacks")
    for name in ("archive-full", "retire-legacy"):
        s = sub.add_parser(name)
        s.add_argument("--dir", required=True, help="folder holding the private netblocks-posts.jsonl")
    sub.add_parser("check")
    args = ap.parse_args(argv)

    if args.cmd == "coverage":
        since = datetime.fromisoformat(args.since.replace("Z", "+00:00")) if args.since else None
        coverage(since=since, backfill=args.backfill)
        return 0
    if args.cmd == "history":
        return log_history()
    if args.cmd == "collect":
        snap = collect(live=args.live)
        probs = snap.get("collection", {}).get("problems", [])
        drops = sum(1 for w in snap["asn_watch"] if w.get("indicator_id"))
        print(f"Collected ({snap['mode']}) {len(snap['outages'])} outages, {len(snap['censorship'])} OONI rows, "
              f"{len(snap['corridor_alerts'])} cable alerts, {len(snap['tips'])} suite tips, "
              f"{len(snap['asn_watch'])}/{len(snap['asn_watchlist'])} watched networks read ({drops} with BO-IND-6), "
              f"{len(snap['access_watch'])}/{len(snap['access_watchlist'])} access networks read "
              f"({sum(1 for w in snap['access_watch'] if w.get('indicator_id'))} with BO-IND-24), "
              f"{len(snap['region_outages'])} region outages (BO-IND-23), "
              f"{len(snap['provider_incidents'])} open provider incidents, "
              f"{len((snap.get('radar') or {}).get('annotations') or [])} Radar outages and "
              f"{len((snap.get('radar') or {}).get('anomalies') or [])} verified Radar anomalies, "
              f"{len((snap.get('bgp') or {}).get('notable_hijacks') or [])} widely seen BGP hijacks and "
              f"{len((snap.get('bgp') or {}).get('notable_leaks') or [])} large route leaks, "
              f"{len((snap.get('eia') or {}).get('notable') or [])} US balancing authorities under forecast, "
              f"{len((snap.get('faa') or {}).get('events') or [])} FAA ground-stop events, "
              f"{len((snap.get('bluesky') or {}).get('surges') or [])} Bluesky and "
              f"{len((snap.get('gdelt') or {}).get('surges') or [])} GDELT outage-report surges; "
              f"{len(probs)} problems.")
        if LET_GO:  # a let-go source may still hold pool threads that Python would wait for at exit; its files are
            #         written, so leave now rather than outlive the job's limit
            print(f"[blackout:collect] let go at their time budget: {', '.join(LET_GO)}; exiting without them",
                  file=sys.stderr, flush=True)
            sys.stdout.flush()
            os._exit(0)
        return 0
    if args.cmd == "archive":
        errs = archive_all(ROOT)
        for e in errs:
            print("  - ARCHIVE FAILED:", e, file=sys.stderr)
        return 1 if errs else 0
    if args.cmd in ("archive-full", "retire-legacy"):
        return private_netblocks(args.cmd, Path(args.dir))
    if args.cmd == "build":
        files = build_site(ROOT)
        print(f"Built site/ ({len(files)} files).")
        return 0
    if args.cmd == "check":
        errs = check_all(ROOT)
        for e in errs:
            print("  -", e)
        print(f"Blackout check: {'PASS' if not errs else f'FAIL ({len(errs)} problems)'}")
        return 1 if errs else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
