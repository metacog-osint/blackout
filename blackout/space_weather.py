"""Space weather measured in an outage's own hours, beside outages and satellite providers' reports. Page only.

Noisefloor collects NOAA's scales, GFZ's and NOAA's Kp and the ICAO centres' advisories once and publishes them
(contract nf-swx/1); Blackout reads those files and nothing else. A reading is a fact beside a row and never a cause:
nothing here reaches feed.geojson, an item, a direction, a hypothesis or a lane's health. COP reads the same files and
puts space weather beside Blackout's items itself, so a copy inside an item would be counted twice.

Read each live run (shapes from real files, tests/fixtures/space_weather/MANIFEST.json):

  SITE/data/swx/current.json  `indices.kp_3h`, `r_3h`, `s_3h`: 7 days of 3-hour windows with NOAA's G, R and S level;
                              `advisories` (ICAO, in force or ended in the last 7 days; `advisories_state` present means
                              the listing was not read); `scales` and `effects` for the reading now
  SITE/data/swx/history.json  eight Kp values a day since 2020 (GFZ, CC BY 4.0), read only when an outage began before
                              the 7 days; it has no R or S, so those are then given from the time they start
  SITE/data/swx/scales.json   NOAA's wording for each level, word for word; read only when a level is quoted

Rows (`rows` by key):
  outage:<id>                 a country outage, only when a window in its hours reached G3 (STORM_G). Carries NOAA's
                              own "Power systems" text for that level.
  provider:<feed>:<incident>  an open report on a satellite provider's status page (SATELLITE_FEEDS), at any level
  asn:<AS>                    Starlink's network while IODA shows it down (BO-IND-6), at any level
  satcom:<asn>:<cc|world>     a satellite network's flagged traffic drop (BO-IND-21, BO-IND-22), at any level
`now` is the reading at collection for the satellite providers' feed rows: NOAA's levels in the file's own words and
its `effects.satcom` line, quoted whole.

Not read is never quiet: a level with no window read in the hours is null, `read_from` and `read_to` say which part of
the hours the levels cover, and `now` is null when the file is older than its own `valid_for_s` or NOAA's source is
stale. How often outages fall in G3 storms anyway: docs/space-weather-base-rate.md.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

NAME = "space-weather.json"   # published as site/data/space-weather.json, never inside the snapshot or the feed
FORMAT = "blackout-space-weather/1"
SITE = "https://noisefloor.theintelligence.company"
BASE = f"{SITE}/data/swx"
PAGE = f"{SITE}/space"
CONTRACT = "nf-swx/1"
WINDOW = timedelta(hours=3)
STORM_G = 3
SATELLITE_FEEDS = ("starlink", "viasat-mss")
STARLINK = "AS14593"
KP_EDGES = ((5, 9.0), (4, 7.67), (3, 6.67), (2, 5.67), (1, 4.67))  # NOAA's G level for a 3-hour Kp, as the contract states
CREDIT = ("Space weather: NOAA Space Weather Prediction Center; Kp index, GFZ Potsdam (CC BY 4.0); ICAO space weather "
          "advisories, credited to the centre that issued each; collected by Noisefloor (noisefloor.theintelligence.company).")


def _t(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _ts(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def g_level(kp: float) -> int:
    return next((g for g, edge in KP_EDGES if kp >= edge), 0)


def spans(snap: dict, now: datetime) -> dict[str, tuple[datetime, datetime]]:
    """{row key: (from, to)} for every row a reading may stand beside. An open report or drop runs to now."""
    out: dict[str, tuple[datetime, datetime]] = {}

    def add(key, start, end=None):
        a, b = _t(start), min(end or now, now)
        if a and a <= b:
            out[key] = (a, b)
    for o in snap.get("outages") or []:
        a = _t(o.get("start_time"))
        if a:
            add(f"outage:{o['id']}", o["start_time"], a + timedelta(minutes=o.get("duration_minutes") or 0))
    for i in snap.get("provider_incidents") or []:
        if i.get("feed") in SATELLITE_FEEDS:
            add(f"provider:{i['feed']}:{i['incident_id']}", i.get("started_at"))
    for r in snap.get("asn_watch") or []:
        if r.get("asn") == STARLINK and r.get("indicator_id"):
            add(f"asn:{r['asn']}", r.get("window_start"), _t(r.get("window_end")))
    for n in (snap.get("satcom_traffic") or {}).get("networks") or []:
        radar = n.get("radar") or {}
        for cc, m in {"world": radar.get("world"), **(radar.get("countries") or {})}.items():
            w, s = (m or {}).get("weekday") or {}, (m or {}).get("short") or {}
            if w.get("state") == "fired" and w.get("since"):
                add(f"satcom:{n['asn']}:{cc}", w["since"])
            elif s.get("state") == "fired" and s.get("since"):  # a short drop states its own end
                add(f"satcom:{n['asn']}:{cc}", s["since"], _t(s.get("until")))
    return out


def kp_windows(current: dict, history: dict | None = None) -> dict[datetime, dict]:
    """{window start: {kp, g, estimated}}; the 7-day file wins over the history where both hold a window."""
    out: dict[datetime, dict] = {}
    for d in (history or {}).get("days") or []:
        t0 = _t(f"{d['day']}T00:00:00Z")
        for i, kp in enumerate(d.get("kp") or []):
            if kp is not None:
                out[t0 + i * WINDOW] = {"kp": kp, "g": g_level(kp)}
    for r in (current.get("indices") or {}).get("kp_3h") or []:
        t, kp = _t(r.get("start")), r.get("kp")
        if t and kp is not None:
            g = r.get("g")
            out[t] = {"kp": kp, "g": g_level(kp) if g is None else g}
            if r.get("kind") == "estimated":
                out[t]["estimated"] = True
    return out


def _level_windows(current: dict, name: str, keep: tuple[str, ...]) -> dict[datetime, dict]:
    out = {}
    for r in (current.get("indices") or {}).get(name) or []:
        t = _t(r.get("start"))
        if t and r.get("max") is not None:
            out[t] = {"level": r["max"], **{k: r[k] for k in keep if r.get(k) is not None}}
    return out


def _within(windows: dict[datetime, dict], a: datetime, b: datetime) -> dict[datetime, dict]:
    return {t: w for t, w in windows.items() if t < b and t + WINDOW > a or t <= a == b < t + WINDOW}


def _highest(windows: dict[datetime, dict], a: datetime, b: datetime, rank) -> dict | None:
    """The highest window in the hours (the first, if several), and the part of the hours that was read."""
    got = _within(windows, a, b)
    if not got:
        return None
    t = max(sorted(got), key=lambda x: rank(got[x]))
    out = {**got[t], "start": _ts(t)}
    first, last = min(got), max(got) + WINDOW
    if first > a:
        out["read_from"] = _ts(first)
    if last < b:
        out["read_to"] = _ts(last)
    return out


ADVISORY_DAYS = 7  # current.json lists an ended advisory this long


def advisories_since(current: dict) -> datetime | None:
    """When the advisories on file begin: the first day Noisefloor kept them, or the file's 7 days, the later."""
    made, kept = _t(current.get("generated")), (current.get("advisories_meta") or {}).get("complete_from")
    both = [t for t in (made and made - timedelta(days=ADVISORY_DAYS), kept and _t(f"{kept}T00:00:00Z")) if t]
    return max(both, default=None)


