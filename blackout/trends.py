"""Daily outage series per country (data/trends.json), rebuilt every live run from the sources' own archives.

Why (20 Nov 2026): 7, 14 and 30-day trends need more days than Blackout's own history log holds (it starts 18 Nov
2026), and IODA and Cloudflare Radar both answer for any past range. So each live run reads DAYS days back from the
sources themselves and counts, per country and UTC day:

  IODA (/v2/outages/events, entityType country; checked 20 Nov 2026: 1,719 events over 61 days in one call)
    episodes        IODA events on BGP, active probing (ping-slash24) or darknet (merit-nt), merged where they overlap
                    in one country, counted on the day the episode starts. An episode made of darknet events alone
                    is not counted, as it adds no outage hours either. Google traffic (gtr) is left out, as in the
                    live lane. Event counts per datasource would count one outage up to three times.
    hours           hours of that day inside a BGP or active-probing event (the BO-IND-1 signals), overlaps counted
                    once; `hours_by_signal` gives each datasource's own hours, darknet included.
    max_score       IODA's largest event score touching the day: a magnitude, never a percentage.
  Cloudflare Radar (annotations/outages, traffic_anomalies; CC BY-NC 4.0)
    radar_outages   outages Cloudflare's analysts annotated, on their start day, with the cause Cloudflare states.
                    An outage named by network only is placed in that network's country (asnsDetails).
    radar_anomalies traffic anomalies Cloudflare verified (TP or VERIFIED) on their start day, not counting those an
                    annotation already covers (they are in radar_outages).
  NetBlocks (its public Bluesky posts, blackout/netblocks.py; added 21 Nov 2026 for partial and regional outages that
  IODA's country signal misses)
    netblocks_posts         NetBlocks posts naming the country, on the UTC day posted
    netblocks_connectivity  of those, posts about the country's internet connectivity (not a platform or service)
    netblocks_by_type       by NetBlocks' own label (Confirmed, Update, Note, ICYMI, other)
    netblocks_levels        levels NetBlocks states ("67% of ordinary levels" -> 67.0), the impact measure
  Satellite networks (blackout/satcom.py; Cloudflare Radar, added 20 Nov 2026 so satellite internet can be broken out
  from cables and fibre) under `satcom`, apart from the country rows:
    pct_of_normal   each UTC day's requests from the network, worldwide and (Starlink) in each of its top countries,
                    as a percent of the median of the 28 days before; a series Radar rounds too thin is left out
  Windows give the mean of those days (`mean_pct`) and how many days had a value.
  Each country also gets `netblocks_usual_30d`: its connectivity posts per 30 days from NetBlocks' first post
  (21 Apr 2023) to the first day of the series, a baseline older than the window.

Standing flags (added 20 Nov 2026): an IODA BGP-only flag set STANDING_HOURS or more a day for
STANDING_DAYS days or more in a row is a routing change that never clears (Bermuda and St Pierre all 60 days on
20 Nov), not a datable outage. Its days, plus the partial BGP-only days at either end of the run, stay in the daily
rows (marked `standing: true`) and are listed in each country's `standing` runs. Each window's `hours` still counts
them and `standing_hours` gives the part that is standing, so `hours - standing_hours` is the counted hours. World
totals give `standing_hours` and `countries_standing`, and `countries_with_outage` leaves out a country whose only
outage hours in the window were standing.

Windows: each of WINDOWS ends on the last complete UTC day (`through`) and is set against the same number of days
just before it. The series is a count of what the sources report: it says how often and how long, not why, and no
trend arrow or judgment is made here. Raw counts are uneven by design of the sources (BGP sees small networks drop
out), so a country is compared with itself, never with another country.

Data gaps (added 29 Dec 2026): IODA can open an event when its own signal comes back after a gap, and the event then
stays open for weeks (Egypt active probing: no data 26 Nov 12:00Z to 30 Nov 04:10Z, first reading back double the
normal, an event from 04:40Z still open on 29 Dec with the signal flat at its normal level). A BGP or active-probing
event of GAP_EVENT_S or more is left out, and listed in notes, when its signal had no data for GAP_MIN_S or more up
to the event's start and the latest day of the event is within ioda.MIN_DROP_PCT of the median before the gap.

Long events (added 30 Dec 2026): IODA lists an event only when it began less than 14 days before a request's `from`,
unless `extendWindow` (seconds) reaches further, so each window asks back to LOOKBACK_DAYS before the first day.
Without it an event older than that vanished from the newest days and the series showed a fall. IODA cuts an event at
each window's end, so of its copies the longest is kept. An event that began before the first day may belong to a
burst the series no longer sees, so the half hour it began in is read once (notes.ioda_start_bins) and a burst's
events are left out. While any such start is unread its event is left out and no day is archived.

Long active-probing events (added 30 Dec 2026): IODA can keep an active-probing event open for weeks after the signal
came back (North Macedonia from 26 Nov, French Polynesia from 3 Dec). An event of LONG_PROBING_S or more counts only
through the last UTC day on which the signal's median was ioda.MIN_DROP_PCT or more under its median of the 14 days
before the event (notes.ioda_long_events). A fall too short to lower any day's median counts through the day the event
began (French Polynesia's power cut of 3 Dec: six readings, one hour). An event with no reading that low is left out.
An event counts in full while no later reading shows the signal back, and when its earlier level is under
ioda.MIN_BASELINE. A day is archived three days after it ends, by what the signal had shown until then.

A source that cannot be read leaves its fields null (never 0) and is listed in `problems`; nothing is carried over or
filled in. Days settled (older than SETTLE_DAYS) are appended once to history/trends-days.jsonl by `archive`, so no
day is lost when it leaves the window.
"""
from __future__ import annotations

import json
import statistics
import time
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone

from blackout import ioda, itu, netblocks, radar

FORMAT = "blackout-trends/1"
NAME = "trends.json"
DAYS = 61          # 60 complete UTC days (two 30-day windows) and today, still open
WINDOWS = (7, 14, 30)
SETTLE_DAYS = 3          # IODA and Radar can still add or close an event for a day or two
IODA_LIMIT = 5000        # per call; a full page means the answer may be cut short, and is listed as a problem
IODA_CHUNK_DAYS = 27     # IODA refuses a window over 28 days without entityCode filters (HTTP 400, seen 17 Dec 2026:
                         # "time window must not exceed 28 days without a specific entityCode filter"), so the
                         # DAYS-day read is sent in windows of this many days and the events are merged
