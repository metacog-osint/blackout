"""IODA watch on a fixed list of provider networks (ASNs), for provider-level outages (BO-WP-3, BO-IND-6).

Same method as the country signals in ioda.py, checked against the real API on 12 Nov 2026:
  1. /v2/outages/events?entityType=asn&entityCode=<asn> for the last 24 h. IODA's BGP and active-probing events on
     the network set the window to measure.
  2. /v2/signals/raw/asn/<asn>, one read with no datasource named (it carries bgp and ping-slash24), from 7 days before the 24-hour lookback to now (IODA returns
     30-minute points at maxPoints 600). With no IODA event, the window is the longest run of points in the lookback
     sitting >= 5% under the median of the 7 days before it; with neither, it is the last 3 hours.
  3. The drop is the median during the window against the median of the 7 days before the window, per signal
     (ioda.signal_drop). A signal that can't be read stays None and its failure goes into the problems list.

Week of 5-12 Nov 2026: the largest 3-hour dip on any of the five networks was 1.6% (Starlink active probing), so the
5% threshold sits about three times above that week's noise.

Slow answers (16 Dec 2026): IODA took about 43 s to answer an ASN signals read it had not cached, so ten reads one
after another at 30 s each never finished inside the lane's budget. Each network is now one events read and one
signals read of up to ioda.TIMEOUT_S each, the five networks are read at once, and no read starts or waits past
DEADLINE_S (the collector's budget for the lane is 180 s).

National access networks (BO-IND-24, 25 Dec 2026). ACCESS_WATCHLIST adds the main consumer networks of the countries
Watchfloor follows, so an outage at one national ISP is seen when the country's whole series moves too little for
BO-IND-1. They are chosen from APNIC Labs' per-network user estimates (stats.labs.apnic.net/cgi-bin/aspop, 60-day
window to 23 Dec 2026; "Re-use with attribution permitted"): 44 networks in 23 countries, mostly the two largest in
each, three in Ukraine and Iran. Left out: Starlink and Cloudflare (already watched, or a VPN service, not a national ISP); countries
with a single national network (North Korea AS131279, Eritrea AS30987, Cuba AS27725), whose network is the country
series BO-IND-1 already reads; and networks whose BGP and probing baselines are both under ioda.MIN_BASELINE (Touch
AS38999 in Lebanon, Adennet AS204317 in Yemen, Safaricom Ethiopia AS328988). Russia has one entry: APNIC's next
networks for RU are in occupied Ukraine or unidentified.
  Back-test, 18-25 Dec 2026 (each of 7 days against the 7 days before it, 30-minute points): BO-IND-6's own line,
5% for 30 minutes, fired on 145 of 350 network-days across 32 of 50 candidate networks, nearly all of them one
30-minute dip in a probing series of a few dozen /24s. With signals under ioda.MIN_BASELINE (20) left out, 44
networks: 5%/30 min fired on 49 network-days (15 networks), 10%/60 min on 12 (6), 15%/60 min on 7 (3: Airtel Niger
AS37531 and Airtel Rwanda AS327708 BGP falls of 15-30% lasting hours, and MTN Rwanda AS36890 probing 20% low for an
hour), 25%/60 min on 3 (2). BO-IND-24 is 15% for 60 minutes, on a signal whose 7-day median is at least 20.
  Read time, 17:30Z 25 Dec 2026: the 50 candidates, 8 at a time, took 12.4 s (1.2-3.6 s a network). The access
networks are read ACCESS_WORKERS at a time after the five provider networks start, inside the same DEADLINE_S.
"""
from __future__ import annotations

import statistics
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import ioda