def advisories(current: dict, a: datetime, b: datetime) -> list[dict] | None:
    """The ICAO SATCOM advisories whose times meet the hours; None when the listing was not read, or the hours ended
    before the advisories on file begin."""
    since = advisories_since(current)
    if current.get("advisories_state") or not isinstance(current.get("advisories"), list) or (since and b < since):
        return None
    out = []
    for x in current["advisories"]:
        start, end = _t(x.get("valid_from")), _t(x.get("valid_to")) if x.get("valid_to") else None
        if x.get("effect") != "SATCOM" or not start or start > b or (end and end < a):
            continue
        out.append({k: x.get(k) for k in ("id", "centre_name", "level_name", "observed", "valid_from", "valid_to", "text")
                    if x.get(k) is not None})
    return out


def reading(current: dict, history: dict | None, a: datetime, b: datetime) -> dict:
    g = _highest(kp_windows(current, history), a, b, lambda w: (w["g"], w["kp"]))
    r = _highest(_level_windows(current, "r_3h", ("class_max", "flux_max", "peak")), a, b, lambda w: (w["level"], w.get("flux_max", 0)))
    s = _highest(_level_windows(current, "s_3h", ("pfu_max", "peak")), a, b, lambda w: (w["level"], w.get("pfu_max", 0)))
    if g:
        g["level"] = g.pop("g")
    out = {"from": _ts(a), "to": _ts(b), "G": g, "R": r, "S": s, "satcom_advisories": advisories(current, a, b)}
    since = advisories_since(current)
    if out["satcom_advisories"] is not None and since and since > a:
        out["advisories_from"] = _ts(since)
    return out


