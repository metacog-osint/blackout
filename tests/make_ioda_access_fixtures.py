"""Record IODA's real responses for the national access networks (python tests/make_ioda_access_fixtures.py).

Runs blackout.asn_watch.fetch_asn_watch once against the live API on asn_watch.ACCESS_WATCHLIST and keeps every
response it read, keyed as tests/test_blackout.py's asn_fetch serves them: events/<asn> and signals/<asn>/<datasource>.
From each signals reply only the series the lane reads (bgp, ping-slash24) are kept, unchanged; IODA's darknet, loss
and latency series are dropped to keep the file small. Writes tests/fixtures/ioda_access_live.json."""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))

from blackout import asn_watch, ioda  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "ioda_access_live.json"


def main() -> int:
    now = int(time.time()) // 300 * 300
    got: dict[str, dict] = {}
    real, _ = ioda.lane_fetch(asn_watch.DEADLINE_S)

    def fetch(url):
        payload = real(url)
        path, _, query = url[len(ioda.API) + 1:].partition("?")
        if path.startswith("outages/events"):
            got["events/" + urllib.parse.parse_qs(query)["entityCode"][0]] = payload
            return payload
        asn = path.rsplit("/", 1)[1]
        data = payload.get("data")
        if isinstance(data, list) and data and isinstance(data[0], list):
            for s in data[0]:
                if s.get("datasource") in asn_watch.SIGNALS:
                    got[f"signals/{asn}/{s['datasource']}"] = {**payload, "data": [[s]]}
        return payload

    t0 = time.monotonic()
    recs, problems = asn_watch.fetch_asn_watch(asn_watch.ACCESS_WATCHLIST, fetch=fetch, now=now)
    took = round(time.monotonic() - t0, 1)
    OUT.write_text(json.dumps({
        "note": (f"Real IODA v2 responses recorded {time.strftime('%d %b %Y %H:%MZ', time.gmtime(now))} by "
                 "tests/make_ioda_access_fixtures.py for asn_watch.ACCESS_WATCHLIST: outages/events (entityType=asn, "
                 "last 24 h) and signals/raw/asn (bgp and ping-slash24 series only, unchanged), "
                 f"{len(asn_watch.ACCESS_WATCHLIST)} networks read in {took} s."),
        "now": now, "responses": got}, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"seconds": took, "records": len(recs), "problems": problems,
                      "hits": [(r["asn"], r["country"], r["drop_pct"], r["window_minutes"]) for r in recs
                               if r["indicator_id"]],
                      "low_count": [(r["asn"], r["low_count"]) for r in recs if r["low_count"]]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
