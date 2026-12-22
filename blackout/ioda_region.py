"""IODA region outages (BO-IND-23): outages inside one region of a country, which move the country's own series too
little to reach BO-IND-1.

Live collection (checked against the real API, 17 Dec 2026):
  1. One /v2/outages/events?entityType=region read for the last `hours`. Each event has `location` ("region/2004"),
     `location_name` ("Portland"), `start`, `duration`, `datasource` and `score` (a magnitude, as for countries). Only
     BGP and active-probing events are kept: the darknet series is too thin at region level to measure a drop on.
  2. Events that started more than MAX_AGE_S ago are left out: 60-75 regions a day carry an event open for weeks
     (Donetsk's BGP event had run 14 days on 17 Dec), and those are standing conditions, not new outages.
  3. A region's events group into incidents with `ioda.incidents`; the region's highest-scoring incident of
     MIN_MINUTES or more is the one measured. Regions are taken by IODA score, highest first.
  4. A region's country never changes, so it is read from blackout/ioda_region_countries.json (every region IODA lists,
     4,884 on 22 Dec 2026, from `python tools/ioda_region_refresh.py`). Only a code missing from that file is looked up
     live: /v2/entities/query?entityType=region&entityCode=<n> gives `attrs.country_code`; one dropped connection is
     retried once. It gives no coordinates, so items name the region and its country and carry no map point.
     Regions of a country that already has a BO-IND-1 outage in this run are left out: the country item covers them.
  5. For each of the MAX_REGIONS regions kept, one /v2/signals/raw/region/<n> read, measured like a country's
     (`ioda.signal_drop`, the same hours of the 7 days before, `ioda.MIN_BASELINE` per signal).

The line is BO-IND-1's: BGP or active probing down 25% or more for 30 minutes or more. A fall in active probing alone
while BGP holds (under 5%) is left out and counted, as the country lane calls it a single-signal dip (BO-IND-4).

Volume (measured 11-14 Dec 2026, 24 h windows): 326-467 region events a day in 174-244 regions; on 17 Dec 112 BGP or
probing events in 85 regions had started within 3 days. At most MAX_LOOKUPS entity reads and MAX_REGIONS signals
reads run, WORKERS at a time, under DEADLINE_S.
"""
from __future__ import annotations

import json
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from tic_doctrine import geo

from . import ioda

SIGNALS = {"bgp": "bgp_drop_pct", "ping-slash24": "probing_drop_pct"}
MAX_AGE_S = 3 * 86400     # an event that started earlier is standing, not new
MIN_MINUTES = ioda.IND1_MIN_MINUTES
MAX_REGIONS = 25          # measured per run, highest IODA score first
MAX_LOOKUPS = 40          # entity reads; regions of countries already listed use some of them
WORKERS = 8
COUNTRIES_FILE = Path(__file__).with_name("ioda_region_countries.json")
DEADLINE_S = 90           # the lane's own deadline; the collector's budget for it is a backstop over this


def load_countries(path: Path = COUNTRIES_FILE) -> dict[str, str]:
    """Region code -> ISO country code from the committed table; empty when the file is missing or unreadable, so
    every lookup then goes live as before."""
    try:
        regions = json.loads(Path(path).read_text(encoding="utf-8")).get("regions")
    except (OSError, ValueError):
        return {}
    return {str(k): str(v).upper() for k, v in regions.items() if len(str(v)) == 2} if isinstance(regions, dict) else {}


def _code(loc: str) -> str | None:
    loc = str(loc or "")
    return loc.split("/", 1)[1] if loc.startswith("region/") and loc.split("/", 1)[1] else None