def reading_now(current: dict, now: datetime) -> dict | None:
    """NOAA's levels and the satellite-link line at collection, or None when the file is past its own time."""
    made = _t(current.get("generated"))
    noaa = next((s for s in current.get("sources") or [] if s.get("id") == "noaa-swpc"), {})
    if not made or (now - made).total_seconds() > (current.get("valid_for_s") or 10800) or noaa.get("stale", True):
        return None
    levels = {k: {"level": v["now"], "text": v.get("text")} for k, v in (current.get("scales") or {}).items()
              if k in "GRS" and isinstance(v, dict) and v.get("now") is not None}
    if not levels:
        return None
    eff = current.get("effects") or {}
    line = None if eff.get("stale", True) else (eff.get("satcom") or {}).get("text")
    return {"at": current["generated"], "levels": levels, "satcom": line}


def power_text(scales: dict, g: int) -> str | None:
    """NOAA's own words for power systems at this G level."""
    for e in ((scales.get("levels") or {}).get(f"G{g}") or {}).get("effects") or []:
        if str(e.get("label", "")).lower().startswith("power systems"):
            return e.get("text")
    return None


def fetch(now: datetime, snap: dict, get=None) -> dict:
    """The page's document. Raises only when Noisefloor's current file cannot be read; the history and NOAA's wording are
    listed in `problems` when they fail and the rows go without them."""
    from . import ioda
    get = get or ioda._get_json
    current = get(f"{BASE}/current.json")
    if current.get("contract") != CONTRACT:
        raise ValueError(f"contract {current.get('contract')!r}, not {CONTRACT}")
    problems: list[dict] = []
    wanted = spans(snap, now)
    first = min(kp_windows(current), default=now)
    history = scales = None
    if any(a < first for a, _b in wanted.values()):
        try:
            history = get(f"{BASE}/history.json")
        except Exception as exc:  # noqa: BLE001 - listed; the hours before the 7 days then read as not covered
            problems.append({"file": "history.json", "error": f"{type(exc).__name__}: {exc}"[:200]})
    rows = {}
    for key, (a, b) in sorted(wanted.items()):
        r = reading(current, history, a, b)
        if key.startswith("outage:"):
            if not r["G"] or r["G"]["level"] < STORM_G:
                continue
            if scales is None:
                try:
                    scales = get(f"{BASE}/scales.json")
                except Exception as exc:  # noqa: BLE001 - listed; the row goes without NOAA's wording
                    scales = {}
                    problems.append({"file": "scales.json", "error": f"{type(exc).__name__}: {exc}"[:200]})
            r["power"] = power_text(scales, r["G"]["level"])
        rows[key] = r
    return {"format": FORMAT, "mode": "live", "checked_at": _ts(now), "source_generated": current.get("generated"),
            "page": PAGE, "credit": CREDIT, "now": reading_now(current, now), "rows": rows, "problems": problems}


def failed(now: datetime, exc: BaseException) -> dict:
    """What the page reads when Noisefloor could not be read: no rows, and why."""
    return {"format": FORMAT, "mode": "live", "checked_at": _ts(now), "page": PAGE, "credit": CREDIT, "now": None,
            "rows": {}, "problems": [{"file": "current.json", "error": f"{type(exc).__name__}: {exc}"[:200]}]}
