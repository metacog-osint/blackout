"""The rule for long active-probing events in the daily series (trends.cut_long_probing), replayed on IODA's own answers
for five events of autumn 2026 (tests/fixtures/long_probing, recorded by tests/make_long_probing_fixtures.py)."""
from __future__ import annotations

import gzip
import json
import sys
import unittest
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import trends  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "long_probing"
MANIFEST = json.loads((FX / "MANIFEST.json").read_text(encoding="utf-8"))
EVENTS = json.loads((FX / "events.json").read_text(encoding="utf-8"))
NOW = trends._epoch(MANIFEST["now"])
STEP = 600
RECORDED = {url: json.loads(gzip.decompress((FX / name).read_bytes())) for name, url in MANIFEST["files"].items()}
OLDER = {url: json.loads(gzip.decompress((FX / name).read_bytes()))   # for the events of tests/fixtures/trends
         for name, url in MANIFEST["older"]["files"].items()}
POINTS: dict[str, dict[int, float | None]] = {}
for _url, _body in {**OLDER, **RECORDED}.items():
    POINTS.setdefault(_url.split("/country/")[1][:2], {}).update(dict(trends._points(_body, "ping-slash24")[0]))


def recorded_signal(url: str) -> dict:
    """IODA's recorded readings between the two times an address asks for. OSError when they were not recorded."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    lo, hi, cc = int(q["from"][0]), int(q["until"][0]), url.split("/country/")[1][:2]
    ts = [t for t in sorted(POINTS.get(cc, {})) if lo <= t < hi]
    if q["datasource"] != ["ping-slash24"] or len(ts) < (hi - lo) // STEP - 1:
        raise OSError("not recorded")
    return {"data": [[{"datasource": "ping-slash24", "from": ts[0], "step": STEP, "values": [POINTS[cc][t] for t in ts]}]]}


def at(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())


def events_at(now: int) -> list[dict]:
    """The five events as IODA lists them at `now`: one still open ends there."""
    return [{**e, "duration": min(e["duration"], now - e["start"])} for e in EVENTS if e["start"] < now]


def cut(now=NOW, previous=None, fetch=None):
    """(hours counted by country, notes by country, unread, addresses asked)."""
    asked = []

    def recorded(url):
        asked.append(url)
        return recorded_signal(url)

    kept, notes = trends.cut_long_probing(events_at(now), fetch or recorded, now, previous, clock=lambda: 0.0)
    return ({e["location"][-2:]: round(e["duration"] / 3600, 1) for e in kept},
            {n["country"]: n for n in notes["ioda_long_events"]}, notes["ioda_long_unread"], asked)


def down(url):
    raise OSError("ioda down")


class LongProbing(unittest.TestCase):
    def test_an_event_counts_through_its_last_low_day(self):
        hours, notes, unread, asked = cut()
        # Guam fell on 17 Oct and was back by the 20th. North Macedonia's signal was 25% down on 26 Nov. French
        # Polynesia's power cut of 3 Dec lowered it for one hour. Paraguay and Tunisia were low until IODA's own end.
        self.assertEqual(hours, {"GU": 54.8, "MK": 20.2, "PF": 3.5, "PY": 75.2, "TN": 336.0})
        self.assertEqual({cc: n["last_low_day"] for cc, n in notes.items()},
                         {"GU": "2026-10-19", "MK": "2026-11-26", "PF": "2026-12-03", "PY": "2026-12-12",
                          "TN": "2026-12-22"})
        self.assertEqual({cc: n["name"] for cc, n in notes.items() if n["counted_to"]},
                         {"GU": "Guam", "MK": "North Macedonia", "PF": "French Polynesia"})
        self.assertEqual(unread, 0)
        self.assertEqual(set(asked), set(RECORDED))   # the addresses the recorder read, none over 27 days

    def test_the_older_events(self):
        # Cape Verde's event of 21 Sep lasted 26 days, and no daily median was more than 12% under the earlier level.
        # Tunisia's event of 29 Sep was low to its end.
        rows = [e for e in json.loads(gzip.decompress((ROOT / MANIFEST["older"]["events"]).read_bytes()))["data"]
                if e["datasource"] == "ping-slash24" and e["location"] in ("country/CV", "country/TN")]
        now = trends._epoch(MANIFEST["older"]["now"])
        kept, notes = trends.cut_long_probing(rows, OLDER.__getitem__, now, clock=lambda: 0.0)
        self.assertEqual([(n["country"], n["last_low_day"]) for n in notes["ioda_long_events"]],
                         [("CV", None), ("TN", "2026-10-13")])
        self.assertEqual([(e["location"], e["duration"]) for e in kept if e["duration"] >= trends.LONG_PROBING_S],
                         [("country/TN", 14 * 86400)])

    def test_the_next_run_reads_only_the_days_since(self):
        then = at("2026-12-20 06:00")
        _, notes, _, _ = cut(then)
        previous = json.loads(json.dumps({"notes": {"ioda_long_events": list(notes.values())}}))
        hours, later, unread, asked = cut(NOW, previous)
        self.assertEqual((hours, later, unread), cut()[:3])
        self.assertEqual(sorted(u.split("/country/")[1][:2] for u in asked), ["MK", "PF", "TN"])   # GU and PY had ended
        self.assertTrue(all(f"from={at('2026-12-20 00:00')}&" in u for u in asked), asked)

    def test_an_event_that_is_still_low_counts_up_to_now(self):
        now = at("2026-12-15 06:00")
        hours, notes, _, _ = cut(now)
        self.assertEqual(hours["TN"], round((now - at("2026-12-08 23:20")) / 3600, 1))
        self.assertIsNone(notes["TN"]["counted_to"])

    def test_an_event_is_cut_only_once_a_reading_shows_the_signal_back(self):
        # IODA had no active-probing data anywhere from 26 Nov 12:00Z to 30 Nov 04:10Z. North Macedonia was 25% down
        # when it stopped and 15% down when it returned.
        now = at("2026-11-29 12:00")
        hours, notes, _, _ = cut(now)
        self.assertEqual((hours["MK"], notes["MK"]["counted_to"]), (80.2, None))
        previous = {"notes": {"ioda_long_events": list(notes.values())}}
        hours, notes, _, _ = cut(at("2026-11-30 12:00"), previous)
        self.assertEqual((hours["MK"], notes["MK"]["counted_to"]), (20.2, "2026-11-27T00:00:00Z"))

    def test_an_unread_signal_never_ends_an_outage(self):
        now = at("2026-12-15 06:00")
        full = {e["location"][-2:]: round(e["duration"] / 3600, 1) for e in events_at(now)}
        self.assertEqual(cut(now, fetch=down)[::2], (full, 5))            # nothing known: every event counts in full
        previous = {"notes": {"ioda_long_events": list(cut(at("2026-12-14 06:00"))[1].values())}}
        hours, notes, unread, _ = cut(now, previous, down)
        self.assertEqual(hours, {**full, "GU": 54.8, "MK": 20.2, "PF": 3.5})   # back when last read: stays cut
        self.assertEqual((unread, len(notes)), (3, 5))                         # GU and PY had ended and need no reading

    def test_no_day_is_archived_while_a_long_event_is_unread(self):
        def doc(unread):
            return {"format": trends.FORMAT, "mode": "live", "first_day": "2026-12-01", "generated_at": MANIFEST["now"],
                    "read": {"ioda": True, "radar_outages": True, "radar_anomalies": True, "netblocks": True},
                    "notes": {"ioda_long_unread": unread}, "countries": {}}
        now = datetime.fromtimestamp(NOW, tz=timezone.utc)
        self.assertEqual(trends.settled_rows(doc(1), now), [])
        self.assertEqual(len(trends.settled_rows(doc(0), now)), 26)

    def test_an_event_without_a_low_reading_is_left_out_and_a_thin_signal_counts_in_full(self):
        mk = next(e for e in EVENTS if e["location"] == "country/MK")
        flat = {t: 1350.0 for t in POINTS["MK"]}
        for values, hours in ((flat, None), ({t: 9.0 for t in flat}, round(mk["duration"] / 3600, 1))):
            def fetch(url, values=values):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
                ts = [t for t in sorted(values) if int(q["from"][0]) <= t < int(q["until"][0])]
                return {"data": [[{"datasource": "ping-slash24", "from": ts[0], "step": STEP,
                                   "values": [values[t] for t in ts]}]]}
            kept, notes = trends.cut_long_probing([mk], fetch, NOW, clock=lambda: 0.0)
            self.assertEqual([round(e["duration"] / 3600, 1) for e in kept], [hours] if hours else [])
            self.assertIsNone(notes["ioda_long_events"][0]["last_low_day"])

    def test_the_daily_hours_stop_with_the_signal(self):
        kept, _ = trends.cut_long_probing(events_at(NOW), RECORDED.__getitem__, NOW, clock=lambda: 0.0)
        days = trends.ioda_daily(kept, at("2026-10-31 00:00"), NOW)
        self.assertNotIn("GU", days)
        self.assertEqual({d: r["hours"] for d, r in days["PF"].items()}, {"2026-12-03": 3.5})
        self.assertEqual({d: r["hours"] for d, r in days["MK"].items()}, {"2026-11-26": 20.17})

    def test_the_method_states_the_rule(self):
        for name in ("site_src/index.html", "doctrine/method.md"):
            text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            self.assertIn("counts only through the last UTC day on which the signal's median was 20% or more under its "
                          "median of the 14 days before the event, once a later reading shows the signal back.", text, name)
        self.assertIn("counts only through the last day", trends.build(None, None, None, datetime.now(timezone.utc))["method"])


if __name__ == "__main__":
    unittest.main()
