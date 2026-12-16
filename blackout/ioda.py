"""Georgia Tech IODA (Internet Outage Detection and Analysis) collector and normalizer.

Live collection (checked against the real API, 12 Nov 2026):
  1. /v2/outages/events lists outage events. Each has `location` ("country/IR"), `location_name`, `start` and
     `duration` (seconds), `datasource` and `score`. The score is IODA's severity magnitude (often in the thousands),
     not a percentage, so it is kept as `ioda_score` and never shown as a drop.
  2. A country's BGP, active-probing and darknet events are grouped into incidents (`incidents`): events that start
     together, and one datasource's back-to-back events. A fresh outage inside a standing event (a darknet dip open
     for two weeks, say) is its own incident, measured over its own hours.
  3. For each incident (up to MAX_INCIDENTS a country), one /v2/signals/raw/country/<cc> read with no datasource
     named gives every signal's time series. The drop is the median during the incident against the median of the 7 days before it, per
     datasource, and the z-score is against that same 7-day window. Nothing is estimated when a series is
     missing. A country publishes one record: its incident that meets BO-IND-1, else a
     BGP or active-probing drop of 20% or more, else a single-signal dip (BO-IND-4).

Slow answers (16 Dec 2026). From 13 Dec IODA took 28-67 s to answer a query it had not cached (a repeat answered in
0.3 s), so every run gave up at the old 30 s timeout on the events read. A signals read with no datasource took
43 s, as long as a one-datasource read (41 s), and carries all three signals at the same 1800 s step for an 8-day
window; four reads sent at once all answered within 29 s. So each read now waits up to TIMEOUT_S, an incident is
one read instead of three, and the incidents are read WORKERS at a time under DEADLINE_S. On 16 Dec 40 countries
needed 41 incidents measured: 123 reads one after another before, 41 reads in about five rounds now.
"""
from __future__ import annotations

import json
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from tic_doctrine import geo

API = "https://api.ioda.inetintel.cc.gatech.edu/v2"
USER_AGENT = "Blackout/0.2 (+https://theintelligence.company)"

# IODA datasource -> Blackout field. gtr (Google traffic), mozilla and the ping loss/latency series are not used.
SIGNALS = {"bgp": "bgp_drop_pct", "ping-slash24": "probing_drop_pct", "merit-nt": "darknet_drop_pct"}
LABELS = {"bgp": "BGP", "ping-slash24": "active probing", "merit-nt": "darknet"}
# What a single moved signal measures, in an item's words (24 Nov 2026: Sweden read "98.7% connectivity
# drop" while BGP and active probing held, the darknet alone having fallen). Only a drop in more than one signal is
# called a connectivity drop.
SIGNAL_WORDS = {"bgp": "routed address space (BGP)", "ping-slash24": "active probing",
                "merit-nt": "darknet (unsolicited traffic)"}
SIGNAL_NOTES = {"merit-nt": " The darknet signal counts unsolicited traffic reaching the Merit Network Telescope, "
                            "not traffic people send or receive."}

BASELINE_DAYS = 7
MIN_DROP_PCT = 20.0          # below this an event is not kept at all (BO-IND-2 needs >=20%)
IND1_DROP_PCT = 25.0         # BO-IND-1: drop_pct >= 25 and duration_minutes >= 30
IND1_MIN_MINUTES = 30
IND4_BGP_MAX = 5.0           # BO-IND-4: BGP steady (< 5%) while probing or darknet drops >= 25%
# A signal whose baseline median is under its floor is too few counts to measure a drop on (15 Nov 2026 review: DR
# Congo's darknet went 1.92 -> 0.31, about two per 30-minute bin, and was published as an 83.8% drop). It is listed
# under low_count and never sets the headline. The unit is IODA's own: /24 blocks for BGP and active probing, unique
# source IPs for darknet; 20 means a 25% drop is at least five of them.
MIN_BASELINE = {"bgp": 20.0, "ping-slash24": 20.0, "merit-nt": 20.0}
# Grouping a country's events into incidents (7 Dec 2026 review: every event of a country was merged into one span
# from the first start to the last end, so a darknet event open since 23 Nov set a two-week window in seven
# countries, and a three-hour BGP and probing fall inside it would have measured as "BGP no drop").
INCIDENT_START_S = 7200   # events that start within 2 h of an incident's start belong to it
EPISODE_GAP_S = 3600      # so does a datasource's next event within 1 h of its last one's end (IODA reports one
                          # long fall as back-to-back events)
