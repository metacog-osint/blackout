"""Government orders behind an outage: a hand-kept register, `acknowledged.json`.

An outage is marked Acknowledged only when the register holds an order a government published itself for that country
and those dates, cited by an https link to the government's own copy. A press report, an operator's notice or another
tracker's rating is not enough. The mark is context beside the measurement: it changes no tier, direction or
judgment. Each entry: country (ISO 3166 alpha-2), title (the order's, with the issuing body), url, issued, start
(first day the order covers) and end (last day, null while it is in force), dates as YYYY-MM-DD."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

FILE = Path(__file__).with_name("acknowledged.json")


def load(path: Path = FILE) -> list[dict]:
    """The register's entries, checked; a malformed entry raises so it cannot be published."""
    rows = json.loads(path.read_text(encoding="utf-8"))["orders"]
    for r in rows:
        if len(r["country"]) != 2 or not r["country"].isupper():
            raise ValueError(f"acknowledged register: country {r['country']!r}")
        if not r["title"].strip() or not r["url"].startswith("https://"):
            raise ValueError("acknowledged register: an entry needs a title and an https link")
        for k in ("issued", "start", "end"):
            if not (k == "end" and r[k] is None):
                date.fromisoformat(r[k])
    return rows


def orders_for(orders: list[dict], cc: str, start: str, minutes) -> list[dict]:
    """The orders for `cc` whose days overlap the outage's, newest issued first."""
    if not orders or not cc or not start:
        return []
    first = datetime.strptime(start[:13], "%Y-%m-%dT%H").replace(tzinfo=timezone.utc)
    last = first + timedelta(minutes=max(int(minutes or 0), 0))
    o0, o1 = first.strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d")
    hits = [r for r in orders if r["country"] == cc.upper() and r["start"] <= o1 and (r["end"] is None or r["end"] >= o0)]
    hits.sort(key=lambda r: r["issued"], reverse=True)
    return [{k: r[k] for k in ("title", "url", "issued", "start", "end")} for r in hits]


def text(orders: list[dict]) -> str:
    if not orders:
        return ""
    listed = "; ".join(f"\"{r['title']}\" (issued {r['issued']}, {r['url']})" for r in orders)
    return (f" Acknowledged: a government order covering these dates is on Blackout's register: {listed}. The order "
            "does not by itself show that it caused this drop.")