# Fixed watch list (12 Nov 2026). Add networks here; provider is the key used for concurrency (BO-IND-8).
WATCHLIST = [
    {"asn": 14593, "provider": "starlink", "label": "Starlink (SpaceX)"},
    {"asn": 16509, "provider": "amazon", "label": "Amazon (AWS)"},
    {"asn": 8075, "provider": "microsoft", "label": "Microsoft"},
    {"asn": 15169, "provider": "google", "label": "Google"},
    {"asn": 396982, "provider": "google", "label": "Google Cloud"},
]
# National access networks (BO-IND-24), by country; share = APNIC Labs' estimate of the country's users on the network,
# 60 days to 23 Dec 2026 (APNIC's shares can add to more than 100%: they are estimates from ad samples). The shares
# record why a network was chosen; they are not published (the page and method name APNIC as the basis of the list).
APNIC_SOURCE = "APNIC Labs, estimated users per network (stats.labs.apnic.net/cgi-bin/aspop), 60 days to 23 Dec 2026"
_ACCESS = [
    ("UA", 15895, "Kyivstar", 20.6), ("UA", 21497, "Vodafone Ukraine", 10.2), ("UA", 6849, "Ukrtelecom", 2.6),
    ("RU", 12389, "Rostelecom", 5.5),
    ("TW", 3462, "Chunghwa Telecom HiNet", 32.0), ("TW", 24158, "Taiwan Mobile", 18.0),
    ("PH", 9299, "PLDT", 38.1), ("PH", 4775, "Globe Telecom", 22.0),
    ("VN", 7552, "Viettel", 42.7), ("VN", 45899, "VNPT", 33.1),
    ("KR", 4766, "KT", 46.8), ("KR", 17858, "LG Uplus (Powercomm)", 19.9),
    ("IL", 12400, "Partner Communications", 26.0), ("IL", 6810, "Bezeq", 25.7),
    ("PS", 12975, "Paltel", 80.1), ("PS", 51407, "Mada", 19.7),
    ("LB", 42003, "Ogero", 10.5),
    ("IR", 197207, "MCI (Hamrah-e Aval)", 50.3), ("IR", 58224, "TCI", 10.0), ("IR", 44244, "Irancell", 8.2),
    ("YE", 30873, "YemenNet", 72.2),
    ("IN", 55836, "Reliance Jio", 50.5), ("IN", 45609, "Bharti Airtel (mobile)", 29.8),
    ("PK", 9541, "Cybernet", 18.0), ("PK", 17557, "PTCL", 15.9),
    ("SD", 15706, "Sudatel", 46.5), ("SD", 36998, "Zain Sudan", 38.3),
    ("ET", 24757, "Ethio Telecom", 65.6),
    ("SO", 37371, "Hormuud", 60.2), ("SO", 37473, "Telesom", 21.7),
    ("ML", 30985, "Orange Mali", 80.3), ("ML", 21271, "Sotelma (Moov Africa Malitel)", 36.8),
    ("BF", 37577, "Orange Burkina Faso", 60.7), ("BF", 25543, "Onatel", 27.1),
    ("NE", 37531, "Airtel Niger", 45.5), ("NE", 37233, "Zamani Telecom", 13.1),
    ("CD", 37447, "Orange RDC", 47.0), ("CD", 37020, "Airtel DRC (Celtel)", 44.5),
    ("RW", 36890, "MTN Rwanda", 50.0), ("RW", 327708, "Airtel Rwanda", 31.0),
    ("MM", 134840, "Myanmar Country Co. (MCCL)", 20.6), ("MM", 9988, "MPT", 5.3),
    ("VE", 21826, "Telemic (Inter)", 14.3), ("VE", 264628, "Fibex Telecom", 10.0),
]
ACCESS_WATCHLIST = [{"asn": asn, "provider": f"access-{cc.lower()}", "label": label, "tier": "access",
                     "country": cc, "users_share_pct": share, "source": APNIC_SOURCE}
                    for cc, asn, label, share in _ACCESS]
SIGNALS = {"bgp": "bgp_drop_pct", "ping-slash24": "probing_drop_pct"}
LABELS = {"bgp": "BGP", "ping-slash24": "active probing"}

LOOKBACK_HOURS = 24
CURRENT_HOURS = 3
IND6_DROP_PCT = 5.0      # BO-IND-6: BGP or active probing >= 5% under the 7-day median
IND6_MIN_MINUTES = 30    # ... over a window of at least 30 minutes
DEADLINE_S = 170         # no read starts or waits past this (collector budget 180 s)
ACCESS_DROP_PCT = 15.0   # BO-IND-24: BGP or active probing >= 15% under the 7-day median
ACCESS_MIN_MINUTES = 60  # ... over a window of at least 60 minutes, on a signal with a 7-day median >= MIN_BASELINE
ACCESS_WORKERS = 12      # access networks read at once (the five provider networks have their own threads)