MAX_INCIDENTS = 3         # measured per country, highest IODA score first
MIN_INCIDENT_S = 600      # a shorter incident is not measured
TIMEOUT_S = 90            # one read through _slow_get (slow answers, module docstring): every IODA lane but trends' own
WORKERS = 8               # incidents read at once
DEADLINE_S = 260          # no signals read starts after this, nor waits past it (collector budget 300 s)
BREAK_AFTER = 6           # a lane stops asking IODA after this many failed reads in a row (Breaker)


def resolve_country(cc: str, fallback_name: str | None = None) -> tuple[str, float | None, float | None]:
    """(name, lat, lon) for an ISO alpha-2 code from the kit's Natural Earth label points; lat/lon None if unknown."""
    code = (cc or "").strip().upper()
    pt = geo.point(code)
    name = fallback_name or geo.name(code) or code
    if pt and len(pt) == 2:
        return name, float(pt[0]), float(pt[1])
    return name, None, None


def _num(v) -> float | None:
    return None if v is None else float(v)


def duration_text(minutes: float) -> str:
    """A duration a reader takes in at a glance: "45 min", "1 h 15 min", "56 h", "3 d 4 h" (the page's durText)."""
    m = int(round(minutes))
    if m < 60:
        return f"{m} min"
    if m < 600:
        h, r = divmod(m, 60)
        return f"{h} h {r} min" if r else f"{h} h"
    h = int(round(m / 60))
    if h < 72:
        return f"{h} h"
    d, r = divmod(h, 24)
    return f"{d} d {r} h" if r else f"{d} d"


def _iso(ts: int | float) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _coverage(c) -> dict | None:
    """{signal, points, expected, fraction} for the signal that set the headline, or None when it was not counted."""
    if not isinstance(c, dict) or not isinstance(c.get("expected"), int) or c["expected"] <= 0:
        return None
    pts = c.get("points") if isinstance(c.get("points"), int) else 0
    return {"signal": c.get("signal"), "points": pts, "expected": c["expected"],
            "fraction": round(min(1.0, pts / c["expected"]), 2)}


