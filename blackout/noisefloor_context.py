"""Noisefloor's GPS interference readings beside Starlink's countries on the Satellite tab. Page only.

For each country Blackout measures Starlink in (satcom.py), the page shows what Noisefloor, the suite's GPS interference
monitor, measured there on one UTC day, how often it did over the last DAYS days, or that it has no reading there. It is
context for a reader and never a cause: nothing here reaches feed.geojson, an item, a hypothesis or a lane's health. COP
merges both programs' feeds, so a Noisefloor reading repeated inside a Blackout item would count twice.

Read each live run (shapes from real files, tests/fixtures/noisefloor/MANIFEST.json):

  SITE/data/gnss/days.json        the days Noisefloor has published; the window is the last DAYS of them
  SITE/data/cell_countries.json   H3 res-2 region -> {country: sample points}, the region-to-country table Noisefloor
                                  tags its own items with
  SITE/data/events/<day>.json     the day's graded events; `jam` (severe GPS error) events graded major or notable count
  RELEASES/pnt-data-<YYYY-MM>/<day>.coverage.json
                                  covered regions; `thin` = fewer than 10 of a region's 49 res-4 cells had 3+ aircraft

Three states for a country and day:
  measured   at least one such event has a region that reaches into the country. `border_only`: every such region lies
             mostly outside it, so the event may have been over a neighbour or the sea.
  nothing    no such event, and regions that are not thin hold ADEQUATE_PCT or more of the country's sample points.
  no_reading no such event, and less than that is covered. Too few aircraft to measure; never "no interference".

Base rate: `measured_days` of `days_read`, with `nothing_days` and `no_reading_days` beside it. On the 30 days to
13 Dec 2026 Ukraine had 22 measured days, all border_only, with 6 to 10% covered; Nigeria, Yemen and Zimbabwe had no covered
region on any day; Germany had 19 and Italy 20, so a line that is there most days says nothing about a drop.

Noisefloor works by UTC day and publishes about a day and a half late, so the day is matched, never the hour: the newest
day, or for a country whose Starlink traffic is under the BO-IND-21 line the day that drop began (`pending` until
Noisefloor publishes it). Spoofing and space-weather readings are not counted here. A failed read is listed in this
document's own `problems` and never in the run's collection problems.

Licence: Noisefloor's files derive from adsb.lol's archive (ODbL 1.0). The page credits both and links to them; the
per-region tables are read and never republished.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from . import satcom

NAME = "satcom-noisefloor.json"   # published as site/data/satcom-noisefloor.json, never inside the snapshot or the feed
FORMAT = "blackout-satcom-noisefloor/1"
SITE = "https://noisefloor.theintelligence.company"
RELEASES = "https://github.com/metacog-osint/noise-floor/releases/download"
ASN = 14593                       # Starlink: the other networks' countries look like gateways, not where terminals are
DAYS = 30
ADEQUATE_PCT = 50.0
TIERS = ("major", "notable")
WORKERS = 6
CREDIT = "Contains data derived from adsb.lol (ODbL 1.0), processed by Noisefloor (noisefloor.theintelligence.company)."


def countries(traffic: dict | None) -> dict[str, str | None]:
    """{country: UTC day its flagged Starlink drop began, or None} for every country with a Starlink reading."""
    out: dict[str, str | None] = {}
    for row in (traffic or {}).get("networks") or []:
        if row.get("asn") != ASN:
            continue
        for cc, m in ((row.get("radar") or {}).get("countries") or {}).items():
            w = (m or {}).get("weekday") or {}
            out[cc] = w["since"][:10] if w.get("state") == "fired" and w.get("since") else None
    return out


def day_reading(cc: str, events: dict, coverage: dict, cells: dict) -> dict:
    """One country on one day: {state, events, covered_pct, border_only?, at?}."""
    total = sum(v.get(cc, 0) for v in cells.values())
    col = {name: i for i, name in enumerate(coverage["cols"])}
    good = sum(cells.get(r[col["h3_2"]], {}).get(cc, 0) for r in coverage["regions"] if not r[col["thin"]])
    covered = round(100.0 * good / total, 1) if total else 0.0
    hits = [(a, [c for c in a["cells"] if cells.get(c, {}).get(cc)]) for a in events["anomalies"]
            if a.get("m") == "jam" and a.get("tier") in TIERS]
    hits = [(a, mine) for a, mine in hits if mine]
    if not hits:
        return {"state": "nothing" if covered >= ADEQUATE_PCT else "no_reading", "events": 0, "covered_pct": covered}
    top = max(hits, key=lambda x: (x[0]["tier"] == "major", x[0].get("excess") or 0))[0]
    out = {"state": "measured", "events": len(hits), "covered_pct": covered, "at": [top["lat"], top["lon"]]}
    if not any(_mostly(cells[c], cc) for _a, mine in hits for c in mine):
        out["border_only"] = True
    return out


SAMPLES = 56  # a res-2 region's sample points (49 res-4 children, 6 corners, centre); points at sea have no country


def _mostly(cell: dict, cc: str) -> bool:
    return cell.get(cc, 0) * 2 >= SAMPLES


def event_link(day: str, at: list | None = None) -> str:
    """Noisefloor's map on that day's severe GPS error layer, centred on the event when there is one."""
    return f"{SITE}/map#day={day}&m=jam" + (f"&v={at[0]:.2f},{at[1]:.2f},4" if at else "")


def fetch(now, traffic: dict | None, get=None) -> dict | None:
    """The page's document, or None when no Starlink country was measured this run. Raises only if Noisefloor's day
    list or region table cannot be read; a day with a missing file is left out and listed in `problems`."""
    from . import ioda
    get = get or ioda._get_json
    wanted = countries(traffic)
    if not wanted:
        return None
    published = sorted(d["day"] for d in get(f"{SITE}/data/gnss/days.json"))
    cells = get(f"{SITE}/data/cell_countries.json")["cells"]
    window = published[-DAYS:]
    days = sorted(set(window) | {d for d in wanted.values() if d in published})
    problems: list[dict] = []

    def one(day: str):
        try:
            return day, (get(f"{SITE}/data/events/{day}.json"),
                         get(f"{RELEASES}/pnt-data-{day[:7]}/{day}.coverage.json"))
        except Exception as exc:  # noqa: BLE001 - listed; the day is left out of the base rate, never counted as quiet
            problems.append({"day": day, "error": f"{type(exc).__name__}: {exc}"[:200]})
            return day, None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        files = {d: f for d, f in pool.map(one, days) if f}
    read = [d for d in window if d in files]
    if not read:
        raise ValueError(f"none of the last {len(window)} days could be read")
    rows = {}
    for cc, since in sorted(wanted.items()):
        by = {d: day_reading(cc, *f, cells) for d, f in files.items()}
        states = [by[d]["state"] for d in read]
        day = since or read[-1]
        row = {"day": day, "drop_day": bool(since)}
        row.update(by.get(day) or {"state": "pending" if day > published[-1] else "unread"})
        row["link"] = event_link(day if day in files else read[-1], row.pop("at", None))
        row["days"] = {s: states.count(s) for s in ("measured", "nothing", "no_reading")}
        row["border_days"] = sum(1 for d in read if by[d].get("border_only"))
        rows[cc] = row
    return {"format": FORMAT, "mode": "live", "checked_at": satcom._ts(now), "asn": ASN, "first_day": read[0],
            "last_day": read[-1], "days_read": len(read), "adequate_pct": ADEQUATE_PCT, "credit": CREDIT,
            "countries": rows, "problems": sorted(problems, key=lambda p: p["day"])}


def failed(now, exc: BaseException) -> dict:
    """What the page reads when Noisefloor could not be read: no rows, and why."""
    return {"format": FORMAT, "mode": "live", "checked_at": satcom._ts(now), "asn": ASN, "countries": {},
            "credit": CREDIT, "problems": [{"day": None, "error": f"{type(exc).__name__}: {exc}"[:200]}]}