def rule(w: dict) -> tuple[str, float, int, bool]:
    """(indicator id, drop %, minutes, whether thin signals are left out) for one watched network's tier."""
    if w.get("tier") == "access":
        return "BO-IND-24", ACCESS_DROP_PCT, ACCESS_MIN_MINUTES, True
    return "BO-IND-6", IND6_DROP_PCT, IND6_MIN_MINUTES, False


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _baseline(series: dict, lookback_start: int) -> float | None:
    """Median of the series over the 7 days before lookback_start, or None with fewer than 3 points."""
    t0, step = int(series.get("from", 0)), int(series.get("step") or 0)
    base = [float(v) for i, v in enumerate(series.get("values") or []) if isinstance(v, (int, float))
            and not isinstance(v, bool) and lookback_start - ioda.BASELINE_DAYS * 86400 <= t0 + i * step < lookback_start]
    return statistics.median(base) if step and len(base) >= 3 else None


def _low_run(series: dict, lookback_start: int, now: int, pct: float = IND6_DROP_PCT) -> tuple[int, int] | None:
    """(start, end) of the longest run of points in [lookback_start, now) sitting >= pct under the median of
    the 7 days before lookback_start; the latest run wins a tie. None if no point is that low."""
    t0, step = int(series.get("from", 0)), int(series.get("step") or 0)
    vals = series.get("values") or []
    med = _baseline(series, lookback_start)
    if not step or not vals or med is None:
        return None
    floor = med * (1 - pct / 100.0)
    best, run = None, None
    for i, v in enumerate(vals):
        t = t0 + i * step
        if t < lookback_start or t >= now:
            continue
        low = isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) <= floor
        if low:
            run = (run[0], t + step) if run else (t, t + step)
            if best is None or run[1] - run[0] >= best[1] - best[0]:
                best = run
        else:
            run = None
    return best


def fetch_asn_watch(watchlist: list[dict] | None = None, fetch=None, now: int | None = None
                    ) -> tuple[list[dict], list[dict]]:
    """One record per watched network that could be read: (records, problems), in watch-list order. Nothing is
    estimated for a signal or a network that couldn't be read; its failure is listed in problems instead. The default
    list is the provider networks and then the national access networks. Provider networks are read at once, each by
    `_watch`; access networks ACCESS_WORKERS at a time beside them."""
    if fetch is None:
        fetch, _ = ioda.lane_fetch(DEADLINE_S)
    now = int(now if now is not None else datetime.now(timezone.utc).timestamp())
    networks = watchlist or (WATCHLIST + ACCESS_WATCHLIST)
    workers = sum(1 for w in networks if w.get("tier") != "access") + min(
        ACCESS_WORKERS, sum(1 for w in networks if w.get("tier") == "access"))
    with ThreadPoolExecutor(max_workers=max(workers, 1)) as pool:  # map submits in list order: providers start first
        done = list(pool.map(lambda w: _watch(w, fetch, now), networks))
    records = [rec for rec, _ in done if rec is not None]
    problems = [p for _, own in done for p in own]
    return records, problems