def normalize_ioda_events(raw_events: list[dict]) -> list[dict]:
    """Normalize per-country outage records (live, from fetch_ioda_live, or seed) into Blackout outage records.

    Drops that were not measured stay None; nothing is filled in from another datasource. indicator_id is set only
    when the record meets BO-IND-1 or BO-IND-4; records below both (20-25% drops) are kept for BO-IND-2 corridor
    correlation but not published on their own."""
    out = []
    for ev in raw_events:
        cc = (ev.get("country") or "").upper()
        if not cc and str(ev.get("location", "")).startswith("country/"):
            cc = str(ev["location"]).split("/", 1)[1].upper()
        if len(cc) != 2 or not ev.get("start_time") or ev.get("duration_minutes") is None:
            continue
        cname, def_lat, def_lon = resolve_country(cc, ev.get("country_name"))
        lat = _num(ev.get("lat")) if ev.get("lat") is not None else def_lat
        lon = _num(ev.get("lon")) if ev.get("lon") is not None else def_lon
        if lat is None or lon is None:
            continue
        drops = {f: _num(ev.get(f)) for f in SIGNALS.values()}
        measured = [v for v in drops.values() if v is not None]
        if not measured:
            continue
        drop_pct = round(max(measured), 1)
        if drop_pct < MIN_DROP_PCT:
            continue
        bgp, probing, darknet = drops["bgp_drop_pct"], drops["probing_drop_pct"], drops["darknet_drop_pct"]
        duration_min = int(ev["duration_minutes"])
        corroborated = bgp is not None and probing is not None and bgp >= 20.0 and probing >= 20.0
        artefact = bgp is not None and bgp < IND4_BGP_MAX and max(probing or 0.0, darknet or 0.0) >= IND1_DROP_PCT
        # BO-IND-1 is defined on BGP or active probing (doctrine/indicators.json); darknet alone never meets it.
        core = [v for v in (bgp, probing) if v is not None]
        if artefact:
            indicator_id = "BO-IND-4"
        elif core and max(core) >= IND1_DROP_PCT and duration_min >= IND1_MIN_MINUTES:
            indicator_id = "BO-IND-1"
        else:
            indicator_id = None
        dropped = [ds for ds, f in SIGNALS.items() if drops[f] is not None and drops[f] >= 15.0]
        datasource = "+".join(dropped) if dropped else "none above 15%"
        single = dropped[0] if len(dropped) == 1 else None  # one signal moved: named, never "connectivity drop"
        parts = [f"{LABELS[ds]} -{round(drops[f], 1)}%" if drops[f] > 0 else f"{LABELS[ds]} no drop"
                 for ds, f in SIGNALS.items() if drops[f] is not None]
        zscore = ev.get("baseline_zscore")
        low = ev.get("low_count") or {}
        low_note = "".join(f" {LABELS[ds]} left out: its baseline median, {b}, is under the floor of "
                           f"{MIN_BASELINE[ds]:g}." for ds, b in sorted(low.items()) if ds in LABELS)
        out.append({
            "id": ev.get("id") or f"ioda-{cc.lower()}-{ev['start_time'][:13]}",
            "country": cc,
            "country_name": cname,
            "lat": lat,
            "lon": lon,
            "asn": ev.get("asn"),
            "asn_name": ev.get("asn_name"),
            "bgp_drop_pct": None if bgp is None else round(bgp, 1),
            "probing_drop_pct": None if probing is None else round(probing, 1),
            "darknet_drop_pct": None if darknet is None else round(darknet, 1),
            "drop_pct": drop_pct,
            "baseline_zscore": None if zscore is None else round(float(zscore), 2),
            "baseline_ref": ev.get("baseline_ref"),
            "low_count": low,
            "ooni_window": ev.get("ooni_window"),  # set by collect for BO-IND-1 outages (ooni.fetch_outage_window)
            "ooni_findings": ev.get("ooni_findings") or [],  # set by collect: OONI Findings with overlapping dates
            "ioda_score": ev.get("ioda_score"),
            "ioda_datasources": ev.get("ioda_datasources") or [],
            "duration_minutes": duration_min,
            "datasource": datasource,
            "single_signal": single,
            "coverage": _coverage(ev.get("coverage")),
            "corroborated": corroborated,
            "indicator_id": indicator_id,
            "start_time": ev["start_time"],
            "summary": ev.get("summary") or (
                f"{cname} ({cc}): {SIGNAL_WORDS[single]} down {drop_pct}% ({', '.join(parts)}) "
                f"over {duration_text(duration_min)}, against the same hours of the 7 days before; the only one of "
                f"IODA's signals to move.{SIGNAL_NOTES.get(single, '')}{low_note}" if single else
                f"{cname} ({cc}): {drop_pct}% connectivity drop ({', '.join(parts)}) "
                f"over {duration_text(duration_min)}, against the same hours of the 7 days before.{low_note}"
            ),
        })
    out.sort(key=lambda r: (-r["drop_pct"], r["country"], r["id"]))
    return out


def _get_json(url: str, timeout: float = 30) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(8_000_000))


