"""Offline, now and then: rewrite blackout/ioda_region_countries.json, the region code -> country table.

    python tools/ioda_region_refresh.py

Reads /v2/entities/query?entityType=region once (every region IODA lists) and keeps each region's `attrs.country_code`.
A region's country does not change, so the region lane (`blackout/ioda_region.py`) reads this file and looks up live only
a code missing from it. Regions IODA files under an unknown country ("??") are left out, so they are still looked up.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from blackout import ioda, ioda_region  # noqa: E402


def main() -> int:
    url = f"{ioda.API}/entities/query?entityType=region&limit=100000"
    req = urllib.request.Request(url, headers={"User-Agent": ioda.USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=240) as r:
        data = json.loads(r.read(50_000_000).decode("utf-8")).get("data")
    if not isinstance(data, list) or len(data) < 1000:
        print("refresh: IODA listed too few regions; the file is unchanged", file=sys.stderr)
        return 1
    regions = {}
    for row in data:
        cc = str(((row.get("attrs") or {}).get("country_code")) or "").upper()
        if str(row.get("code") or "").isdigit() and len(cc) == 2 and cc.isalpha():
            regions[str(row["code"])] = cc
    doc = {"source": "IODA /v2/entities/query?entityType=region (CAIDA/Georgia Tech), attrs.country_code",
           "read_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "count": len(regions),
           "regions": dict(sorted(regions.items(), key=lambda kv: int(kv[0])))}
    ioda_region.COUNTRIES_FILE.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n",
                                         encoding="utf-8", newline="\n")
    print(f"wrote {ioda_region.COUNTRIES_FILE.name}: {len(regions)} of {len(data)} regions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
