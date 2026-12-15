"""GEO operators' satellites and what Orbit's GEO region files recorded for them, on the Satellite tab. Page only.

For each counted network whose operator flies its own GEO satellites (the register's constellation is GEO), the page
lists those satellites, the region each sat in on Orbit's newest day file, and every event Orbit recorded for them over
the last DAYS days, each linked to Orbit's object page. It is context for a reader and never a cause: nothing here
reaches feed.geojson, an item, a hypothesis or a lane's health. COP merges both programs' feeds, so an Orbit reading
repeated inside a Blackout item would count twice.

The fleet map is `geo_fleet.json`, by NORAD number, never by name: each satellite has GCAT's owner code and a source
link. A satellite whose operator or role is unclear is left out and named there. Operators that buy capacity on
others' satellites (Marlink, Speedcast, Gilat Telecom, KVH) say "no fleet mapped", never a guess.

Read each live run (shape from real files, tests/fixtures/geo_fleet/MANIFEST.json):

  RELEASES/geo-<YYYY>/<day>.geo-region.json   schema orbit-geo-region/1, one a UTC day, about 430 KB; `events` rows
                                              are dicts (day, norad, kind, name, region, from, epoch), `regions` maps
                                              a NORAD number to [region, epoch]

Orbit's own event words and definitions (orbit/geo_region.py), used as they are:
  new       first seen near GEO, launched within the last year
  returned  first seen near GEO in Orbit's data, launched earlier (back after a gap in public elements)
  arrived   in the zone, and wasn't the day before
  left up   zone to graveyard; left down: zone to below; left: zone to crossing or inclined
  quiet     an active payload in the zone whose latest elements passed 7 days old that day
  gone      near GEO the day before, not any more (decayed, moved away, or dropped from the public catalogue)

Worked example: IPSTAR 1 (28786) went quiet on 19 Nov 2026 and left up (zone to graveyard) on 21 Nov 2026, while
IPSTAR Australia's traffic read about its weekday normal. A fleet event with no traffic change is what this shows; it
is not called a retirement unless a source says so.

No Space-Track query is made here: the files are Orbit's public release. Element sets are USSPACECOM's; the region and
event reading is Orbit's (TIC), not reviewed by USSPACECOM; not for operational use (orbit/doctrine/
spacetrack-disclaimer.md). A missing day is listed in this document's own `problems` and never in the run's collection
problems; the release name carries the year, so 1 Jan reads `geo-<new year>`.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from . import satcom

NAME = "satcom-geo-fleet.json"   # published as site/data/satcom-geo-fleet.json, never inside the snapshot or the feed
FORMAT = "blackout-satcom-geo-fleet/1"
FILE = Path(__file__).with_name("geo_fleet.json")
RELEASES = "https://github.com/metacog-osint/orbit/releases/download"
ORBIT = "https://orbit.theintelligence.company"
DAYS = 30
WORKERS = 6
CREDIT = ("Source: Space-Track.org, United States Space Command (USSPACECOM), 18th Space Defense Squadron. Element sets "
          "are USSPACECOM's, redistributed under its blanket approval for basic space situational awareness data. The "
          "regions and events are Orbit's (The Intelligence Company) reading of those element sets, not reviewed or "
          "endorsed by USSPACECOM. Not for operational use.")
GCAT_CREDIT = "Owners from GCAT (J. McDowell, planet4589.org/space/gcat), CC BY 4.0."


def load(path: Path = FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def day_url(day: str) -> str:
    return f"{RELEASES}/geo-{day[:4]}/{day}.geo-region.json"


def object_link(norad: int) -> str:
    return f"{ORBIT}/object.html?n={norad}"


def window(now, days: int = DAYS) -> list[str]:
    """The UTC days to read, oldest first: the DAYS days before today (Orbit's file for today may not be out yet) and
    today itself."""
    today = now.date() if hasattr(now, "date") else now
    return [(today - timedelta(days=k)).isoformat() for k in range(days, -1, -1)]


def fetch(now, get=None, fleet: dict | None = None, days: int = DAYS) -> dict:
    """The page's document. Raises only when no day in the window could be read; a missing day is left out and listed
    in `problems` (today's file is not listed when it is simply not out yet)."""
    from . import ioda
    get = get or ioda._get_json
    fleet = fleet or load()
    days = window(now, days)
    problems: list[dict] = []

    def one(day: str):
        try:
            return day, get(day_url(day))
        except Exception as exc:  # noqa: BLE001 - listed; the day is left out, never read as "no event"
            if day != days[-1]:
                problems.append({"day": day, "error": f"{type(exc).__name__}: {exc}"[:200]})
            return day, None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        files = {d: f for d, f in pool.map(one, days) if f and f.get("schema") == "orbit-geo-region/1"}
    read = sorted(files)
    if not read:
        raise ValueError(f"none of the {len(days)} GEO region days to {days[-1]} could be read")
    newest = files[read[-1]].get("regions") or {}
    wanted = {s["norad"] for f in fleet["fleets"] for s in f["satellites"]}
    events: dict[int, list[dict]] = {}
    for d in read:
        for e in files[d].get("events") or []:
            if e.get("norad") in wanted:
                events.setdefault(e["norad"], []).append(
                    {k: e.get(k) for k in ("day", "kind", "region", "from")})
    fleets = []
    for f in fleet["fleets"]:
        sats = []
        for s in f["satellites"]:
            where = newest.get(str(s["norad"]))
            sats.append({"norad": s["norad"], "name": s["name"], "region": where[0] if where else None,
                         "epoch": where[1] if where else None, "link": object_link(s["norad"]),
                         "source": s["source"], "note": s.get("note"), "events": events.get(s["norad"], [])})
        fleets.append({"id": f["id"], "operator": f["operator"], "networks": f["networks"], "satellites": sats,
                       "left_out": f.get("left_out", []), "source": f.get("source")})
    return {"format": FORMAT, "mode": "live", "checked_at": satcom._ts(now), "first_day": read[0], "last_day": read[-1],
            "days_read": len(read), "days": len(days), "credit": CREDIT, "gcat_credit": GCAT_CREDIT,
            "fleets": fleets, "no_fleet": fleet.get("no_fleet", []),
            "problems": sorted(problems, key=lambda p: p["day"])}


def failed(now, exc: BaseException) -> dict:
    """What the page reads when Orbit's files could not be read: no rows, and why."""
    return {"format": FORMAT, "mode": "live", "checked_at": satcom._ts(now), "fleets": [], "no_fleet": [],
            "credit": CREDIT, "problems": [{"day": None, "error": f"{type(exc).__name__}: {exc}"[:200]}]}


def fleet_problems(fleet: dict, networks: list[dict]) -> list[str]:
    """Checks the fleet map against the satellite register; an empty list when they agree (tested)."""
    out = []
    by_asn = {n["asn"]: n for n in networks}
    seen: set[int] = set()
    for f in fleet["fleets"]:
        for asn in f["networks"]:
            n = by_asn.get(asn)
            if not n:
                out.append(f"{f['id']}: AS{asn} is not in the register")
            elif n.get("constellation") != "GEO" or n.get("class") not in satcom.COUNTED:
                out.append(f"{f['id']}: AS{asn} is not a counted GEO network")
        for s in f["satellites"]:
            if not isinstance(s.get("norad"), int) or not s.get("source", "").startswith("https://") or not s.get("owner"):
                out.append(f"{f['id']}: {s.get('name')} needs a NORAD number, a GCAT owner and a source link")
            if s.get("norad") in seen:
                out.append(f"{s.get('name')} is in two fleets")
            seen.add(s.get("norad"))
    mapped = {a for f in fleet["fleets"] for a in f["networks"]} | {a for x in fleet.get("no_fleet", []) for a in x["networks"]}
    for n in networks:
        if n.get("class") in satcom.COUNTED and n.get("constellation") in ("GEO", None) and n["asn"] not in mapped:
            out.append(f"AS{n['asn']} ({n.get('operator')}) is counted, GEO or blank, and has no fleet line")
    return out