def _series(payload: dict) -> list[dict]:
    """The list of signal series in a /signals/raw response (data is a list holding one list of series)."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list) and data and isinstance(data[0], list):
        return [s for s in data[0] if isinstance(s, dict)]
    if isinstance(data, list):
        return [s for s in data if isinstance(s, dict)]
    return []


def signal_drop(series: dict, start: int, end: int, baseline_days: int = BASELINE_DAYS,
                same_hours: bool = True) -> dict | None:
    """Drop of one IODA series during [start, end) against the median of the baseline_days before start.

    With same_hours (the default since 16 Nov 2026), the baseline keeps only the points at the same times of day as
    the event, so a night-time event is not measured against daytime traffic. An event of 24 h or more uses every
    point. Returns {drop_pct, zscore, baseline, current, points, expected} or None when either window has no
    numeric values. expected is the number of the series' steps in [start, end): points / expected is the event
    window's coverage (the kit's coverage_fraction, the share of expected observations received)."""
    t0, step = int(series.get("from", 0)), int(series.get("step") or 0)
    vals = series.get("values") or []
    if not step or not vals:
        return None
    base_from = start - baseline_days * 86400
    base, cur = [], []
    for i, v in enumerate(vals):
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        t = t0 + i * step
        if base_from <= t < start:
            if same_hours and end - start < 86400 and (t - start) % 86400 >= end - start:
                continue
            base.append(float(v))
        elif start <= t < end:
            cur.append(float(v))
    if len(base) < 3 or not cur:
        return None
    b_med = statistics.median(base)
    if b_med <= 0:
        return None
    c_med = statistics.median(cur)
    sd = statistics.pstdev(base)
    first, last = -(-(start - t0) // step), -(-(end - t0) // step)  # grid steps at or after start, and before end
    return {
        "drop_pct": round(max(0.0, (b_med - c_med) / b_med * 100.0), 1),
        "zscore": round((c_med - statistics.fmean(base)) / sd, 2) if sd > 0 else None,
        "baseline": round(b_med, 2),
        "current": round(c_med, 2),
        "points": len(cur),
        "expected": max(last - max(first, 0), len(cur)),
    }


def incidents(events: list[dict]) -> list[dict]:
    """Group one country's IODA events ({start, end, datasource, score}) into incidents, earliest first:
    [{start, end, score, datasources}].

    An event joins an incident when its datasource's last event there ended within EPISODE_GAP_S of its start (one
    long fall, reported as back-to-back events), or when it starts within INCIDENT_START_S of the incident's start
    (the BGP and probing events of one outage start together). Anything else opens a new incident, so a fresh outage
    inside a standing event is measured over its own hours and never over the standing event's."""
    out: list[dict] = []
    for ev in sorted(events, key=lambda e: (e["start"], e["end"])):
        ds = ev["datasource"]
        home = (next((g for g in out if ds in g["_ends"] and ev["start"] <= g["_ends"][ds] + EPISODE_GAP_S), None)
                or next((g for g in out if ev["start"] - g["start"] <= INCIDENT_START_S), None))
        if home is None:
            home = {"start": ev["start"], "end": ev["end"], "score": 0.0, "datasources": set(), "_ends": {}}
            out.append(home)
        home["end"] = max(home["end"], ev["end"])
        home["score"] = max(home["score"], ev["score"])
        home["datasources"].add(ds)
        home["_ends"][ds] = max(home["_ends"].get(ds, ev["end"]), ev["end"])
    return [{k: v for k, v in g.items() if k != "_ends"} for g in out]


class Breaker:
    """One lane's run of failed IODA reads. After BREAK_AFTER failures in a row the lane stops asking: every later read
    fails at once, saying so. In the 16 Dec 2026 17:29Z run IODA answered about 50 reads with HTTP 500, a dropped TLS
    connection or a timeout; the country lane ran to its 260 s deadline and the watched networks took 138 s more, so the
    satellite lane, read after them, had 138 s left and was let go unread."""

    def __init__(self, after: int = BREAK_AFTER):
        self.after, self.failed, self.tripped = after, 0, False
        self._lock = threading.Lock()

    def check(self):
        if self.tripped:
            raise ConnectionError(f"not read: IODA failed {self.after} reads in a row, so this lane stopped asking")

    def ok(self):
        with self._lock:
            self.failed = 0

    def fail(self):
        with self._lock:
            self.failed += 1
            self.tripped = self.tripped or self.failed >= self.after


