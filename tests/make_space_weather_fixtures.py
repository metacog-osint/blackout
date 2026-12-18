"""Records the Noisefloor space weather files the page's context reads (blackout/space_weather.py), cut to what it uses.

  python tests/make_space_weather_fixtures.py

Every value is as published. current.json keeps the keys the reader uses; history.json keeps two storms (10 to 11 May
2024 and 10 October 2026) and the newest days; scales.json is whole. MANIFEST.json says where each file came from.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blackout import ioda, space_weather as sw  # noqa: E402

OUT = Path(__file__).parent / "fixtures" / "space_weather"
KEYS = ("contract", "generated", "valid_for_s", "scales", "advisories", "advisories_state", "advisories_meta", "effects")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    files = {}

    def save(name, doc, cut):
        (OUT / name).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8",
                                newline="\n")
        files[name] = {"url": f"{sw.BASE}/{name}", "cut": cut}
    doc = ioda._get_json(f"{sw.BASE}/current.json")
    cut = {k: doc[k] for k in KEYS if k in doc}
    cut["indices"] = {k: doc["indices"][k] for k in ("kp_3h", "r_3h", "s_3h")}
    cut["sources"] = [{k: s.get(k) for k in ("id", "publisher", "licence", "credit", "stale")} for s in doc["sources"]
                      if s["id"] in ("noaa-swpc", "icao-swx-advisories")]
    save("current.json", cut, "the keys the reader uses")
    doc = ioda._get_json(f"{sw.BASE}/history.json", 60)
    doc["days"] = [d for d in doc["days"] if d["day"] in ("2024-05-10", "2024-05-11", "2026-10-10") or d["day"] >= "2026-12-01"]
    save("history.json", doc, "two storms and the days from 1 Dec 2026")
    save("scales.json", ioda._get_json(f"{sw.BASE}/scales.json"), "whole")
    (OUT / "MANIFEST.json").write_text(json.dumps({
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "Noisefloor, The Intelligence Company", "credit": sw.CREDIT,
        "licence": "NOAA: US Government work, public domain. Kp: GFZ Potsdam, CC BY 4.0. Advisories: the ICAO centres named in each.",
        "files": files}, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
