"""The dated reading written into the served page, so a reader or a crawler without JavaScript still gets one.

`reading` says what app.js's Today's reading says about country outages, censorship, corridors and provider incidents
(tests/test_static_reading.py holds the outage part to the page's own function). app.js replaces it when it runs.
`record` counts the history log: how many country outages have met BO-IND-1 since the log began, and how many of them
began in one of IODA's collection bursts."""
from __future__ import annotations

import gzip
import html
import json
from datetime import datetime
from pathlib import Path

LOG_BEGAN = "18 Nov 2026"
# Published at BO-IND-1 before bursts were held (method blackout-1.2, 30 Dec 2026): 62 countries' BGP events began at
# 04:50 UTC on 10 Dec and 58 countries' in the half hour from 13:00 UTC on 15 Dec.
IN_A_BURST = frozenset({f"blackout:outage:{cc}:2026-12-10T04" for cc in ("dm", "gd", "pw", "st", "tl", "vu")}
                       | {"blackout:outage:fm:2026-12-15T13"})


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _time(iso: str) -> str:
    t = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")
    return f"{t:%H:%M} UTC on {t.day} {t:%b %Y}"


def outage_words(total: int, met: int) -> str | None:
    """The outage part of the reading, in app.js outageReading's words."""
    if not total:
        return None
    dips = _n(total - met, "single-signal dip")
    if not met:
        return f"No outage met Blackout’s outage rule; {dips} measured by IODA"
    head = f"{_n(met, 'outage')} met the outage rule"
    return f"{head}, and {dips} did not, measured by IODA" if total > met else f"{head}, measured by IODA"


def reading(snap: dict, feed_doc: dict) -> str:
    """What this run read, dated. A source that was not read is said to be unknown."""
    unread = {p.get("source") for p in (snap.get("collection") or {}).get("problems") or []
              if not (p.get("country") or p.get("asn") or p.get("region"))}
    props = [f["properties"] for f in feed_doc.get("features") or []]
    outages = [p for p in props if p["id"].startswith(("blackout:outage:", "blackout:telescope:"))]
    met = sum(1 for p in outages if p.get("indicator_id") == "BO-IND-1")
    parts = [outage_words(len(outages), met)]
    high = sum(1 for c in snap.get("censorship") or [] if c["anomaly_rate"] >= 0.15 and c["measurement_count"] >= 50)
    if high:
        parts.append(f"{_n(high, 'country', 'countries')} at or above 15% in OONI’s censorship measurements")
    if snap.get("corridor_alerts"):
        parts.append(_n(len(snap["corridor_alerts"]), "cable corridor alert"))
    open_ = sum(1 for i in snap.get("provider_incidents") or [] if not i.get("long_running"))
    if open_:
        parts.append(f"{_n(open_, 'provider incident')} open on the providers’ own status pages")
    parts = [p for p in parts if p]
    text = f"At {_time(snap['generated_at'])}: " + ("; ".join(parts) + "." if parts else
                                                     "no outage, censorship reading, cable alert or provider incident.")
    if "ioda" in unread:
        text += " IODA could not be read, so country outages are unknown, not zero."
    if "ooni" in unread and not snap.get("censorship"):
        text += " OONI could not be read, so censorship is unknown, not zero."
    return text


def record(log_dir: Path) -> str | None:
    """The log's count of country outages at BO-IND-1, or None when there is no log."""
    met: dict[str, dict] = {}
    shutdown, corridor = set(), set()
    files = sorted(log_dir.rglob("*.jsonl.gz")) if log_dir.is_dir() else []
    for path in files:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                if '"blackout:outage:' not in line and '"blackout:corridor:' not in line:
                    continue
                row = json.loads(line)
                if row["id"].startswith("blackout:corridor:"):
                    corridor.add(row["id"])
                    continue
                item = row.get("item") or {}
                p = item.get("properties", item)
                if p.get("indicator_id") == "BO-IND-1":
                    met[row["id"]] = p
                if p.get("hypothesis_id") == "BO-H-1A" and p.get("direction") == "supports":
                    shutdown.add(row["id"])
    if not files:
        return None
    burst = len(IN_A_BURST & met.keys())
    said = (f"Since {LOG_BEGAN}, {_n(len(met), 'country outage')} {'has' if len(met) == 1 else 'have'} met the outage rule"
            + (f". {burst} of them began in a half hour when IODA listed events in more than 50 countries at once, which "
               "reads as a collection fault, and since 30 Dec 2026 Blackout holds those back" if burst else "") + ". ")
    said += (f"{_n(len(shutdown), 'outage')} supported a shutdown" if shutdown else "No outage supported a shutdown")
    said += (f", and {_n(len(corridor), 'cable-corridor judgment')} {'has' if len(corridor) == 1 else 'have'} been published."
             if corridor else ", and no cable-corridor judgment has been published.")
    return said


def fill(page: str, snap: dict, feed_doc: dict, log_dir: Path) -> str:
    """index.html with the reading and the record in their empty elements. A seed build says that it is made up."""
    live = snap.get("mode") == "live"
    text = reading(snap, feed_doc) if live else "This build holds made-up test data, so it has no reading."
    rec = record(log_dir) if live else None
    for tag, words in (('id="reading" aria-live="polite">', text), ('id="record">', rec or "")):
        if page.count(tag + "</p>") != 1:
            raise ValueError(f"index.html: no empty element for {tag}")
        page = page.replace(tag + "</p>", tag + html.escape(words, quote=False) + "</p>")
    return page
