"""Record the real IODA answers that trends.cut_long_probing reads, for tests/test_long_probing.py:

    python tests/make_long_probing_fixtures.py        (IODA only, no key)

Reads the events of the trends series at the current hour, leaves out bursts and data gaps as the site does, and then
runs the rule once with a recording fetcher. Each answer is saved gzipped and unedited as
tests/fixtures/long_probing/<country>-<n>.json.gz. events.json holds IODA's own rows for the events the rule reads, and
MANIFEST.json the address of every answer. Prints each event's earlier level, its daily medians and what the rule counts."""
import gzip
import json
import statistics
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))
from blackout import ioda, trends  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "long_probing"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    answers, files = {}, {}

    def radar_off(url):
        raise OSError("Radar is not needed here")

    # The whole IODA part of the site's own read, so bursts and data gaps are gone before the rule runs.
    kept, real = [], trends.cut_long_probing

    def catch(events, once, at, previous=None, **_):
        kept.append((events, at))
        return events, {}

    trends.cut_long_probing = catch
    try:
        trends.fetch(now, radar_fetch=radar_off)
    finally:
        trends.cut_long_probing = real
    events, at = kept[0]

    def recorder(url):
        body = ioda._slow_get(url)
        cc = urllib.parse.urlparse(url).path.rsplit("/", 1)[1]
        name = f"{cc}-{sum(1 for n in files if n.startswith(cc + '-')) + 1}.json.gz"
        (OUT / name).write_bytes(gzip.compress(json.dumps(body).encode("utf-8"), mtime=0))
        files[name] = url
        answers.setdefault(cc, []).append(body)
        return body

    cut, notes = trends.cut_long_probing(events, recorder, at, clock=lambda: 0.0)
    keys = {n["event"] for n in notes["ioda_long_events"]}
    rows = [ev for ev in events if ev.get("datasource") == "ping-slash24" and trends._event_key(ev) in keys]
    (OUT / "events.json").write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8", newline="\n")
    (OUT / "MANIFEST.json").write_text(json.dumps({
        "note": ("Real IODA answers read by blackout.trends.cut_long_probing, recorded by "
                 "tests/make_long_probing_fixtures.py; nothing edited. IODA: Georgia Tech, credited (no data licence "
                 "stated)."),
        "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "files": files,
    }, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(now, len(events), "events;", len(files), "answers;", notes["ioda_long_unread"], "unread")
    for n in notes["ioda_long_events"]:
        ev = next(e for e in rows if trends._event_key(e) == n["event"])
        start, end = int(ev["start"]), min(int(ev["start"]) + int(ev["duration"]), at)
        counted = next((e["duration"] for e in cut if trends._event_key(e) == n["event"] and e["datasource"] == "ping-slash24"), 0)
        print(f"\n{n['country']} event {trends._iso(start)} to {trends._iso(end)}: earlier level {n['baseline']}, last low day "
              f"{n['last_low_day']}, counted {counted / 3600:.1f} of {(end - start) / 3600:.1f} h")
        days = {}
        for body in answers.get(n["country"], []):
            for t, v in trends._points(body, "ping-slash24")[0]:
                days.setdefault(trends._day(t), []).append(v)
        for day, vs in sorted(days.items()):
            good = [v for v in vs if v is not None]
            med = statistics.median(good) if good else None
            low = "" if med is None or not n["baseline"] else f"{100 * (med / n['baseline'] - 1):+.1f}%"
            print(f"  {day} {med if med is not None else 'no data'} {low} ({len(good)} of {len(vs)} readings)")


if __name__ == "__main__":
    main()