def _slow_get(url: str, deadline: float | None = None, tries: int = 2, breaker: Breaker | None = None) -> dict:
    """_get_json with the longer timeout (TIMEOUT_S), cut short at `deadline` (time.monotonic()). An HTTP 5xx answer
    is tried again once while time is left (IODA answered 500 to a read on 16 Dec 2026 and 200 to the same read
    next). With a `breaker`, a read is not sent once the lane has stopped asking, and its outcome is counted."""
    if breaker is not None:
        breaker.check()
    try:
        for attempt in range(tries):
            left = TIMEOUT_S if deadline is None else min(TIMEOUT_S, deadline - time.monotonic())
            if left < 1:
                raise TimeoutError("not read: the lane's deadline had passed")
            try:
                got = _get_json(url, timeout=left)
            except urllib.error.HTTPError as exc:
                if exc.code < 500 or attempt == tries - 1:
                    raise
                exc.close()
                continue
            if breaker is not None:
                breaker.ok()
            return got
    except Exception:
        if breaker is not None:
            breaker.fail()
        raise
    raise AssertionError("unreachable")


def lane_fetch(deadline_s: float):
    """(fetch, breaker) for one IODA lane: _slow_get under a deadline `deadline_s` from now, with its own Breaker."""
    deadline, breaker = time.monotonic() + deadline_s, Breaker()
    return (lambda url: _slow_get(url, deadline, breaker=breaker)), breaker


def _measure(cc: str, g: dict, end: int, fetch, stats: dict) -> dict | None:
    """One incident's raw record: each signal measured over [g.start, end) against the 7 days before, from one
    signals read of every datasource. None when no signal could be measured; when the read fails, each signal is
    listed in stats["problems"] with its error."""
    rec = {"country": cc, "country_name": None, "start_time": _iso(g["start"]),
           "duration_minutes": (end - g["start"]) // 60, "ioda_score": round(g["score"], 1),
           "ioda_datasources": sorted(g["datasources"]),
           "baseline_ref": (f"median of the same hours of the {BASELINE_DAYS} days before the event, per IODA "
                            "datasource")}
    best, best_ds = None, None
    sq = urllib.parse.urlencode({"from": g["start"] - BASELINE_DAYS * 86400, "until": end, "maxPoints": 600})
    try:
        series = _series(fetch(f"{API}/signals/raw/country/{cc}?{sq}"))
    except Exception as exc:  # network, HTTP or JSON: record it and measure nothing for this incident
        err = f"{type(exc).__name__}: {exc}"[:200]
        stats["problems"].extend({"country": cc, "datasource": ds, "error": err} for ds in SIGNALS)
        return None
    for ds, field in SIGNALS.items():
        s = next((x for x in series if x.get("datasource") == ds), None)
        if s and not rec["country_name"]:
            rec["country_name"] = s.get("entityName")
        m = signal_drop(s, g["start"], end) if s else None
        if m is None:
            continue
        if m["baseline"] < MIN_BASELINE[ds]:
            rec.setdefault("low_count", {})[ds] = m["baseline"]
            continue
        rec[field] = m["drop_pct"]
        if best is None or m["drop_pct"] > best["drop_pct"]:
            best, best_ds = m, ds
    if best is None:
        return None
    rec["baseline_zscore"] = best["zscore"]
    rec["coverage"] = {"signal": best_ds, "points": best["points"], "expected": best["expected"]}
    rec["id"] = f"ioda-{cc.lower()}-{rec['start_time'][:13]}"
    return rec


