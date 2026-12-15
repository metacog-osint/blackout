"""Records the Noisefloor files the Satellite tab's context reads (blackout/noisefloor_context.py), cut to a few countries.

  python tests/make_noisefloor_fixtures.py

Every value is as published; regions and events that touch none of KEEP are dropped, and cell_countries.json keeps every
region of the KEEP countries so their covered share is the real one. MANIFEST.json says where each file came from and
its licence (Noisefloor's files derive from adsb.lol's archive, ODbL 1.0).
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blackout import ioda, noisefloor_context as nf  # noqa: E402

OUT = Path(__file__).parent / "fixtures" / "noisefloor"
KEEP = ("UA", "NG", "NZ", "DE", "BR")
DAYS = ("2026-02-04", "2026-12-12", "2026-12-13")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    files = {}

    def save(name, url, doc, cut):
        (OUT / name).write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8",
                                newline="\n")
        files[name] = {"url": url, "cut": cut}

    url = f"{nf.SITE}/data/cell_countries.json"
    doc = ioda._get_json(url)
    doc["cells"] = {c: v for c, v in doc["cells"].items() if set(v) & set(KEEP)}
    save("cell_countries.json", url, doc, f"regions with a sample point in {', '.join(KEEP)}")
    cells = doc["cells"]
    url = f"{nf.SITE}/data/gnss/days.json"
    save("days.json", url, [d for d in ioda._get_json(url) if d["day"] in DAYS], "the recorded days only")
    for day in DAYS:
        url = f"{nf.SITE}/data/events/{day}.json"
        doc = ioda._get_json(url)
        doc = {k: doc[k] for k in ("day", "licence", "baseline_days")} | {
            "anomalies": [a for a in doc["anomalies"] if set(a["cells"]) & set(cells)]}
        save(f"{day}.events.json", url, doc, "events with a kept region; bursts, SBAS and tests left out")
        url = f"{nf.RELEASES}/pnt-data-{day[:7]}/{day}.coverage.json"
        doc = ioda._get_json(url)
        doc["regions"] = [r for r in doc["regions"] if r[0] in cells]
        save(f"{day}.coverage.json", url, doc, "kept regions only; `thin` and `listed` still count every region")
    (OUT / "MANIFEST.json").write_text(json.dumps({
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "Noisefloor, The Intelligence Company", "licence": "ODbL 1.0; derived from adsb.lol",
        "credit": nf.CREDIT, "countries": KEEP, "files": files}, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