def _watch(w: dict, fetch, now: int) -> tuple[dict | None, list[dict]]:
    """One watched network: (its record, or None when no signal could be read; its problems)."""
    lookback = now - LOOKBACK_HOURS * 3600
    problems: list[dict] = []
    asn = int(w["asn"])
    rec = {"asn": f"AS{asn}", "provider": w["provider"], "label": w["label"], "asn_name": None,
           "ioda_events": 0, "ioda_score": None, "ioda_datasources": [],
           "bgp_drop_pct": None, "probing_drop_pct": None, "bgp_zscore": None, "probing_zscore": None,
           "indicator_id": None,
           "baseline_ref": f"median of the {ioda.BASELINE_DAYS} days before the window, per IODA datasource"}
    ind, pct, minutes, thin_out = rule(w)
    if w.get("tier") == "access":
        rec.update({"tier": "access", "country": w["country"], "low_count": [], "no_series": []})
    span = None
    q = urllib.parse.urlencode({"from": lookback, "until": now, "entityType": "asn", "entityCode": asn,
                                "limit": 500})
    try:
        payload = fetch(f"{ioda.API}/outages/events?{q}")
        events = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(events, list):
            raise ValueError("no data list in the response")
        for ev in events:
            if not isinstance(ev, dict) or ev.get("datasource") not in SIGNALS:
                continue
            try:
                s = int(ev["start"])
                e = s + int(ev.get("duration") or 0)
            except (KeyError, TypeError, ValueError):
                continue
            span = (min(span[0], s), max(span[1], e)) if span else (s, e)
            rec["ioda_events"] += 1
            rec["ioda_score"] = max(rec["ioda_score"] or 0.0, round(float(ev.get("score") or 0.0), 1))
            rec["ioda_datasources"] = sorted(set(rec["ioda_datasources"]) | {ev["datasource"]})
    except Exception as exc:  # events missing: measure the signals anyway, and say so
        problems.append({"asn": rec["asn"], "datasource": "events", "error": f"{type(exc).__name__}: {exc}"[:200]})

    series = {}
    first = min(span[0], lookback) if span else lookback  # an event that began earlier needs its own 7 days
    sq = urllib.parse.urlencode({"from": first - ioda.BASELINE_DAYS * 86400, "until": now, "maxPoints": 600})
    try:
        got = ioda._series(fetch(f"{ioda.API}/signals/raw/asn/{asn}?{sq}"))
    except Exception as exc:  # the read failed: each signal is named
        err = f"{type(exc).__name__}: {exc}"[:200]
        return None, problems + [{"asn": rec["asn"], "datasource": ds, "error": err} for ds in SIGNALS]
    for ds in SIGNALS:
        found = [x for x in got if x.get("datasource") == ds]
        if not found and thin_out:  # an access network IODA has no series for (no responsive /24s): named, not a fault
            rec["no_series"].append(ds)
            continue
        if not found:
            problems.append({"asn": rec["asn"], "datasource": ds, "error": f"ValueError: no {ds} series in the response"})
            continue
        series[ds] = found[0]
        rec["asn_name"] = rec["asn_name"] or found[0].get("entityName")
    if not series:
        return None, problems  # nothing read for this network: listed in problems, no record
    if thin_out:  # BO-IND-24: a signal of a few /24s swings by whole points, so it is named and left unmeasured
        for ds in list(series):
            med = _baseline(series[ds], lookback)
            if med is not None and med < ioda.MIN_BASELINE[ds]:
                rec["low_count"].append(ds)
                del series[ds]

    if span:
        basis = "IODA outage events on this network"
    else:
        runs = [r for r in (_low_run(s, lookback, now, pct) for s in series.values()) if r]
        span = max(runs, key=lambda r: (r[1] - r[0], r[1])) if runs else None
        basis = f"points >= {pct:g}% under the 7-day median" if span else f"last {CURRENT_HOURS} h"
        span = span or (now - CURRENT_HOURS * 3600, now)
    start, end = span[0], min(span[1], now)
    rec.update({"window_start": _iso(start), "window_end": _iso(end), "window_minutes": (end - start) // 60,
                "window_basis": basis})
    for ds, s in series.items():
        m = ioda.signal_drop(s, start, end)
        if m is None:
            continue
        key = "bgp" if ds == "bgp" else "probing"
        rec[SIGNALS[ds]] = m["drop_pct"]
        rec[f"{key}_zscore"] = m["zscore"]
    measured = [v for v in (rec["bgp_drop_pct"], rec["probing_drop_pct"]) if v is not None]
    rec["drop_pct"] = max(measured) if measured else None
    if measured and rec["drop_pct"] >= pct and rec["window_minutes"] >= minutes:
        rec["indicator_id"] = ind
    parts = [f"{LABELS[ds]} -{rec[f]}%" if rec[f] else f"{LABELS[ds]} no drop"
             for ds, f in SIGNALS.items() if rec[f] is not None]
    thin = rec.get("low_count") or []
    rec["summary"] = (f"{rec['label']} ({rec['asn']}): {', '.join(parts) or 'no signal measured'} over "
                      f"{ioda.duration_text(rec['window_minutes'])} to {rec['window_end']} ({basis}), against the 7 days before."
                      + (f" Not measured, as its 7-day median is under {ioda.MIN_BASELINE['bgp']:g} and too thin to "
                         f"measure: {' and '.join(LABELS[d] for d in thin)}." if thin else "")
                      + (f" IODA has no {' or '.join(LABELS[d] for d in rec['no_series'])} series for this network."
                         if rec.get("no_series") else ""))
    return rec, problems