def _rank(rec: dict) -> tuple | None:
    """How one incident's record ranks among its country's, or None when it would not be kept: BO-IND-1 first, then
    a BGP or active-probing drop of MIN_DROP_PCT or more, then a single-signal dip (BO-IND-4); the larger drop,
    then the later start, breaks a tie."""
    norm = normalize_ioda_events([rec])
    if not norm:
        return None
    o = norm[0]
    core = max([v for v in (o["bgp_drop_pct"], o["probing_drop_pct"]) if v is not None], default=0.0)
    if o["indicator_id"] == "BO-IND-1":
        return 3, core, o["start_time"]
    if o["indicator_id"] == "BO-IND-4":
        return 1, o["drop_pct"], o["start_time"]
    return (2, core, o["start_time"]) if core >= MIN_DROP_PCT else (0, o["drop_pct"], o["start_time"])


def fetch_ioda_live(hours: int = 24, max_countries: int = 40, fetch=None, now: int | None = None
                    ) -> tuple[list[dict], dict]:
    """Live IODA outages for the last `hours`: (normalized outages, run stats).

    One record per country: the incident (see `incidents`) among its BGP, active-probing and darknet events in the
    window that ranks highest once measured on the raw signals (`_rank`). Countries whose only events are Google
    traffic (gtr) are not checked. A country whose signals cannot be read is listed in stats["problems"] and left
    out; nothing is estimated in its place. The incidents are read WORKERS at a time; a read not started by
    DEADLINE_S is listed as a problem, like any other read that failed."""
    breaker = None
    if fetch is None:
        fetch, breaker = lane_fetch(DEADLINE_S)
    now = int(now if now is not None else datetime.now(timezone.utc).timestamp())
    frm = now - hours * 3600
    q = urllib.parse.urlencode({"from": frm, "until": now, "entityType": "country", "limit": 500})
    payload = fetch(f"{API}/outages/events?{q}")
    events = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        raise ValueError("IODA outages/events: no data list in the response")

    by_cc: dict[str, dict] = {}
    for ev in events:
        if not isinstance(ev, dict) or ev.get("datasource") not in SIGNALS:
            continue
        loc = str(ev.get("location") or "")
        if not loc.startswith("country/"):
            continue
        cc = loc.split("/", 1)[1].upper()
        try:
            start = int(ev["start"])
            end = start + int(ev.get("duration") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        g = by_cc.setdefault(cc, {"score": 0.0, "events": []})
        score = float(ev.get("score") or 0.0)
        g["score"] = max(g["score"], score)
        g["events"].append({"start": start, "end": end, "datasource": ev["datasource"], "score": score})

    stats = {"events": len(events), "countries_with_events": len(by_cc), "countries_checked": 0,
             "incidents_measured": 0, "problems": []}
    ranked = sorted(by_cc.items(), key=lambda kv: -kv[1]["score"])[:max_countries]
    work = []  # (country, incident), countries by IODA score, each country's incidents by theirs
    for cc, c in ranked:
        found = [g for g in incidents(c["events"]) if min(g["end"], now) - g["start"] >= MIN_INCIDENT_S]
        work += [(cc, g) for g in sorted(found, key=lambda g: -g["score"])[:MAX_INCIDENTS]]

    def measure(item):  # each read keeps its own problems, merged below in the order above
        cc, g = item
        own = {"problems": []}
        return _measure(cc, g, min(g["end"], now), fetch, own), own["problems"]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        measured = list(pool.map(measure, work))
    best_by_cc: dict[str, list] = {}
    for (cc, _), (rec, problems) in zip(work, measured):
        stats["problems"] += problems
        stats["incidents_measured"] += 1
        best = best_by_cc.setdefault(cc, [None, None])
        rank = _rank(rec) if rec else None
        if rank is not None and (best[1] is None or rank > best[1]):
            best[:] = [rec, rank]
    stats["countries_checked"] = len(best_by_cc)
    stats["stopped_asking"] = bool(breaker and breaker.tripped)  # the collector then skips the watched networks
    raw = [rec for rec, _ in best_by_cc.values() if rec is not None]
    for r in raw:  # IODA's long names ("Iran (Islamic Republic Of)"); prefer the kit's plain ones
        r["country_name"] = geo.name(r["country"]) or r["country_name"]
    return normalize_ioda_events(raw), stats