LOOKBACK_DAYS = 180      # how long before the first day an event may have begun (IODA's default is 14 days)
IODA_TRIES = 3           # reads of one IODA window before the run gives up on it (timeouts and dropped connections)
IODA_PAUSE_S = (5.0, 15.0)   # waits before the second and third try
IODA_RETRY_BUDGET_S = 150.0  # no new try starts after this long into the IODA read
IODA_FIELDS = ("episodes", "hours", "hours_by_signal", "max_score")   # a day's IODA fields, carried when IODA is not read
EPISODE_SIGNALS = ("bgp", "ping-slash24", "merit-nt")
HOURS_SIGNALS = ("bgp", "ping-slash24")   # BO-IND-1's signals; darknet alone never makes an outage hour
RADAR_LIMIT = 1000
# IODA's measurement-wide bursts (ioda.py) would swamp any trend, so they are left out and listed in notes.
BURST_BIN_S = ioda.BURST_BIN_S
BURST_COUNTRIES = ioda.BURST_COUNTRIES
GAP_EVENT_S = 3 * 86400  # only events this long are checked for a data gap before them
GAP_MIN_S = 3 * 3600     # missing data this long is a gap (single missing points are common)
GAP_END_S = 2 * 3600     # the gap ends this close before the event starts, or later
GAP_BEFORE_S = 14 * 86400   # how far before the start the signal is read (the baseline and the gap)
GAP_DEADLINE_S = 100.0   # no new gap check starts this long after fetch began
LONG_PROBING_S = 3 * 86400   # an active-probing event this long counts only through its last low day
STANDING_DAYS = 7        # an IODA BGP-only flag set STANDING_HOURS+ a day this many days in a row is standing:
STANDING_HOURS = 18.0    # listed apart, never a datable outage


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _midnight(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def _merge(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _hours_by_day(spans: list[tuple[float, float]], first: float, last: float) -> dict[str, float]:
    """Hours of each UTC day (between first and last, epoch seconds) covered by the merged spans."""
    out: dict[str, float] = {}
    for s, e in _merge(spans):
        s, e = max(s, first), min(e, last)
        while s < e:
            day_end = (_midnight(datetime.fromtimestamp(s, tz=timezone.utc)) + timedelta(days=1)).timestamp()
            cut = min(e, day_end)
            out[_day(s)] = out.get(_day(s), 0.0) + (cut - s) / 3600.0
            s = cut
    return out


ioda_bursts = ioda.ioda_bursts


def _bin(ev: dict) -> int:
    return ioda.burst_bin(ev["start"])


def drop_old_burst_events(events: list[dict], fetch, first: int, previous: dict | None = None,
                          clock=time.monotonic, started: float | None = None) -> tuple[list[dict], dict]:
    """(events without those that began before `first` in a measurement-wide burst, notes). The window requests return
    only a burst's still-open events, so each such half hour is read by itself, once: `previous` (the last published
    trends document) holds the counts already read. An event whose half hour is unread is left out and counted."""
    started = clock() if started is None else started
    known = {k: v for k, v in (((previous or {}).get("notes") or {}).get("ioda_start_bins") or {}).items()
             if isinstance(v, dict)}
    old: dict[int, list[dict]] = {}
    kept = []
    for ev in events:
        try:
            is_old = ev["datasource"] in EPISODE_SIGNALS and float(ev["start"]) < first
        except (KeyError, TypeError, ValueError):
            is_old = False
        if is_old:
            old.setdefault(_bin(ev), []).append(ev)
        else:
            kept.append(ev)
    bins, unread, left_out = {}, 0, []
    # Half hours that carry outage hours are read before darknet-only ones.
    for t, evs in sorted(old.items(), key=lambda kv: (not any(e["datasource"] in HOURS_SIGNALS for e in kv[1]), kv[0])):
        counts = known.get(_iso(t))
        if counts is None:
            try:
                if clock() - started > GAP_DEADLINE_S:
                    raise TimeoutError("start-check time used up")
                q = urllib.parse.urlencode({"from": t, "until": t + BURST_BIN_S, "entityType": "country",
                                            "limit": IODA_LIMIT})
                data = fetch(f"{ioda.API}/outages/events?{q}").get("data")
                if not isinstance(data, list) or len(data) >= IODA_LIMIT:
                    raise ValueError("no complete data list")
                seen: dict[str, set] = {}
                for ev in data + evs:
                    if ev.get("datasource") in EPISODE_SIGNALS and _bin(ev) == t:
                        seen.setdefault(ev["datasource"], set()).add(str(ev.get("location")))
                counts = {ds: len(v) for ds, v in sorted(seen.items())}
            except Exception:  # noqa: BLE001 - counted as unread, and tried again next run
                unread += len(evs)
                continue
        bins[_iso(t)] = counts
        for ev in evs:
            if counts.get(ev["datasource"], 0) >= BURST_COUNTRIES:
                left_out.append({"country": str(ev.get("location")).split("/", 1)[-1].upper(),
                                 "datasource": ev["datasource"], "start": _iso(int(float(ev["start"])))})
            else:
                kept.append(ev)
    return kept, {"ioda_start_bins": dict(sorted(bins.items())), "ioda_starts_unread": unread,
                  "ioda_old_burst_events_left_out": sorted(left_out, key=lambda n: (n["start"], n["country"]))}


def _event_key(ev: dict) -> str:
    return f"{str(ev.get('location')).split('/', 1)[-1].upper()}|{ev.get('datasource')}|{int(float(ev['start']))}"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _points(payload: dict, datasource: str) -> tuple[list[tuple[int, float | None]], int]:
    """[(time, value or None)] and the step of one datasource's series in a /signals/raw response."""
    for s in ioda._series(payload):
        step, t0 = int(s.get("step") or 0), int(s.get("from") or 0)
        if s.get("datasource") == datasource and step:
            return [(t0 + i * step, float(v) if isinstance(v, (int, float)) else None)
                    for i, v in enumerate(s.get("values") or [])], step
    raise ValueError(f"IODA signals: no {datasource} series")


def gap_before(points: list[tuple[int, float | None]], step: int, start: int) -> tuple[int, int] | None:
    """(from, to) of the latest gap of GAP_MIN_S or more that ends within GAP_END_S before `start`, else None."""
    found = None
    run_from = None
    for t, v in points:
        if t >= start:
            break
        if v is None:
            run_from = t if run_from is None else run_from
            continue
        if run_from is not None and t - run_from >= GAP_MIN_S and t >= start - GAP_END_S:
            found = (run_from, t)
        run_from = None
    if run_from is not None and start - run_from >= GAP_MIN_S:
        found = (run_from, start)
    return found


def _gap_check(ev: dict, fetch, now: int) -> dict | None:
    """The note for an event that only follows a data gap, or None when the event stands. Raises when unread."""
    cc, ds, start = str(ev["location"]).split("/", 1)[1].upper(), ev["datasource"], int(float(ev["start"]))
    end = min(start + int(float(ev.get("duration") or 0)), now)

    def read(lo, hi):
        q = urllib.parse.urlencode({"from": lo, "until": hi, "datasource": ds})
        return _points(fetch(f"{ioda.API}/signals/raw/country/{cc}?{q}"), ds)

    # A few hours past the start, so a series that stops at the gap still shows where the data returned.
    points, step = read(start - GAP_BEFORE_S, start + GAP_END_S)
    gap = gap_before(points, step, start)
    if gap is None:
        return None
    base = [v for t, v in points if t < gap[0] and v is not None]
    points, _ = read(max(start, end - 86400), end)
    cur = [v for _, v in points if v is not None]
    if len(base) < 3 or not cur:
        return None
    baseline, current = statistics.median(base), statistics.median(cur)
    if baseline < ioda.MIN_BASELINE[ds] or current < baseline * (1 - ioda.MIN_DROP_PCT / 100.0):
        return None
    return {"country": cc, "name": ioda.resolve_country(cc)[0], "datasource": ds, "start": _iso(start),
            "gap_from": _iso(gap[0]), "gap_to": _iso(gap[1]), "baseline": round(baseline, 1), "current": round(current, 1)}


def drop_gap_events(events: list[dict], fetch, now: int, previous: dict | None = None,
                    clock=time.monotonic, started: float | None = None) -> tuple[list[dict], dict]:
    """(events without those that only follow a data gap, notes). `previous` (the last published trends document)
    saves reading again what was found not to follow a gap, and keeps a left-out event out when this run cannot
    read it."""
    started = clock() if started is None else started
    prior = (previous or {}).get("notes") or {}
    checked = set(prior.get("ioda_gap_checked") or [])
    held = {f"{n['country']}|{n['datasource']}|{n['start']}": n for n in prior.get("ioda_gap_events_left_out") or []}
    bursts = ioda_bursts(events)
    cands = {}
    for ev in events:
        if not isinstance(ev, dict) or ev.get("datasource") not in HOURS_SIGNALS:
            continue
        try:
            s, dur = int(float(ev["start"])), float(ev.get("duration") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if (dur < GAP_EVENT_S or not str(ev.get("location")).startswith("country/")
                or (s // BURST_BIN_S * BURST_BIN_S, ev["datasource"]) in bursts):
            continue
        cands[_event_key(ev)] = ev

    def held_key(k):
        cc, ds, s = k.split("|")
        return f"{cc}|{ds}|{_iso(int(s))}"

    out, keep_checked, unchecked, drop = [], [], [], set()
    for k, ev in sorted(cands.items(), key=lambda kv: (held_key(kv[0]) not in held, -float(kv[1]["duration"]))):
        if k in checked:
            keep_checked.append(k)
            continue
        note = held.get(held_key(k))
        try:
            if clock() - started > GAP_DEADLINE_S:
                raise TimeoutError("gap-check time used up")
            note = _gap_check(ev, fetch, now)
            if note is None:
                keep_checked.append(k)
        except Exception:  # noqa: BLE001 - listed as unchecked; a held verdict stands
            if note is None:
                unchecked.append(k)
        if note is not None:
            drop.add(k)
            out.append(note)
    kept = [ev for ev in events
            if not (isinstance(ev, dict) and ev.get("datasource") in HOURS_SIGNALS and ev.get("start") is not None
                    and str(ev.get("location")).startswith("country/") and _event_key(ev) in drop)]
    return kept, {"ioda_gap_events_left_out": sorted(out, key=lambda n: (n["start"], n["country"])),
                  "ioda_gap_checked": sorted(keep_checked), "ioda_gap_unchecked": len(unchecked)}


def _signal(cc: str, ds: str, lo: int, hi: int, fetch) -> list[tuple[int, float | None]]:
    """One country signal's points from lo to hi, read in windows IODA accepts."""
    out: list[tuple[int, float | None]] = []
    while lo < hi:
        until = min(lo + IODA_CHUNK_DAYS * 86400, hi)
        q = urllib.parse.urlencode({"from": lo, "until": until, "datasource": ds})
        out += [(t, v) for t, v in _points(fetch(f"{ioda.API}/signals/raw/country/{cc}?{q}"), ds)[0] if lo <= t < until]
        lo = until
    return out


def _epoch(iso: str) -> int:
    return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def _day_end(day: str) -> int:
    return _epoch(f"{day}T00:00:00Z") + 86400


def _low_days(ev: dict, fetch, now: int, prior: dict | None) -> dict:
    """The note for one long active-probing event: its earlier level and the last UTC day whose median was
    ioda.MIN_DROP_PCT or more under it. `prior` (the last run's note) saves reading the days before its last one."""
    cc, start = str(ev["location"]).split("/", 1)[1].upper(), int(float(ev["start"]))
    end = min(start + int(float(ev.get("duration") or 0)), now)
    note = {"country": cc, "name": ioda.resolve_country(cc)[0], "start": _iso(start), "event": _event_key(ev)}
    if prior is not None:
        if prior.get("baseline") is None or _epoch(prior["read_to"]) >= end:
            return prior
        baseline, low = prior["baseline"], [prior["last_low_full_day"]] if prior["last_low_full_day"] else []
        read = [prior["last_read_day"]] if prior["last_read_day"] else []
        points = _signal(cc, "ping-slash24", max(start, _day_end(prior["read_to"][:10]) - 86400), end, fetch)
    else:
        points = _signal(cc, "ping-slash24", start - GAP_BEFORE_S, end, fetch)
        base = [v for t, v in points if t < start and v is not None]
        baseline, low, read = round(statistics.median(base), 1) if len(base) >= 3 else None, [], []
        if baseline is None or baseline < ioda.MIN_BASELINE["ping-slash24"]:
            return {**note, "baseline": None, "last_low_day": None, "last_low_full_day": None, "last_read_day": None,
                    "read_to": _iso(end)}
    by_day: dict[str, list[float]] = {}
    for t, v in points:
        if start <= t < end and v is not None:
            by_day.setdefault(_day(t), []).append(v)
    line = baseline * (1 - ioda.MIN_DROP_PCT / 100.0)
    low += [d for d, vs in by_day.items() if statistics.median(vs) <= line]
    if not low and min(by_day.get(_day(start), [baseline])) <= line:   # a fall of a few hours on the day it began
        low = [_day(start)]
    return {**note, "baseline": baseline, "last_low_day": max(low, default=None),
            # The day still being read can change its median, so the next run reads it again.
            "last_low_full_day": max((d for d in low if _day_end(d) <= end), default=None),
            "last_read_day": max(read + list(by_day), default=None), "read_to": _iso(end)}


def _counted_to(note: dict, start: int, end: int) -> int:
    """When a long event stops counting: with its last low day once a later reading shows the signal back, else at its
    own end. An event with no low reading does not count at all."""
    low = note["last_low_day"]
    if note["baseline"] is None or (note["last_read_day"] or "") <= (low or ""):
        return end
    return min(end, _day_end(low)) if low else start


def cut_long_probing(events: list[dict], fetch, now: int, previous: dict | None = None,
                     clock=time.monotonic, started: float | None = None) -> tuple[list[dict], dict]:
    """(events with each long active-probing event ending with its last low day, notes). An event whose signal could
    not be read stays cut when the last run had read the signal back, and else counts in full. Either way it is
    counted in ioda_long_unread and no day is archived."""
    started = clock() if started is None else started
    prior = {n["event"]: n for n in ((previous or {}).get("notes") or {}).get("ioda_long_events") or []}
    bursts = ioda_bursts(events)
    cands = {}
    for i, ev in enumerate(events):
        try:
            if (ev["datasource"] == "ping-slash24" and str(ev["location"]).startswith("country/")
                    and float(ev.get("duration") or 0) >= LONG_PROBING_S
                    and (int(float(ev["start"])) // BURST_BIN_S * BURST_BIN_S, "ping-slash24") not in bursts):
                cands[i] = _event_key(ev)
        except (KeyError, TypeError, ValueError):
            continue
    out, notes, unread = list(events), [], 0
    for i, k in sorted(cands.items(), key=lambda ik: (ik[1] not in prior, ik[1])):
        ev, note = events[i], prior.get(k)
        start = int(float(ev["start"]))
        end = min(start + int(float(ev["duration"])), now)
        try:
            if clock() - started > GAP_DEADLINE_S:
                raise TimeoutError("the time for reading signals is used up")
            note = _low_days(ev, fetch, now, note)
        except Exception:  # noqa: BLE001 - counted as unread, and judged by the last run's note
            unread += 1
            if note is None:
                continue
        cut = _counted_to(note, start, end)
        notes.append({**note, "counted_to": _iso(cut) if cut < end else None})
        out[i] = {**ev, "duration": cut - start} if cut > start else None
    return [ev for ev in out if ev is not None], {
        "ioda_long_events": sorted(notes, key=lambda n: n["event"]), "ioda_long_unread": unread}


def _transient(exc: BaseException) -> bool:
    """A read that failed by waiting too long or by a dropped connection, which a second try may get past."""
    if isinstance(exc, urllib.error.HTTPError):
        return False
    return isinstance(exc, OSError)  # TimeoutError, URLError and ConnectionError are all OSErrors


def ioda_retrying(fetch, tries: int = IODA_TRIES, pause=IODA_PAUSE_S, budget_s: float = IODA_RETRY_BUDGET_S,
                  sleep=time.sleep, clock=time.monotonic):
    """`fetch` that tries a transient failure again after a pause, while `budget_s` from its first call allows. The
    last error is raised when every try fails."""
    start = clock()

    def get(url):
        for attempt in range(tries):
            try:
                return fetch(url)
            except Exception as exc:  # noqa: BLE001
                wait = pause[min(attempt, len(pause) - 1)]
                if attempt == tries - 1 or not _transient(exc) or clock() - start + wait > budget_s:
                    raise
                sleep(wait)
        raise AssertionError("unreachable")
    get.once = fetch   # the plain read, for checks that are not worth a second try
    return get


def carried_ioda(previous: dict | None, first_day: str) -> tuple[dict, dict] | None:
    """({cc: {day: IODA fields}}, info) from the last published trends document, for the days it holds that the new
    series still covers; None when it has no IODA read of its own to carry."""
    if not isinstance(previous, dict) or previous.get("format") != FORMAT or previous.get("mode") != "live":
        return None
    if not (previous.get("read") or {}).get("ioda"):
        return None
    out: dict[str, dict[str, dict]] = {}
    for cc, c in (previous.get("countries") or {}).items():
        for day, r in ((c or {}).get("days") or {}).items():
            if day >= first_day and isinstance(r, dict) and any(k in r for k in IODA_FIELDS):
                out.setdefault(cc, {})[day] = {k: r[k] for k in IODA_FIELDS if k in r}
    info = {"gap_notes": {k: v for k, v in (previous.get("notes") or {}).items() 
                          if k.startswith(("ioda_gap_", "ioda_start", "ioda_old_burst", "ioda_long_"))},
            "generated_at": previous.get("generated_at"), "through_day": previous.get("today"),
            "bursts_left_out": (previous.get("notes") or {}).get("ioda_bursts_left_out") or []}
    return out, info


def ioda_daily(events: list[dict], first: float, last: float, bursts: dict | None = None
               ) -> dict[str, dict[str, dict]]:
    """{cc: {day: {episodes, hours, hours_by_signal, max_score}}} from IODA country events, leaving out the events in
    a measurement-wide burst (ioda_bursts)."""
    bursts = ioda_bursts(events) if bursts is None else bursts
    per: dict[str, dict[str, list]] = {}
    scores: dict[tuple[str, str], float] = {}
    for ev in events:
        if not isinstance(ev, dict) or ev.get("datasource") not in EPISODE_SIGNALS:
            continue
        loc = str(ev.get("location") or "")
        if not loc.startswith("country/"):
            continue
        cc = loc.split("/", 1)[1].upper()
        try:
            s = float(ev["start"])
            e = min(s + float(ev.get("duration") or 0), last)
        except (KeyError, TypeError, ValueError):
            continue
        if (int(s) // BURST_BIN_S * BURST_BIN_S, ev["datasource"]) in bursts:
            continue
        if e <= first or s >= last or e <= s:
            continue
        per.setdefault(cc, {}).setdefault(ev["datasource"], []).append((s, e))
        sc = float(ev.get("score") or 0.0)
        d = max(s, first)
        while d < e:  # the score touches every day the event spans
            key = (cc, _day(d))
            scores[key] = max(scores.get(key, 0.0), sc)
            d = (_midnight(datetime.fromtimestamp(d, tz=timezone.utc)) + timedelta(days=1)).timestamp()
    out: dict[str, dict[str, dict]] = {}
    for cc, by_ds in per.items():
        days: dict[str, dict] = {}

        def row(day):
            return days.setdefault(day, {"episodes": 0, "hours": 0.0, "hours_by_signal": {}, "max_score": None})
        counted = [sp for ds in HOURS_SIGNALS for sp in by_ds.get(ds, [])]
        for s, e in _merge([sp for ds in EPISODE_SIGNALS for sp in by_ds.get(ds, [])]):
            # An episode already running when the window opens is not a new one; one with no BGP or active-probing
            # event in it (darknet alone) adds no outage hours, so it is not an episode here either.
            if s >= first and any(cs < e and ce > s for cs, ce in counted):
                row(_day(s))["episodes"] += 1
        for day, h in _hours_by_day([sp for ds in HOURS_SIGNALS for sp in by_ds.get(ds, [])], first, last).items():
            row(day)["hours"] = round(h, 2)
        for ds in EPISODE_SIGNALS:
            for day, h in _hours_by_day(by_ds.get(ds, []), first, last).items():
                row(day)["hours_by_signal"][ds] = round(h, 2)
        for day, r in days.items():
            r["max_score"] = round(scores[(cc, day)], 1) if (cc, day) in scores else None
        out[cc] = days
    return out


def _radar_countries(a: dict) -> list[str]:
    """Countries a Radar annotation names, or failing that the countries of the networks it names."""
    return radar.network_countries(a)[0]


def radar_daily(outages: list[dict] | None, anomalies: list[dict] | None, first: float, last: float
                ) -> tuple[dict[str, dict[str, dict]], dict]:
    """({cc: {day: {radar_outages: [...], radar_anomalies: n}}}, {unplaced_outages}) on each event's start day."""
    out: dict[str, dict[str, dict]] = {}
    unplaced = 0

    def row(cc, day):
        return out.setdefault(cc, {}).setdefault(day, {"radar_outages": [], "radar_anomalies": 0})
    for a in outages or []:
        start = radar._t(a.get("startDate"))
        if start is None or not (first <= start.timestamp() < last):
            continue
        ccs = _radar_countries(a)
        if not ccs:
            unplaced += 1
            continue
        o = a.get("outage") or {}
        for cc in ccs:
            row(cc, _day(start.timestamp()))["radar_outages"].append(
                {"id": str(a.get("id")), "cause": o.get("outageCause") or None, "type": o.get("outageType") or None})
    for a in anomalies or []:
        if a.get("status") not in radar.VERIFIED or a.get("outageId"):
            continue
        start = radar._t(a.get("startDate"))
        if start is None or not (first <= start.timestamp() < last):
            continue
        loc = (a.get("asnDetails") or {}).get("location") or a.get("locationDetails") or {}
        code = loc.get("code")
        if not (isinstance(code, str) and len(code) == 2):
            continue
        row(code.upper(), _day(start.timestamp()))["radar_anomalies"] += 1
    return out, {"unplaced_outages": unplaced}


def _bgp_only(r: dict) -> bool:
    return bool(r.get("hours")) and set(r.get("hours_by_signal") or {}) == {"bgp"}


def standing_runs(days: dict[str, dict], dates: list[str], run_min: int = STANDING_DAYS,
                  min_hours: float = STANDING_HOURS) -> tuple[set[str], list[dict]]:
    """Dates covered by a BGP-only flag set `min_hours`+ a day for `run_min`+ days in a row, plus the partial BGP-only
    days at either end (a flag that never clears starts and ends part-way through a day); and the runs, each
    {first, last, days, hours}."""
    full = [_bgp_only(days.get(d) or {}) and (days[d].get("hours") or 0) >= min_hours for d in dates]
    out: set[str] = set()
    runs: list[dict] = []
    i = 0
    while i < len(dates):
        if not full[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(dates) and full[j + 1]:
            j += 1
        if j - i + 1 >= run_min:
            lo = i - 1 if i >= 1 and _bgp_only(days.get(dates[i - 1]) or {}) else i
            hi = j + 1 if j + 1 < len(dates) and _bgp_only(days.get(dates[j + 1]) or {}) else j
            run = dates[lo:hi + 1]
            out.update(run)
            runs.append({"first": run[0], "last": run[-1], "days": len(run),
                         "hours": round(sum(days[d].get("hours") or 0.0 for d in run), 1)})
        i = j + 1
    return out, runs


def _standing_part(r: dict) -> float:
    if "standing_hours" in r:  # a world row, summed over countries
        return r["standing_hours"]
    return (r.get("hours") or 0.0) if r.get("standing") else 0.0


def _sum_window(days: dict[str, dict], dates: list[str], read: dict) -> dict:
    """Totals over the given dates; a source not read gives null, never 0. Standing hours count in `hours` and again
    in `standing_hours`; `days_with_outage` counts only days with outage hours that are not standing."""
    rows = [days.get(d) or {} for d in dates]
    tot: dict = {}
    if read.get("ioda"):
        tot["episodes"] = sum(r.get("episodes") or 0 for r in rows)
        tot["hours"] = round(sum(r.get("hours") or 0.0 for r in rows), 1)
        tot["standing_hours"] = round(sum(_standing_part(r) for r in rows), 1)
        tot["days_with_outage"] = sum(1 for r in rows if (r.get("hours") or 0) > 0 and not r.get("standing"))
    else:
        tot.update(episodes=None, hours=None, standing_hours=None, days_with_outage=None)
    tot["radar_outages"] = sum(len(r.get("radar_outages") or []) for r in rows) if read.get("radar_outages") else None
    tot["radar_anomalies"] = sum(r.get("radar_anomalies") or 0 for r in rows) if read.get("radar_anomalies") else None
    if read.get("netblocks"):
        tot["netblocks_posts"] = sum(r.get("netblocks_posts") or 0 for r in rows)
        tot["netblocks_connectivity"] = sum(r.get("netblocks_connectivity") or 0 for r in rows)
        levels = [v for r in rows for v in r.get("netblocks_levels") or []]
        tot["netblocks_lowest_level_pct"] = min(levels) if levels else None
    else:
        tot.update(netblocks_posts=None, netblocks_connectivity=None, netblocks_lowest_level_pct=None)
    return tot


def build(ioda_events: list[dict] | None, radar_outages: list[dict] | None, radar_anomalies: list[dict] | None,
          now: datetime, problems: list[dict] | None = None, days: int = DAYS,
          netblocks_posts: list[dict] | None = None, satcom_daily: dict | None = None,
          ioda_carry: tuple[dict, dict] | None = None, gap_notes: dict | None = None) -> dict:
    """The trends document. Inputs that are None were not read: their fields are null throughout. `ioda_carry`
    (carried_ioda) stands in for ioda_events that were not read: the last run's IODA days, marked `ioda_carried`."""
    now = now.astimezone(timezone.utc)
    today = _midnight(now)
    first_dt = today - timedelta(days=days - 1)
    first, last = first_dt.timestamp(), now.timestamp()
    dates = [(first_dt + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
    ioda_carry = ioda_carry if ioda_events is None else None
    read = {"ioda": ioda_events is not None or ioda_carry is not None, "radar_outages": radar_outages is not None,
            "radar_anomalies": radar_anomalies is not None, "netblocks": netblocks_posts is not None,
            "satcom": satcom_daily is not None}
    by_cc: dict[str, dict[str, dict]] = {}
    bursts = ioda_bursts(ioda_events) if ioda_events is not None else {}
    for cc, ds in (ioda_daily(ioda_events, first, last, bursts) if ioda_events is not None else {}).items():
        for d, r in ds.items():
            by_cc.setdefault(cc, {}).setdefault(d, {}).update(r)
    if ioda_carry is not None:
        for cc, ds in ioda_carry[0].items():
            for d, r in ds.items():
                by_cc.setdefault(cc, {}).setdefault(d, {}).update(r)
    notes: dict = {"ioda_bursts_left_out": ioda_carry[1]["bursts_left_out"] if ioda_carry is not None else [
        {"start": datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "datasource": ds,
         "countries": n} for (t, ds), n in sorted(bursts.items()) if first <= t < last]}
    notes.update(ioda_carry[1].get("gap_notes") or {} if ioda_carry is not None else gap_notes or {})
    if radar_outages is not None or radar_anomalies is not None:
        rd, rnotes = radar_daily(radar_outages, radar_anomalies, first, last)
        notes.update(rnotes)
        for cc, ds in rd.items():
            for d, r in ds.items():
                by_cc.setdefault(cc, {}).setdefault(d, {}).update(r)
    usual: dict[str, float] = {}
    if netblocks_posts is not None:
        for cc, ds in netblocks.daily(netblocks_posts, dates[0], dates[-1]).items():
            for d, r in ds.items():
                by_cc.setdefault(cc, {}).setdefault(d, {}).update(r)
        usual = _netblocks_usual(netblocks_posts, dates[0])
        notes["netblocks_usual_from"] = min((p["posted_at"][:10] for p in netblocks_posts if p.get("posted_at")),
                                            default=None)
    through = (today - timedelta(days=1)).strftime("%Y-%m-%d")
    complete = dates[:-1]  # today is still open
    standing: dict[str, list[dict]] = {}
    if read["ioda"]:
        for cc, ds in by_cc.items():
            marked, runs = standing_runs(ds, dates)
            for d in marked:
                ds[d]["standing"] = True
            if runs:
                standing[cc] = runs
    notes["standing"] = {"rule": (f"IODA BGP-only flags set {STANDING_HOURS:g} h or more a day for {STANDING_DAYS} "
                                  "days or more in a row, and the partial BGP-only days at either end: a routing "
                                  "change that never clears, not a datable outage. Kept in the rows (standing: true) "
                                  "and in hours; standing_hours gives that part."),
                         "countries": sorted(standing)}
    countries = {}
    for cc in sorted(by_cc):
        name, lat, lon = ioda.resolve_country(cc)
        windows = {}
        for w in WINDOWS:
            if 2 * w > len(complete):
                continue
            windows[str(w)] = {"current": _sum_window(by_cc[cc], complete[-w:], read),
                               "previous": _sum_window(by_cc[cc], complete[-2 * w:-w], read)}
        countries[cc] = {"name": name, "lat": lat, "lon": lon,
                         "days": {d: by_cc[cc][d] for d in sorted(by_cc[cc])}, "windows": windows,
                         "standing": standing.get(cc, []),
                         "netblocks_usual_30d": (round(usual.get(cc, 0.0), 2) if netblocks_posts is not None
                                                 else None),
                         # Upper bound on exposure (ITU share x population), never users affected.
                         "exposure": _exposure(cc)}
    totals = {str(w): {"current": _world(by_cc, complete[-w:], read),
                       "previous": _world(by_cc, complete[-2 * w:-w], read)}
              for w in WINDOWS if 2 * w <= len(complete)}
    carried = ({"from_generated_at": ioda_carry[1]["generated_at"], "through_day": ioda_carry[1]["through_day"],
                "note": "IODA was not read this run; its days are the last good run's, and days after through_day "
                        "have no IODA rows."} if ioda_carry is not None else None)
    return {
        "format": FORMAT,
        "mode": "live",
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ioda_carried": carried,
        "first_day": dates[0], "through": through, "today": dates[-1],
        "windows": list(WINDOWS),
        "read": read,
        "problems": list(problems or []),
        "notes": notes,
        "method": ("Per country and UTC day: IODA episodes (BGP, active-probing or darknet events merged where they "
                   "overlap, on their start day; darknet events alone are not an episode), IODA outage hours (BGP or active probing), IODA's largest score "
                   "(a magnitude, not a percentage), Cloudflare Radar annotated outages with Cloudflare's stated "
                   "cause, and Radar verified traffic anomalies not covered by an annotation. IODA events of one "
                   f"datasource starting in the same half hour in {BURST_COUNTRIES} or more countries are IODA's own "
                   "collection, not the world's internet, and are left out (listed in notes). An event of "
                   "three days or more that starts as its signal returns from a data gap, with the latest day back at "
                   "the level before the gap, is left out too (listed in notes). An active-probing event of three days or "
                   f"more counts only through the last day its signal's median was {ioda.MIN_DROP_PCT:g}% or more "
                   "under its median of the 14 days before the event (listed in notes). Windows end on the "
                   "last complete UTC day and are set against the same number of days before. Counts of what the "
                   "sources report, not a judgment of cause; compare a country with itself. NetBlocks posts naming "
                   "the country (from its hashtags, or names when it uses none), those about connectivity, and the "
                   "levels NetBlocks states, on the UTC day posted; its usual is connectivity posts per 30 days from "
                   "its first post to the first day of the series. NetBlocks reports what it chooses to post: a day "
                   "with no post is not a day with no disruption. Null means the source was not read."),
        "exposure_basis": itu.EXPOSURE_BASIS,
        "exposure_source": f"{itu.SOURCE}; {itu.LICENCE}",
        "sources": ["Georgia Tech IODA (credited; IODA states no data licence)",
                    "Cloudflare Radar, CC BY-NC 4.0",
                    "NetBlocks, its public Bluesky posts (counts and levels only; copyright NetBlocks, credited)"],
        "totals": totals,
        "countries": countries,
        "satcom": _satcom(satcom_daily, complete),
    }


def _pct_windows(days: dict[str, float], complete: list[str]) -> dict:
    """{window: {current, previous}: {mean_pct, days}} over the days that have a value."""
    def one(dates):
        vals = [days[d] for d in dates if d in days]
        return {"mean_pct": round(sum(vals) / len(vals), 1) if vals else None, "days": len(vals)}
    return {str(w): {"current": one(complete[-w:]), "previous": one(complete[-2 * w:-w])}
            for w in WINDOWS if 2 * w <= len(complete)}


def _satcom(daily: dict | None, complete: list[str]) -> dict | None:
    """The satellite networks' daily percent of normal, apart from the country counts. None when not read."""
    if daily is None:
        return None
    nets = {}
    for asn, d in sorted(daily.items(), key=lambda kv: int(kv[0])):
        world = d.get("world")
        nets[asn] = {"operator": d.get("operator"), "class": d.get("class"),
                     "world": None if world is None else {"days": world, "windows": _pct_windows(world, complete)},
                     "countries": {cc: {"days": ds, "windows": _pct_windows(ds, complete)}
                                   for cc, ds in sorted((d.get("countries") or {}).items())}}
    return {"source": "Cloudflare Radar http/timeseries by network (ASN), CC BY-NC 4.0",
            "basis": ("each UTC day's requests from the network as a percent of the median of the 28 days before; "
                      "worldwide, and by country for Starlink's top countries; a measure of the network's own traffic, "
                      "never of users"),
            "networks": nets}


def _exposure(cc: str) -> dict | None:
    e = itu.exposure(cc)
    return {k: e[k] for k in ("internet_users_upper", "share_pct", "population", "year")} if e else None


def _world(by_cc: dict[str, dict[str, dict]], dates: list[str], read: dict) -> dict:
    """World totals over the dates: the summed counts, and how many countries had any outage hour."""
    tot = _sum_window(_flat(by_cc), dates, read)
    tot.pop("days_with_outage", None)
    def hit(ds, standing):
        return any((ds.get(d) or {}).get("hours") and bool((ds.get(d) or {}).get("standing")) == standing for d in dates)
    tot["countries_with_outage"] = sum(1 for ds in by_cc.values() if hit(ds, False)) if read.get("ioda") else None
    tot["countries_standing"] = sum(1 for ds in by_cc.values() if hit(ds, True)) if read.get("ioda") else None
    return tot


def _flat(by_cc: dict[str, dict[str, dict]]) -> dict[str, dict]:
    """All countries summed into one {day: row}, for the world totals."""
    out: dict[str, dict] = {}
    for ds in by_cc.values():
        for d, r in ds.items():
            t = out.setdefault(d, {"episodes": 0, "hours": 0.0, "standing_hours": 0.0, "radar_outages": [],
                                   "radar_anomalies": 0, "nb_ids": set(), "nb_conn": set(), "netblocks_levels": []})
            t["episodes"] += r.get("episodes") or 0
            t["hours"] += r.get("hours") or 0.0
            t["standing_hours"] += _standing_part(r)
            t["radar_outages"] += r.get("radar_outages") or []
            t["radar_anomalies"] += r.get("radar_anomalies") or 0
            t["nb_ids"] |= set(r.get("netblocks_ids") or [])
            t["nb_conn"] |= set(r.get("netblocks_conn_ids") or [])
            t["netblocks_levels"] += r.get("netblocks_levels") or []
    for t in out.values():  # one annotation (or post) naming two countries is one in the world total
        t["radar_outages"] = list({o["id"]: o for o in t["radar_outages"]}.values())
        t["netblocks_posts"] = len(t.pop("nb_ids"))
        t["netblocks_connectivity"] = len(t.pop("nb_conn"))
    return out


def _netblocks_usual(posts: list[dict], before: str) -> dict[str, float]:
    """{cc: connectivity posts per 30 days} from NetBlocks' first post to the day `before` (not included)."""
    days = [p["posted_at"][:10] for p in posts if p.get("posted_at")]
    if not days or min(days) >= before:
        return {}
    span = (datetime.strptime(before, "%Y-%m-%d") - datetime.strptime(min(days), "%Y-%m-%d")).days
    counts: dict[str, int] = {}
    for p in posts:
        if p.get("scope") == "connectivity" and (p.get("posted_at") or "")[:10] < before:
            for cc in p.get("countries") or []:
                counts[cc] = counts.get(cc, 0) + 1
    return {cc: n * 30.0 / span for cc, n in counts.items()} if span > 0 else {}


def fetch(now: datetime | None = None, days: int = DAYS, ioda_fetch=ioda._slow_get, radar_fetch=radar._get,
          netblocks_posts: list[dict] | None = None, satcom_daily: dict | None = None,
          previous=None, ioda_pause=IODA_PAUSE_S) -> tuple[dict, list[dict]]:
    """(trends document, problems), reading IODA and Radar for the last `days` UTC days. A source that fails is
    not read (null fields) and is listed. The IODA read waits up to ioda.TIMEOUT_S (its 30 s read timed out in the
    16 Dec 2026 16:37Z run, while IODA took 28-67 s to answer uncached queries). A timed-out or dropped read is tried
    again (ioda_retrying). If IODA is still not read, `previous()` (the last published trends document) supplies its
    IODA days, marked ioda_carried, so one slow answer does not empty the series."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    first_dt = _midnight(now) - timedelta(days=days - 1)
    problems: list[dict] = []
    started = time.monotonic()
    ioda_events = radar_out = radar_anom = ioda_carry = None
    ioda_fetch = ioda_retrying(ioda_fetch, pause=ioda_pause)
    try:
        merged: dict[tuple, dict] = {}
        lo, until = int(first_dt.timestamp()), int(now.timestamp())
        while lo < until:
            hi = min(lo + IODA_CHUNK_DAYS * 86400, until)
            # Every window reaches back to the same moment, so an event is in all of them or in none.
            back = lo - int(first_dt.timestamp()) + LOOKBACK_DAYS * 86400
            q = urllib.parse.urlencode({"from": lo, "until": hi, "entityType": "country", "limit": IODA_LIMIT,
                                        "extendWindow": back})
            payload = ioda_fetch(f"{ioda.API}/outages/events?{q}")
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, list):
                raise ValueError("IODA outages/events: no data list in the response")
            if len(data) >= IODA_LIMIT:
                raise ValueError(f"IODA returned a full page ({IODA_LIMIT} events): the series may be cut short")
            for ev in data:  # an event that spans two windows comes back in both, cut at each end: keep the longest
                if not isinstance(ev, dict):
                    continue
                key = (ev.get("location"), ev.get("datasource"), ev.get("start"))
                if key not in merged or (ev.get("duration") or 0) > (merged[key].get("duration") or 0):
                    merged[key] = ev
            lo = hi
        ioda_events = list(merged.values())
    except Exception as exc:  # noqa: BLE001 - listed, and the series says IODA was not read
        problems.append({"source": "trends:ioda", "error": f"{type(exc).__name__}: {exc}"[:200]})
        if previous is not None:
            try:
                ioda_carry = carried_ioda(previous(), first_dt.strftime("%Y-%m-%d"))
            except Exception as exc2:  # noqa: BLE001
                ioda_carry = None
                problems.append({"source": "trends:ioda-carry", "error": f"{type(exc2).__name__}: {exc2}"[:200]})
    rng = urllib.parse.urlencode({"dateStart": first_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                  "dateEnd": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "format": "json",
                                  "limit": RADAR_LIMIT})
    for key, path, field in (("radar_outages", "annotations/outages", "annotations"),
                             ("radar_anomalies", "traffic_anomalies", "trafficAnomalies")):
        try:
            extra = "&status=VERIFIED" if field == "trafficAnomalies" else ""
            rows = radar._result(radar_fetch(f"{radar.API}/{path}?{rng}{extra}"), field)
            if len(rows) >= RADAR_LIMIT:
                raise ValueError(f"Radar returned a full page ({RADAR_LIMIT}): the series may be cut short")
            if key == "radar_outages":
                radar_out = rows
            else:
                radar_anom = rows
        except Exception as exc:  # noqa: BLE001
            problems.append({"source": f"trends:{key.replace('_', '-')}",
                             "error": f"{type(exc).__name__}: {exc}"[:200]})
    gap_notes = None
    if ioda_events is not None:
        last_doc = None
        if previous is not None:
            try:
                last_doc = previous()
            except Exception:  # noqa: BLE001 - every long event is then read again
                pass
        ioda_events, start_notes = drop_old_burst_events(ioda_events, ioda_fetch.once, int(first_dt.timestamp()),
                                                         last_doc, started=started)
        ioda_events, gap_notes = drop_gap_events(ioda_events, ioda_fetch.once, int(now.timestamp()), last_doc,
                                                 started=started)
        ioda_events, long_notes = cut_long_probing(ioda_events, ioda_fetch.once, int(now.timestamp()), last_doc,
                                                   started=started)
        gap_notes.update({**start_notes, **long_notes})
    return (build(ioda_events, radar_out, radar_anom, now, problems, days, netblocks_posts, satcom_daily, ioda_carry,
                  gap_notes), problems)


def settled_rows(doc: dict, now: datetime | None = None) -> list[dict]:
    """One archive row per country and settled day (older than SETTLE_DAYS), for history/trends-days.jsonl. Only
    days whose sources were all read are archived, so a failed read never writes a false zero, and none while an event
    that began before the series is still unchecked, so no day is saved without its hours, or while a long
    active-probing event is unread, so none is saved with hours that do not count."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or doc.get("mode") != "live":
        return []
    read = doc.get("read") or {}
    if not all(read.get(k) for k in ("ioda", "radar_outages", "radar_anomalies", "netblocks")) or doc.get("ioda_carried"):
        return []
    if (doc.get("notes") or {}).get("ioda_starts_unread") or (doc.get("notes") or {}).get("ioda_long_unread"):
        return []
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = (_midnight(now) - timedelta(days=SETTLE_DAYS)).strftime("%Y-%m-%d")
    first = doc.get("first_day") or cutoff
    d0 = datetime.strptime(first, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    by_day: dict[str, list[dict]] = {}
    for cc, c in (doc.get("countries") or {}).items():
        for day, r in (c.get("days") or {}).items():
            exp = c.get("exposure") or {}
            by_day.setdefault(day, []).append({"kind": "country", "day": day, "country": cc, **r,
                                               "internet_users_upper": exp.get("internet_users_upper"),
                                               "itu_year": exp.get("year")})
    # Satellite networks' days, only when the run read them (a day archived without them is not filled in later).
    sat_by_day: dict[str, list[dict]] = {}
    if read.get("satcom"):
        for asn, n in ((doc.get("satcom") or {}).get("networks") or {}).items():
            series = [(None, n.get("world"))] + list((n.get("countries") or {}).items())
            for cc, s in series:
                for day, pct in ((s or {}).get("days") or {}).items():
                    sat_by_day.setdefault(day, []).append({"kind": "satcom", "day": day, "asn": int(asn),
                                                           "country": cc, "pct_of_normal": pct})
    for v in sat_by_day.values():
        v.sort(key=lambda r: (r["asn"], r["country"] or ""))
    rows = []
    d = d0
    while d.strftime("%Y-%m-%d") < cutoff:
        day = d.strftime("%Y-%m-%d")
        found = sorted(by_day.get(day, []), key=lambda r: r["country"])
        # The day row says the day was read, so a country with no row that day had nothing reported, not unknown.
        rows.append({"kind": "day", "day": day, "countries": len(found), "read_at": doc.get("generated_at")})
        rows += found
        rows += sat_by_day.get(day, [])
        d += timedelta(days=1)
    return rows


def dumps(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n"
