"""How often do country drops and satellite provider reports fall in strong geomagnetic storms, against chance?

The rule, fixed before the count, and the result: docs/space-weather-base-rate.md. Offline only; no run uses it.

    python tools/swx_base_rate.py fetch --cache DIR    # IODA's country events by month, Kp, Viasat's status history
    python tools/swx_base_rate.py report --cache DIR   # the counts, as JSON

IODA took 40-70 s a month in Dec 2026, so `fetch` runs about 30 minutes; a month already in DIR is not read again.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))

from blackout import ioda, status_feeds, trends  # noqa: E402

KP_URL = "https://noisefloor.theintelligence.company/data/swx/history.json"
VIASAT_URL = "https://status.mss.viasat.com/history.rss"
FIRST, LAST = datetime(2022, 3, 1, tzinfo=timezone.utc), datetime(2026, 12, 16, tzinfo=timezone.utc)  # LAST not included
H = 3600
DAY = 24 * H
WINDOW = 3 * H
G1, G3, G4 = 4.67, 6.67, 7.67
STORM_GAP = DAY
SHIFTS = tuple(s * d for d in (7, 14, 21, 28) for s in (-1, 1))
MIN_CONTROLS = 2
MIN_DROP_S = 1800
DRAWS = 20_000
POLE = (80.8, -72.8)  # the centred dipole's north pole, about 2025
HIGH_LAT = 50.0


def months() -> list[datetime]:
    out, t = [], FIRST
    while t < LAST:
        out.append(t)
        t = (t + timedelta(days=32)).replace(day=1)
    return out


def fetch(cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "kp.json").write_text(json.dumps(ioda._get_json(KP_URL, 60)), encoding="utf-8")
    (cache / "viasat.rss").write_bytes(status_feeds._get(VIASAT_URL))

    def one(t0: datetime):
        path = cache / f"ioda-{t0:%Y-%m}.json"
        if path.exists():
            return
        t1 = min((t0 + timedelta(days=32)).replace(day=1), LAST)
        rows: list[dict] = []
        a = t0
        while a < t1:  # half a month a call, so no answer nears the limit
            b = min(a + timedelta(days=16), t1)
            url = (f"{ioda.API}/outages/events?entityType=country&from={int(a.timestamp())}&until={int(b.timestamp())}"
                   f"&limit={trends.IODA_LIMIT}")
            for attempt in range(6):
                try:
                    got = ioda._get_json(url, 120).get("data") or []
                    break
                except Exception as exc:  # noqa: BLE001 - retried, then raised
                    print(f"{t0:%Y-%m} try {attempt + 1}: {exc}", file=sys.stderr, flush=True)
                    if attempt == 5:
                        raise
                    time.sleep(20 * (attempt + 1))
            if len(got) >= trends.IODA_LIMIT:
                raise ValueError(f"{t0:%Y-%m}: a full page, so the answer may be cut short")
            rows += [{k: e.get(k) for k in ("location", "start", "duration", "datasource", "score")} for e in got]
            a = b
        path.write_text(json.dumps(rows), encoding="utf-8")
        print(f"{t0:%Y-%m}: {len(rows)} events", file=sys.stderr, flush=True)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(one, months()))


def kp_windows(doc: dict) -> dict[int, float]:
    out = {}
    for r in doc["days"]:
        t = int(datetime.fromisoformat(r["day"] + "T00:00:00+00:00").timestamp())
        for i, k in enumerate(r["kp"]):
            if k is not None:
                out[t + i * WINDOW] = k
    return out


def storms(kp: dict[int, float], floor: float = G3) -> list[list[int]]:
    out: list[list[int]] = []
    for t in sorted(t for t, k in kp.items() if k >= floor and FIRST.timestamp() <= t < LAST.timestamp()):
        if out and t - out[-1][-1] <= STORM_GAP:
            out[-1].append(t)
        else:
            out.append([t])
    return out


def controls(storm: list[int], kp: dict[int, float]) -> list[list[int]]:
    out = []
    for d in SHIFTS:
        ws = [t + d * DAY for t in storm]
        if ws[0] >= FIRST.timestamp() and ws[-1] + WINDOW <= LAST.timestamp() and all(
                kp.get(t) is not None and kp[t] < G1 for t in ws):
            out.append(ws)
    return out


def drops(events: list[dict], bursts_out: bool = True) -> list[tuple[int, int, str]]:
    """(start, end, country) for each merged BGP or active-probing drop of MIN_DROP_S or more."""
    bursts = trends.ioda_bursts(events) if bursts_out else {}
    per: dict[str, set] = {}
    for e in events:
        loc = str(e.get("location") or "")
        if e.get("datasource") not in trends.HOURS_SIGNALS or not loc.startswith("country/"):
            continue
        s = int(e["start"])
        if (s // trends.BURST_BIN_S * trends.BURST_BIN_S, e["datasource"]) in bursts:
            continue
        per.setdefault(loc.split("/", 1)[1].upper(), set()).add((s, s + int(e.get("duration") or 0)))
    return sorted((int(s), int(e), cc) for cc, spans in per.items() for s, e in trends._merge(list(spans))
                  if e - s >= MIN_DROP_S)


def geomagnetic_lat(lat: float, lon: float) -> float:
    a, b, p = math.radians(lat), math.radians(lon), (math.radians(POLE[0]), math.radians(POLE[1]))
    return math.degrees(math.asin(math.sin(a) * math.sin(p[0]) + math.cos(a) * math.cos(p[0]) * math.cos(b - p[1])))


def _centre(rings: list) -> tuple[float, float]:
    """(lat, lon) of the outlines' area centroid, on a cylindrical equal-area plane."""
    area = x = y = 0.0
    for ring in rings:
        pts = [(p[0], math.sin(math.radians(p[1]))) for p in ring]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
            c = x0 * y1 - x1 * y0
            area, x, y = area + c, x + (x0 + x1) * c, y + (y0 + y1) * c
    return math.degrees(math.asin(max(-1, min(1, y / (3 * area))))), x / (3 * area)


