"""Record IODA's real region responses for tests/fixtures/ioda_region_live.json (python tests/make_ioda_region_fixtures.py).

Runs blackout.ioda_region.fetch_region_live once against the live API with a small cap (12 lookups, 12 regions) and
keeps every response it read, keyed by request. From each signals reply only the series the lane reads (bgp,
ping-slash24) are kept, unchanged; IODA's loss and latency series are dropped to keep the file small."""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))

from blackout import ioda, ioda_region  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "ioda_region_live.json"


def key(url: str) -> str:
    """events | entity/<code> | signals/<code>: the request, without its times."""
    path, _, query = url[len(ioda.API) + 1:].partition("?")
    q = urllib.parse.parse_qs(query)
    if path.startswith("outages/events"):
        return "events"
    if path.startswith("entities/query"):
        return "entity/" + q["entityCode"][0]
    return "signals/" + path.rsplit("/", 1)[1]


def main() -> int:
    now = int(time.time()) // 300 * 300
    got: dict[str, dict] = {}
    real, _ = ioda.lane_fetch(300)

    def fetch(url):
        payload = real(url)
        k = key(url)
        if k.startswith("signals/"):
            data = payload.get("data")
            if isinstance(data, list) and data and isinstance(data[0], list):
                payload = {**payload, "data": [[s for s in data[0] if s.get("datasource") in ioda_region.SIGNALS]]}
        got[k] = payload
        return payload

    ioda_region.MAX_LOOKUPS, ioda_region.MAX_REGIONS = 12, 12
    recs, stats = ioda_region.fetch_region_live(fetch=fetch, now=now)
    OUT.write_text(json.dumps({
        "note": (f"Real IODA v2 responses recorded {time.strftime('%d %b %Y %H:%MZ', time.gmtime(now))} by "
                 "tests/make_ioda_region_fixtures.py: outages/events (entityType=region, last 24 h), entities/query for "
                 "the 12 highest-scoring recent regions, and signals/raw/region for the 12 measured (bgp and "
                 "ping-slash24 series only, unchanged)."),
        "now": now, "responses": got}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"records": [(r["region_name"], r["country"], r["drop_pct"]) for r in recs],
                      **{k: v for k, v in stats.items() if k != "problems"}, "problems": stats["problems"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