def candidates(events: list[dict], now: int) -> list[dict]:
    """Regions worth a read, highest IODA score first: [{code, name, start, end, score, datasources}], one incident
    a region (its highest-scoring one of MIN_MINUTES or more that started within MAX_AGE_S)."""
    by_code: dict[str, dict] = {}
    for ev in events:
        if not isinstance(ev, dict) or ev.get("datasource") not in SIGNALS:
            continue
        code = _code(ev.get("location"))
        try:
            start = int(ev["start"])
            end = start + int(ev.get("duration") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if code is None or start < now - MAX_AGE_S:
            continue
        g = by_code.setdefault(code, {"name": ev.get("location_name") or code, "events": []})
        g["events"].append({"start": start, "end": end, "datasource": ev["datasource"],
                            "score": float(ev.get("score") or 0.0)})
    out = []
    for code, g in by_code.items():
        found = [i for i in ioda.incidents(g["events"]) if min(i["end"], now) - i["start"] >= MIN_MINUTES * 60]
        if found:
            best = max(found, key=lambda i: (i["score"], i["start"]))
            out.append({"code": code, "name": g["name"], **best, "end": min(best["end"], now)})
    out.sort(key=lambda c: (-c["score"], c["code"]))
    return out


def _country(payload: dict) -> tuple[str | None, str | None]:
    data = payload.get("data") if isinstance(payload, dict) else None
    row = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    attrs = row.get("attrs") if isinstance(row.get("attrs"), dict) else {}
    cc = str(attrs.get("country_code") or "").upper()
    return (cc if len(cc) == 2 else None), attrs.get("country_name")


def _measure(c: dict, fetch) -> tuple[dict | None, str | None]:
    """(record or None, why not kept) for one region; raises when the signals read fails."""
    sq = urllib.parse.urlencode({"from": c["start"] - ioda.BASELINE_DAYS * 86400, "until": c["end"], "maxPoints": 600})
    series = ioda._series(fetch(f"{ioda.API}/signals/raw/region/{c['code']}?{sq}"))
    drops, low, best = {}, {}, None
    for ds, field in SIGNALS.items():
        s = next((x for x in series if x.get("datasource") == ds), None)
        m = ioda.signal_drop(s, c["start"], c["end"]) if s else None
        if m is None:
            drops[field] = None
            continue
        if m["baseline"] < ioda.MIN_BASELINE[ds]:
            low[ds], drops[field] = m["baseline"], None
            continue
        drops[field] = m["drop_pct"]
        if best is None or m["drop_pct"] > best[1]["drop_pct"]:
            best = (ds, m)
    if best is None:
        return None, "not measured"
    bgp, probing = drops["bgp_drop_pct"], drops["probing_drop_pct"]
    minutes = (c["end"] - c["start"]) // 60
    if best[1]["drop_pct"] < ioda.IND1_DROP_PCT or minutes < MIN_MINUTES:
        return None, "under the line"
    if bgp is not None and bgp < ioda.IND4_BGP_MAX and (probing or 0.0) >= ioda.IND1_DROP_PCT:
        return None, "probing alone"
    cc, name, cname = c["country"], c["name"], c["country_name"]
    parts = [f"{ioda.LABELS[ds]} -{drops[f]}%" if drops[f] > 0 else f"{ioda.LABELS[ds]} no drop"
             for ds, f in SIGNALS.items() if drops[f] is not None]
    moved = [ds for ds, f in SIGNALS.items() if (drops[f] or 0) >= 15.0]
    what = (f"{ioda.SIGNAL_WORDS[moved[0]]} down {best[1]['drop_pct']}%" if len(moved) == 1
            else f"{best[1]['drop_pct']}% connectivity drop")
    low_note = "".join(f" {ioda.LABELS[ds]} left out: its baseline median, {b}, is under the floor of "
                       f"{ioda.MIN_BASELINE[ds]:g}." for ds, b in sorted(low.items()))
    start_iso = ioda._iso(c["start"])
    return {
        "id": f"ioda-region-{c['code']}-{start_iso[:13]}",
        "region_code": c["code"],
        "region_name": name,
        "country": cc,
        "country_name": cname,
        "bgp_drop_pct": bgp,
        "probing_drop_pct": probing,
        "drop_pct": best[1]["drop_pct"],
        "single_signal": moved[0] if len(moved) == 1 else None,
        "corroborated": bgp is not None and probing is not None and bgp >= 20.0 and probing >= 20.0,
        "baseline_zscore": best[1]["zscore"],
        "low_count": low,
        "coverage": ioda._coverage({"signal": best[0], "points": best[1]["points"], "expected": best[1]["expected"]}),
        "ioda_score": round(c["score"], 1),
        "ioda_datasources": sorted(c["datasources"]),
        "duration_minutes": int(minutes),
        "start_time": start_iso,
        "indicator_id": "BO-IND-23",
        "summary": (f"{name}, {cname} ({cc}): {what} ({', '.join(parts)}) over {ioda.duration_text(minutes)}, "
                    f"against the same hours of the 7 days before, in IODA's series for this region.{low_note}"),
    }, None


def fetch_region_live(skip_countries=(), hours: int = 24, fetch=None, now: int | None = None,
                      countries: dict[str, str] | None = None) -> tuple[list[dict], dict]:
    """Live IODA region outages for the last `hours`: (records, run stats). `skip_countries` are the countries that
    already have a BO-IND-1 outage this run. A region whose country or signals cannot be read is listed in
    stats["problems"] and left out; nothing is estimated in its place."""
    if fetch is None:
        fetch, _ = ioda.lane_fetch(DEADLINE_S)
    now = int(now if now is not None else datetime.now(timezone.utc).timestamp())
    q = urllib.parse.urlencode({"from": now - hours * 3600, "until": now, "entityType": "region", "limit": 2000})
    payload = fetch(f"{ioda.API}/outages/events?{q}")
    events = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        raise ValueError("IODA outages/events (region): no data list in the response")
    cands = candidates(events, now)
    table = load_countries() if countries is None else countries
    skip = {str(c).upper() for c in skip_countries}
    stats = {"events": len(events), "regions_recent": len(cands), "looked_up": 0, "from_table": 0, "left_out_country": 0,
             "measured": 0, "under_line": 0, "probing_alone": 0, "problems": []}

    def look(c):
        if c["code"] in table:
            return (table[c["code"]], None), None
        url = f"{ioda.API}/entities/query?" + urllib.parse.urlencode({"entityType": "region", "entityCode": c["code"]})
        err = None
        for _ in range(2):  # one retry: a dropped connection should not mark the lane failing
            try:
                return _country(fetch(url)), None
            except Exception as exc:  # network, HTTP or JSON
                err = f"{type(exc).__name__}: {exc}"[:200]
        return (None, None), err

    looked = cands[:MAX_LOOKUPS]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        places = list(pool.map(look, looked))
    stats["looked_up"] = sum(c["code"] not in table for c in looked)
    stats["from_table"] = len(looked) - stats["looked_up"]
    work = []
    for c, ((cc, cname), err) in zip(looked, places):
        if err:
            stats["problems"].append({"region": c["code"], "error": f"region lookup: {err}"})
            continue
        if cc is None:
            stats["problems"].append({"region": c["code"], "error": "region lookup: IODA gave no country"})
            continue
        if cc in skip:
            stats["left_out_country"] += 1
            continue
        if len(work) < MAX_REGIONS:
            work.append({**c, "country": cc, "country_name": geo.name(cc) or cname or cc})

    def measure(c):
        try:
            return _measure(c, fetch), None
        except Exception as exc:
            return (None, None), f"{type(exc).__name__}: {exc}"[:200]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        measured = list(pool.map(measure, work))
    out = []
    for c, ((rec, why), err) in zip(work, measured):
        if err:
            stats["problems"].append({"region": c["code"], "error": err})
            continue
        stats["measured"] += 1
        if rec:
            out.append(rec)
        elif why == "under the line":
            stats["under_line"] += 1
        elif why == "probing alone":
            stats["probing_alone"] += 1
    out.sort(key=lambda r: (-r["drop_pct"], r["country"], r["region_code"]))
    return out, stats