def high_latitude() -> set[str]:
    doc = json.loads((ROOT / "doctrine" / "kit" / "geo" / "countries.json").read_text(encoding="utf-8"))
    return {c["cc"] for c in doc["countries"] if abs(geomagnetic_lat(*_centre(c["rings"]))) >= HIGH_LAT}


def count(ds: list[tuple[int, int, str]], windows: list[int], overlap: bool = False) -> int:
    ws = set(windows)
    if not overlap:
        return sum(1 for s, _e, _c in ds if s // WINDOW * WINDOW in ws)
    return sum(1 for s, e, _c in ds if any(s < w + WINDOW and e > w for w in ws))


def test(ds, storm_list, kp, overlap=False, seed=1045) -> dict:
    used, skipped = [], 0
    for st in storm_list:
        cs = controls(st, kp)
        if len(cs) < MIN_CONTROLS:
            skipped += 1
            continue
        used.append((count(ds, st, overlap), [count(ds, c, overlap) for c in cs], st))
    observed = sum(u[0] for u in used)
    expected = sum(sum(c) / len(c) for _o, c, _s in used)
    rng = random.Random(seed)
    far = abs(observed - expected)
    sims = sorted(sum(rng.choice([o, *c]) for o, c, _s in used) for _ in range(DRAWS))
    p = sum(1 for x in sims if abs(x - expected) >= far - 1e-9) / DRAWS
    return {"storms": len(used), "storms_left_out": skipped, "windows": sum(len(u[2]) for u in used),
            "observed": observed, "expected": round(expected, 1), "ratio": round(observed / expected, 2) if expected else None,
            "chance_95": [sims[int(0.025 * DRAWS)], sims[int(0.975 * DRAWS)]], "p": round(p, 4),
            "storms_with_a_drop": sum(1 for u in used if u[0]),
            "largest": sorted(((u[0], round(sum(u[1]) / len(u[1]), 1), datetime.fromtimestamp(u[2][0], timezone.utc).strftime("%Y-%m-%dT%HZ"))
                               for u in used), reverse=True)[:5]}


def report(cache: Path) -> dict:
    kp = kp_windows(json.loads((cache / "kp.json").read_text(encoding="utf-8")))
    events = [e for t in months() for e in json.loads((cache / f"ioda-{t:%Y-%m}.json").read_text(encoding="utf-8"))]
    seen, uniq = set(), []
    for e in events:  # an event that runs over a call's edge is in both answers
        k = (e["location"], e["datasource"], e["start"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    high = high_latitude()
    clean, raw = drops(uniq), drops(uniq, bursts_out=False)
    g3, g4 = storms(kp), storms(kp, G4)

    def hi(ds):
        return [d for d in ds if d[2] in high]
    seen_days = {t // DAY for t in kp if FIRST.timestamp() <= t < LAST.timestamp()}
    out = {"drops": len(clean), "drops_with_bursts": len(raw), "drops_high_latitude": len(hi(clean)), "high_latitude": sorted(high),
           "storms": len(g3), "storm_days": len({t // DAY for s in g3 for t in s}), "days": len(seen_days),
           "primary_all": test(clean, g3, kp), "primary_high_latitude": test(hi(clean), g3, kp),
           "bursts_in_all": test(raw, g3, kp), "bursts_in_high_latitude": test(hi(raw), g3, kp),
           "g4_all": test(clean, g4, kp), "g4_high_latitude": test(hi(clean), g4, kp),
           "overlap_all": test(clean, g3, kp, overlap=True), "overlap_high_latitude": test(hi(clean), g3, kp, overlap=True)}
    body = (cache / "viasat.rss").read_bytes()
    inc = [i for i, _end in status_feeds._sp_rss_incidents(body, (), True)] + status_feeds.parse_statuspage_rss(body)
    starts = sorted(int(status_feeds._parse_time(i["started_at"]).timestamp()) for i in inc if i.get("started_at"))
    if starts:
        span = [t for t in kp if starts[0] // WINDOW * WINDOW <= t]
        share = sum(1 for t in span if kp[t] >= G3) / len(span)
        out["viasat"] = {"incidents": len(starts), "from": status_feeds._utc(datetime.fromtimestamp(starts[0], timezone.utc)),
                         "g3_share_pct": round(100 * share, 2), "expected": round(share * len(starts), 2),
                         "in_g3": sum(1 for s in starts if kp.get(s // WINDOW * WINDOW, 0) >= G3)}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("fetch", "report"))
    ap.add_argument("--cache", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.command == "fetch":
        fetch(a.cache)
    else:
        print(json.dumps(report(a.cache), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
