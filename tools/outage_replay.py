"""How often does the country outage rule catch a reported outage, and how often does it flag one nobody reported?

The counting rule, fixed before the count, and the result: docs/outage-detector-evaluation.md. No live run uses this.

    python tools/outage_replay.py run --cache DIR --out FILE     # read IODA into DIR, replay, write the counts
    python tools/outage_replay.py report FILE                    # the tables of the document, as Markdown

The replay calls ioda.fetch_ioda_live, the code the site runs, at every scheduled run time, with the answers cut to what
had happened by then. IODA is read one request at a time. A part already in DIR is not read again, so a run that stops
can be started again. `run` needs an address IODA answers: .github/workflows/outage-replay.yml runs it.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))

from blackout import ioda  # noqa: E402

H, DAY = 3600, 86400
# The period in which every country is replayed: the days of history/trends-days.jsonl when the rule was written.
FIRST, LAST = "2026-09-21", "2026-12-27"     # LAST not included
WARM_DAYS = 3                                # runs before FIRST, so that a kept peak or a burst is known on its first day
RUN_HOURS, RUN_MINUTE = (1, 5, 9, 13, 17, 21), 45   # the scheduled runs, UTC
LOOKBACK_S = 14 * DAY                        # IODA's default: how long before the window an event may have begun
EVENT_CHUNK_S, SIGNAL_CHUNK_S = 14 * DAY, 21 * DAY
EVENT_LIMIT, LIVE_LIMIT = 5000, 500
# A Radar outage has a day and no hour here, so an incident may begin 6 hours either side of that UTC day.
RADAR_BEFORE_S, RADAR_AFTER_S = 6 * H, 30 * H
# A NetBlocks post follows the start of what it reports.
POST_AFTER_S, POST_BEFORE_S = 24 * H, 2 * H  # the incident begins from 24 hours before the post to 2 hours after it
SAME_REPORT_S = 72 * H                       # a country's later posts within 72 hours are the same report
SHIFTS = (-14, -7, 7, 14)                    # days: how often a hit would come by chance
PAUSE_S = 1.0
TRIES, RETRY_S = 3, (10, 30)
GIVE_UP_AFTER = 6                            # failed parts in a row


def ts(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def post_ts(iso: str) -> int:
    return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def run_times(lo: int, hi: int) -> list[int]:
    """The scheduled run times in [lo, hi)."""
    out = []
    for d in range(lo // DAY * DAY, hi, DAY):
        out += [t for h in RUN_HOURS if lo <= (t := d + h * H + RUN_MINUTE * 60) < hi]
    return out


class Unread(Exception):
    """A part IODA did not answer. The live code lists it as a problem and measures nothing in its place."""


class Store:
    """IODA's answers in whole parts, kept in `root`: country events by 14 days, one country's signals by 21 days."""

    def __init__(self, root: Path, get=None, pause: float = PAUSE_S):
        self.root, self.get, self.pause = root, get or (lambda u: ioda._get_json(u, ioda.TIMEOUT_S)), pause
        self.mem: dict[str, object] = {}
        self.failed: dict[str, str] = {}
        self.in_a_row = self.requests = 0
        self.steps: set[tuple[str, int]] = set()
        self.lock = threading.Lock()
        root.mkdir(parents=True, exist_ok=True)

    def _part(self, name: str, url: str, trim):
        with self.lock:  # one request at a time, although the live code measures eight incidents at once
            if name in self.mem:
                return self.mem[name]
            if name in self.failed:
                raise Unread(self.failed[name])
            path = self.root / f"{name}.json"
            if path.exists():
                self.mem[name] = json.loads(path.read_text(encoding="utf-8"))
                return self.mem[name]
            if self.in_a_row >= GIVE_UP_AFTER:
                raise SystemExit(f"IODA failed {GIVE_UP_AFTER} parts in a row; stopped. Start the run again later.")
            err = None
            for i in range(TRIES):
                time.sleep(self.pause if i == 0 else RETRY_S[i - 1] * min(1.0, self.pause))
                self.requests += 1
                try:
                    got = trim(self.get(url))
                except (OSError, ValueError) as exc:  # HTTP errors and timeouts are OSError
                    err = f"{type(exc).__name__}: {exc}"[:200]
                    if isinstance(exc, urllib.error.HTTPError) and exc.code < 500:
                        break
                    continue
                self.in_a_row = 0
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(got, separators=(",", ":")), encoding="utf-8")
                tmp.replace(path)
                self.mem[name] = got
                return got
            self.in_a_row += 1
            self.failed[name] = err
            raise Unread(err)

    def events(self, lo: int, hi: int) -> list[dict]:
        """Every country event of the three signals that touches [lo, hi) and began up to LOOKBACK_S before lo."""
        best: dict[tuple, dict] = {}
        for a in range(lo // EVENT_CHUNK_S * EVENT_CHUNK_S, hi, EVENT_CHUNK_S):
            q = urllib.parse.urlencode({"from": a, "until": a + EVENT_CHUNK_S, "entityType": "country",
                                        "limit": EVENT_LIMIT, "extendWindow": LOOKBACK_S + EVENT_CHUNK_S})

            def trim(doc):
                rows = doc.get("data") if isinstance(doc, dict) else None
                if not isinstance(rows, list) or len(rows) >= EVENT_LIMIT:
                    raise ValueError("no data list, or a full page")
                return [{k: e.get(k) for k in ("location", "datasource", "start", "duration", "score")} for e in rows
                        if isinstance(e, dict) and e.get("datasource") in ioda.SIGNALS]
            for e in self._part(f"events-{a}", f"{ioda.API}/outages/events?{q}", trim):
                k = (e["location"], e["datasource"], e["start"])  # cut at each part's end: the longest is whole
                if k not in best or (e["duration"] or 0) > (best[k]["duration"] or 0):
                    best[k] = e
        return sorted(best.values(), key=lambda e: (e["start"], str(e["location"]), e["datasource"]))

    def signals(self, cc: str, lo: int, hi: int) -> list[dict]:
        """The three series of one country in [lo, hi), in IODA's own steps."""
        out: dict[str, dict] = {}
        for a in range(lo // SIGNAL_CHUNK_S * SIGNAL_CHUNK_S, hi, SIGNAL_CHUNK_S):
            q = urllib.parse.urlencode({"from": a, "until": a + SIGNAL_CHUNK_S})

            def trim(doc):
                return [{k: s.get(k) for k in ("entityName", "datasource", "from", "step", "values")}
                        for s in ioda._series(doc) if s.get("datasource") in ioda.SIGNALS]
            for s in self._part(f"signals-{cc}-{a}", f"{ioda.API}/signals/raw/country/{cc}?{q}", trim):
                step, t0, vals = int(s.get("step") or 0), int(s.get("from") or 0), s.get("values") or []
                if not step:
                    continue
                self.steps.add((s["datasource"], step))
                one = out.setdefault(s["datasource"], {"entityName": s.get("entityName"), "datasource": s["datasource"],
                                                       "from": -(-lo // step) * step, "step": step, "at": {}})
                if step != one["step"]:
                    raise Unread(f"the step of {s['datasource']} changes between two parts")
                i0, i1 = max(0, -(-(lo - t0) // step)), min(len(vals), -(-(hi - t0) // step))
                one["at"].update((t0 + i * step, vals[i]) for i in range(i0, i1))
        for s in out.values():
            at = s.pop("at")
            s["from"] = min(at, default=lo)
            s["values"] = [at.get(t) for t in range(s["from"], hi, s["step"])]
        return list(out.values())


def answers(store: Store, events: list[dict], now: int, only: str | None = None, seen: dict | None = None):
    """The `fetch` of ioda.fetch_ioda_live at `now`: what IODA lists today, cut to what had happened by then."""
    def fetch(url):
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path.endswith("/outages/events"):
            frm = int(q["from"])
            rows = [{**e, "duration": min(int(e["duration"] or 0), now - int(e["start"]))} for e in events
                    if frm - LOOKBACK_S <= int(e["start"]) <= now and int(e["start"]) + int(e["duration"] or 0) >= frm]
            if seen is not None and len(rows) >= LIVE_LIMIT:
                seen["full_pages"] = seen.get("full_pages", 0) + 1
            return {"data": rows}
        cc = u.path.rsplit("/", 1)[1]
        if only and cc != only:
            raise Unread("another country")
        return {"data": [store.signals(cc, int(q["from"]), min(int(q["until"]), now))]}
    return fetch


def replay(store: Store, times: list[int], only: str | None = None, log=lambda s: None) -> tuple[list[dict], dict]:
    """(episodes, notes). An episode is one country's incident as the site would have published it, over all runs:
    {country, start, first_run, last_run, ind1_run, ind4_run, peak: {signal: %}, burst}. Two records of a country are one
    episode when their starts are within INCIDENT_START_S, the live code's own test."""
    events = store.events(times[0] - DAY, times[-1] + 1)
    eps: list[dict] = []
    notes: dict = {"runs": len(times), "events": len(events), "unread": {}, "full_pages": 0}
    carry = None
    for i, now in enumerate(times):
        out, stats = ioda.fetch_ioda_live(fetch=answers(store, events, now, only, notes), now=now, carry=carry)
        carry = json.loads(json.dumps(stats["carry"]))  # the site keeps it as JSON between runs
        for p in stats["problems"]:
            if not only or p["country"] == only:
                notes["unread"].setdefault(p["country"], set()).add(now)
        for o in out:
            if o["indicator_id"] not in ("BO-IND-1", "BO-IND-4") or (only and o["country"] != only):
                continue
            t0 = ioda._ts(o["start_time"])
            ep = next((e for e in reversed(eps) if e["country"] == o["country"]
                       and abs(e["start"] - t0) <= ioda.INCIDENT_START_S), None)
            if ep is None:
                ep = {"country": o["country"], "start": t0, "first_run": now, "ind1_run": None, "ind4_run": None,
                      "peak": {}, "burst": bool(o["burst"])}
                eps.append(ep)
            ep["last_run"] = now
            key = "ind1_run" if o["indicator_id"] == "BO-IND-1" else "ind4_run"
            ep[key] = ep[key] or now
            for ds, f in ioda.SIGNALS.items():
                if o[f] is not None:
                    ep["peak"][ds] = max(ep["peak"].get(ds, 0.0), o[f])
        if i % 60 == 0:
            log(f"run {i + 1} of {len(times)}, {len(eps)} episodes, {store.requests} requests")
    notes["unread"] = {cc: len(v) for cc, v in sorted(notes["unread"].items())}
    return eps, notes


# The reports ---------------------------------------------------------------------------------------------------------

def radar_events(rows: list[dict]) -> list[dict]:
    """The Radar outages of history/trends-days.jsonl, one for each id and country, by day."""
    out = {}
    for r in rows:
        if r.get("kind") == "country" and FIRST <= r["day"] < LAST:
            for o in r.get("radar_outages") or []:
                out[(o["id"], r["country"])] = {"id": o["id"], "country": r["country"], "day": r["day"],
                                                "type": o.get("type"), "cause": o.get("cause")}
    return sorted(out.values(), key=lambda e: (e["day"], e["id"]))


def anomaly_days(rows: list[dict]) -> list[tuple[str, int]]:
    return sorted({(r["country"], ts(r["day"])) for r in rows if r.get("kind") == "country" and r.get("radar_anomalies")})


def country_reports(posts: list[dict]) -> list[dict]:
    """NetBlocks' own first reports of a whole country's internet: labelled Confirmed, about connectivity, naming one
    country and no region, service or network. A country's later posts within SAME_REPORT_S are the same report."""
    out: list[dict] = []
    last: dict[str, int] = {}
    for p in sorted(posts, key=lambda p: p["posted_at"]):
        if not (p.get("type") == "Confirmed" and p.get("scope") == "connectivity" and len(p.get("countries") or []) == 1
                and not p.get("regions") and not p.get("platforms") and not p.get("asns")
                and p["posted_at"][:10] < LAST):
            continue
        cc, t = p["countries"][0], post_ts(p["posted_at"])
        if cc in last and t - last[cc] < SAME_REPORT_S:
            continue
        last[cc] = t
        out.append({"id": p["id"], "country": cc, "at": t, "causes": p.get("causes") or []})
    return out


def verdict(eps: list[dict], cc: str, lo: int, hi: int) -> str:
    """"outage" when an episode of cc that began in [lo, hi) met BO-IND-1, else "dip" for BO-IND-4, else "none"."""
    mine = [e for e in eps if e["country"] == cc and lo <= e["start"] < hi]
    return "outage" if any(e["ind1_run"] for e in mine) else "dip" if mine else "none"


def radar_window(day0: int) -> tuple[int, int]:
    return day0 - RADAR_BEFORE_S, day0 + RADAR_AFTER_S


def reported_by(ep: dict, radar: list[dict], anomalies: list[tuple[str, int]], posts: list[dict]) -> list[str]:
    """Which sources reported trouble in the episode's country at its start: any Radar outage, any verified Radar
    anomaly, any NetBlocks connectivity post, whole-country or not."""
    cc, s, out = ep["country"], ep["start"], []

    def near(day0):
        lo, hi = radar_window(day0)
        return lo <= s < hi
    if any(r["country"] == cc and near(ts(r["day"])) for r in radar):
        out.append("radar_outage")
    if any(c == cc and near(d) for c, d in anomalies):
        out.append("radar_anomaly")
    if any(cc in (p.get("countries") or []) and p.get("scope") == "connectivity"
           and s - POST_BEFORE_S <= post_ts(p["posted_at"]) <= s + POST_AFTER_S for p in posts):
        out.append("netblocks")
    return out


def wilson(k: int, n: int) -> tuple[float, float] | None:
    """The 95% Wilson interval of k in n, in percent."""
    if not n:
        return None
    z, p = 1.96, k / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    d = 1 + z * z / n
    return round(100 * (mid - half) / d, 1), round(100 * (mid + half) / d, 1)


def tally(rows: list[dict]) -> dict:
    judged = [r for r in rows if r["result"] != "unread"]
    n = {k: sum(r["result"] == k for r in rows) for k in ("outage", "dip", "none", "unread")}
    return {"reports": len(rows), **n, "recall_pct": round(100 * n["outage"] / len(judged), 1) if judged else None,
            "interval_pct": wilson(n["outage"], len(judged))}


def by_cause(rows: list[dict], causes) -> dict:
    names = sorted({c for r in rows for c in causes(r)})
    return {c: tally([r for r in rows if c in causes(r)]) for c in names}


def summarise(eps: list[dict], radar: list[dict], anomalies: list, posts: list[dict], cases: list[dict]) -> dict:
    """Every count of the document, from the episodes of the period and the replayed NetBlocks reports."""
    lo, hi = ts(FIRST), ts(LAST)
    inside = [e for e in eps if lo <= e["start"] < hi]
    for r in radar:
        r["result"] = verdict(eps, r["country"], *radar_window(ts(r["day"])))
    nation = [r for r in radar if r["type"] == "NATIONWIDE"]
    chance = []
    for r in nation:
        for d in SHIFTS:
            day0 = ts(r["day"]) + d * DAY
            if lo <= day0 < hi:
                chance.append({"result": verdict(eps, r["country"], *radar_window(day0))})
    flags = {}
    for name, rows in (("outage", [e for e in inside if e["ind1_run"]]), ("dip", [e for e in inside if not e["ind1_run"]])):
        for e in rows:
            e["reported_by"] = reported_by(e, radar, anomalies, posts)
        flags[name] = {"episodes": len(rows), "countries": len({e["country"] for e in rows}),
                       "per_week": round(len(rows) / ((hi - lo) / DAY / 7), 1),
                       "reported": sum(bool(e["reported_by"]) for e in rows),
                       "unreported": sum(not e["reported_by"] for e in rows),
                       "by_source": {s: sum(s in e["reported_by"] for e in rows)
                                     for s in ("radar_outage", "radar_anomaly", "netblocks")}}
    return {"radar": {"all": tally(radar), "nationwide": tally(nation), "chance": tally(chance),
                      "by_type": {t: tally([r for r in radar if r["type"] == t])
                                  for t in sorted({str(r["type"]) for r in radar})},
                      "by_cause": by_cause(radar, lambda r: [str(r["cause"])])},
            "netblocks": {"all": tally(cases), "without_us": tally([c for c in cases if c["country"] != "US"]),
                          "by_year": {y: tally([c for c in cases if _day(c["at"])[:4] == y])
                                      for y in sorted({_day(c["at"])[:4] for c in cases})},
                          "by_cause": by_cause(cases, lambda c: c["causes"] or ["none named"])},
            "flags": flags}


def _day(t: int) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")


def _jsonl(name: str) -> list[dict]:
    with open(ROOT / "history" / name, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def replay_case(store: Store, c: dict) -> str:
    """What the site would have shown for one NetBlocks report, from runs a day before it to a day after it."""
    times = run_times(c["at"] - POST_AFTER_S - 6 * H, c["at"] + DAY)
    try:
        eps, notes = replay(store, times, only=c["country"])
    except Unread:
        return "unread"
    got = verdict(eps, c["country"], c["at"] - POST_AFTER_S, c["at"] + POST_BEFORE_S)
    if got != "outage" and (notes["unread"] or not notes["events"]):
        return "unread"  # a part was missing, so a miss is not shown
    return got


def run(cache: Path, out: Path, get=None, pause: float = PAUSE_S, log=print) -> dict:
    store = Store(cache, get, pause)
    rows, posts = _jsonl("trends-days.jsonl"), _jsonl("netblocks-index.jsonl")
    radar, cases = radar_events(rows), country_reports(posts)
    eps, notes = replay(store, run_times(ts(FIRST) - WARM_DAYS * DAY, ts(LAST) + 2 * DAY), log=log)
    log(f"period done: {len(eps)} episodes, {store.requests} requests")
    for i, c in enumerate(cases):
        c["result"] = replay_case(store, c)
        store.mem.clear()  # the parts are on disk
        if i % 25 == 0:
            log(f"report {i + 1} of {len(cases)}, {store.requests} requests")
    doc = {"rule": "docs/outage-detector-evaluation.md", "method": "blackout-1.2", "first": FIRST, "last_excluded": LAST,
           "made": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "notes": notes,
           "steps": sorted(store.steps), "failed_parts": store.failed,
           "summary": summarise(eps, radar, anomaly_days(rows), posts, cases),
           "radar": radar, "netblocks": cases, "episodes": sorted(eps, key=lambda e: (e["start"], e["country"]))}
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return doc


# The tables ----------------------------------------------------------------------------------------------------------

def _row(name: str, t: dict) -> str:
    pct = "" if t["recall_pct"] is None else f"{t['recall_pct']:g}%"
    rng = "" if not t["interval_pct"] else f"{t['interval_pct'][0]:g} to {t['interval_pct'][1]:g}%"
    return f"| {name} | {t['reports']} | {t['outage']} | {t['dip']} | {t['none']} | {t['unread']} | {pct} | {rng} |"


HEAD = ["| {} | Reports | Shown as an outage | Shown only as a dip | Not shown | Not readable | Recall | 95% range |",
        "|---|---|---|---|---|---|---|---|"]


def report(doc: dict) -> str:
    s, out = doc["summary"], []

    def table(first, rows):
        out.extend([HEAD[0].format(first), HEAD[1], *[_row(k, v) for k, v in rows], ""])
    r, n = s["radar"], s["netblocks"]
    out += ["### Recall against Cloudflare Radar", ""]
    table("Radar outages", [("Nationwide", r["nationwide"]), ("The same countries 7 and 14 days away", r["chance"]),
                            *[(k.capitalize(), v) for k, v in r["by_type"].items() if k != "NATIONWIDE"]])
    out += ["### Radar outages by cause", ""]
    table("Cause Radar gives", [(k.replace("_", " ").capitalize(), v) for k, v in r["by_cause"].items()])
    out += ["### Recall against NetBlocks", ""]
    table("Whole-country reports", [("All", n["all"]), ("Without the United States", n["without_us"]),
                                    *n["by_year"].items()])
    out += ["### NetBlocks reports by cause", ""]
    table("Cause named in the post", [(k.capitalize(), v) for k, v in n["by_cause"].items()])
    out += ["### What the rule flagged", "",
            "| Shown as | Episodes | Countries | A week | Reported by a source | Not reported |", "|---|---|---|---|---|---|"]
    for k, name in (("outage", "Outage (BO-IND-1)"), ("dip", "Dip in one signal only (BO-IND-4)")):
        f = s["flags"][k]
        out.append(f"| {name} | {f['episodes']} | {f['countries']} | {f['per_week']:g} | {f['reported']} | {f['unreported']} |")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    sub.add_parser("report").add_argument("file", type=Path)
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.cache, a.out, log=lambda s: print(s, flush=True))
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(report(json.loads(a.file.read_text(encoding="utf-8"))), end="")


if __name__ == "__main__":
    main()
