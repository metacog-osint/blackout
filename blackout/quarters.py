"""Quarterly digest (data/quarters.json, page quarterly.html), built from the settled days in
history/trends-days.jsonl (blackout/trends.py, blackout/archive.py).

For each calendar quarter (UTC days) that the archive holds any day of, per country and in all:

  episodes        IODA outage episodes started (BGP, active probing or darknet merged; darknet alone not counted, so a day
                  whose only IODA hours are darknet's counts none: rows archived before 6 Dec 2026 counted them)
  hours           outage hours on BGP or active probing, less the hours of standing flags (a BGP-only flag that never
                  clears: marked `standing: true` on the day, or found again by trends.standing_runs over the whole
                  archive, since rows archived before 20 Nov 2026 carry no mark), given apart as `standing_hours`
  outage_days     days with any counted hour
  radar_outages   outages Cloudflare's analysts annotated (CC BY-NC 4.0), on their start day
  radar_anomalies traffic anomalies Cloudflare verified that no annotation covers, on their start day
  netblocks       NetBlocks posts about the country's connectivity

A quarter is `complete` only when the archive holds every one of its days. The digest is a count of what the sources
reported, not a judgment: no trend arrow, no ranking of risk. Counts are uneven by design of the sources (BGP sees
small networks drop out), so a country is compared only with itself, and a change from the previous quarter is given
only when both quarters are complete. A field no row carried for the quarter stays null, never 0.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

FORMAT = "blackout-quarters/1"
NAME = "quarters.json"
FIELDS = ("episodes", "hours", "standing_hours", "outage_days", "radar_outages", "radar_anomalies", "netblocks")


def quarter_of(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def bounds(q: str) -> tuple[date, date]:
    """First and last day of a quarter '2026-Q4'."""
    y, n = int(q[:4]), int(q[-1])
    first = date(y, 3 * (n - 1) + 1, 1)
    nxt = date(y + (n == 4), 1 if n == 4 else 3 * n + 1, 1)
    return first, nxt - timedelta(days=1)


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _add(acc: dict, key: str, value) -> None:
    if value is None:
        return
    acc[key] = round((acc.get(key) or 0) + value, 2)


def standing_days(rows: list[dict]) -> set[tuple[str, str]]:
    """(country, day) pairs inside a standing flag: marked `standing` on the row, or found again over the whole archive
    by trends.py's own rule (rows archived before the flag existed carry no mark)."""
    from blackout import trends
    dates = sorted({r["day"] for r in rows if r.get("kind") == "day" and r.get("day")})
    by: dict[str, dict[str, dict]] = {}
    out = set()
    for r in rows:
        if r.get("kind") == "country" and r.get("country") and r.get("day"):
            by.setdefault(r["country"], {})[r["day"]] = r
            if r.get("standing"):
                out.add((r["country"], r["day"]))
    for cc, days in by.items():
        found, _runs = trends.standing_runs(days, dates)
        out.update((cc, d) for d in found)
    return out


def episodes(r: dict) -> int | None:
    """A day row's episodes, none when its only IODA hours are the darknet's (rows archived before 6 Dec 2026 counted
    those). A day that held both kinds keeps its count, which the row cannot split."""
    signals = r.get("hours_by_signal")
    if r.get("episodes") and signals and not (set(signals) & {"bgp", "ping-slash24"}):
        return 0
    return r.get("episodes")


def build(rows: list[dict], names: dict[str, str] | None = None) -> dict:
    from blackout import archive
    names = names or {}
    rows = archive.newest_days(rows)    # a day read again later counts once, by its newest reading
    standing_at = standing_days(rows)
    held: dict[str, set] = {}
    per: dict[str, dict[str, dict]] = {}
    for r in rows:
        day = r.get("day")
        if not day:
            continue
        q = quarter_of(day)
        if r.get("kind") == "day":
            held.setdefault(q, set()).add(day)
        if r.get("kind") != "country" or not r.get("country"):
            continue
        c = per.setdefault(q, {}).setdefault(r["country"], {})
        _add(c, "episodes", episodes(r))
        if r.get("hours") is not None:
            standing = (r["country"], day) in standing_at
            _add(c, "standing_hours" if standing else "hours", r["hours"])
            c.setdefault("hours", 0)
            c.setdefault("standing_hours", 0)
            if not standing and r["hours"] > 0:
                _add(c, "outage_days", 1)
            c.setdefault("outage_days", 0)
        ro = r.get("radar_outages")    # the annotations themselves (a list); older rows may carry a count
        _add(c, "radar_outages", len(ro) if isinstance(ro, list) else ro)
        _add(c, "radar_anomalies", r.get("radar_anomalies"))
        _add(c, "netblocks", r.get("netblocks_connectivity"))
    quarters = []
    for q in sorted(set(held) | set(per)):
        first, last = bounds(q)
        days = sorted(held.get(q, ()))
        n_days = (last - first).days + 1
        countries = []
        for cc, v in per.get(q, {}).items():
            row = {"cc": cc, "name": names.get(cc, cc)}
            row.update({k: v.get(k) for k in FIELDS})
            countries.append(row)
        countries.sort(key=lambda x: (-(x["hours"] or 0), -(x["episodes"] or 0), x["name"]))
        total = {k: (round(sum(x[k] for x in countries if x[k] is not None), 2)
                     if any(x[k] is not None for x in countries) else None) for k in FIELDS}
        total["countries_with_outage"] = sum(1 for x in countries if (x["hours"] or 0) > 0)
        months = {}
        for x in rows:
            if x.get("kind") == "country" and x.get("day") and quarter_of(x["day"]) == q:
                m = months.setdefault(x["day"][:7], {"hours": 0.0, "episodes": 0})
                if (x.get("country"), x["day"]) not in standing_at:
                    m["hours"] = round(m["hours"] + (x.get("hours") or 0), 2)
                m["episodes"] += episodes(x) or 0
        quarters.append({"quarter": q, "first": first.isoformat(), "last": last.isoformat(), "days": n_days,
                         "days_held": len(days), "held_from": days[0] if days else None,
                         "held_to": days[-1] if days else None, "complete": len(days) == n_days,
                         "total": total, "months": [dict(month=k, **v) for k, v in sorted(months.items())],
                         "countries": countries})
    for prev, cur in zip(quarters, quarters[1:]):
        if prev["complete"] and cur["complete"]:
            before = {c["cc"]: c for c in prev["countries"]}
            cur["previous"] = prev["quarter"]
            for c in cur["countries"]:
                p = before.get(c["cc"])
                c["hours_previous"] = p["hours"] if p else 0
    return {"format": FORMAT, "quarters": quarters[::-1]}
