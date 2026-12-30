"""The page's first screen: which sources it names as unread, the Zaporizhzhya plant's tile, and the lane record in the
published snapshot. Page functions run under node, cut from app.js by their names."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import feed, status_feeds  # noqa: E402  (blackout's package puts the vendored kit on the path)
from tic_doctrine import tips as doctrine_tips  # noqa: E402

_spec = importlib.util.spec_from_file_location("blackout_cli", ROOT / "tools" / "blackout.py")
blackout_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(blackout_cli)

APP = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
FIX = ROOT / "tests" / "fixtures"


def js(*spans: tuple[str, str], run: str) -> object:
    """The value `run` evaluates to, with the parts of app.js between each (start, end) pair in scope."""
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node not installed")
    code = "\n".join(APP[APP.index(a):APP.index(b, APP.index(a))] for a, b in spans)
    out = subprocess.run([node, "-e", f"{code}\nconsole.log(JSON.stringify({run}));"], capture_output=True, text=True,
                         check=True, encoding="utf-8").stdout
    return json.loads(out)


def live(*problems: dict, **extra) -> dict:
    return {"mode": "live", "generated_at": "2026-12-28T17:46:18Z",
            "radar": {"read": {"annotations": True, "anomalies": True}}, "censorship": [{"country": "IR"}],
            "collection": {"problems": list(problems)}, **extra}


ODIN = {"source": "odin:odin-county", "error": "HTTPError: HTTP Error 404: Not Found"}
NETBLOCKS = {"source": "netblocks:feed", "error": "HTTPError: HTTP Error 404: Not Found"}


class TestSourceNotes(unittest.TestCase):
    """The red notice is for IODA, OONI or Cloudflare Radar. Any other source is named beside the time stamp."""

    def notes(self, snap: dict) -> dict:
        return js(("const DATA_NOTES = [", "function renderBanner("), ("function unreadSources(", "function model("),
                  run=f"sourceNotes({json.dumps(snap)})")

    def test_odin_alone_raises_no_red_notice(self):
        self.assertEqual(self.notes(live(ODIN)), {"main": [], "other": ["ODIN (US power outages by county)"]})

    def test_each_other_source_is_named_once(self):
        got = self.notes(live(ODIN, NETBLOCKS, {**ODIN, "source": "odin:odin-state"}))
        self.assertEqual(got, {"main": [], "other": ["ODIN (US power outages by county)", "NetBlocks"]})

    def test_ioda_failing_whole_is_red_and_not_repeated_in_the_grey_line(self):
        got = self.notes(live({"source": "ioda", "error": "TimeoutError"}, ODIN))
        self.assertEqual(got, {"main": ["IODA"], "other": ["ODIN (US power outages by county)"]})

    def test_one_country_unread_at_ioda_is_a_partial_read(self):
        got = self.notes(live({"source": "ioda", "country": "TN", "datasource": "bgp", "error": "x"}))
        self.assertEqual(got, {"main": [], "other": ["IODA (country outages)"]})

    def test_radar_unread_is_red(self):
        got = self.notes(live({"source": "radar:annotations", "error": "x"}, {"source": "radar:anomalies", "error": "x"},
                              radar={"read": {"annotations": False, "anomalies": False}}))
        self.assertEqual(got, {"main": ["Cloudflare Radar"], "other": []})

    def test_a_data_note_names_no_source(self):
        got = self.notes(live({"source": "blackmarble:earthdata-token", "error": "the Earthdata token expires 20 Jan"}))
        self.assertEqual(got, {"main": [], "other": []})

    def test_every_collector_has_a_plain_name(self):
        names = js(("const SOURCE_NAMES = {", "const MAIN_SOURCES"), run="Object.keys(SOURCE_NAMES)")
        heads = {"ioda", "ioda-asn", "ioda-region", "ooni", "ooni-findings", "radar", "iaea", "stop", "odin", "blackmarble",
                 "eia", "faa", "bluesky", "gdelt", "netblocks", "satcom", "status", "tips", "citizenlab", "trends"}
        self.assertEqual(set(names), heads)
        self.assertEqual(heads, set(feed.NOT_A_LANE) | {h for h in heads if feed.problem_lanes({"source": h})})


# The IAEA record of 28 Dec 2026: the newest update (381) does not state the plant's off-site power, 378 does.
ZNPP = {"number": 381, "date": "2026-12-23", "state": "not_stated",
        "stated_in": {"number": 378, "date": "2026-12-05", "state": "none", "quotes": []}}


class TestPlantTile(unittest.TestCase):
    """The plant's state is words with the IAEA's date, never a count."""

    def plant(self, snap: dict) -> dict:
        return js(("function plantState(", "function powerLabel("),
                  run=f"((p) => p && {{ p, short: PLANT_SHORT[p.state], note: plantNote(p, String).join('') }})(plantState({json.dumps(snap)}))")

    def test_an_older_update_gives_the_state_and_the_newest_is_said_not_to(self):
        got = self.plant({"znpp": ZNPP})
        self.assertEqual(got["short"], "No off-site power")
        self.assertFalse(got["p"]["current"])
        self.assertEqual(got["note"], "IAEA Update 378 of 2026-12-05 states this. The newest, Update 381 of 2026-12-23, "
                                      "does not state it.")

    def test_the_newest_update_stating_it_is_current(self):
        got = self.plant({"znpp": {"number": 378, "date": "2026-12-05", "state": "none"}})
        self.assertTrue(got["p"]["current"])
        self.assertEqual(got["note"], "IAEA Update 378 of 2026-12-05 states this.")

    def test_an_unread_iaea_keeps_the_last_state_and_says_so(self):
        got = self.plant({"znpp": None, "znpp_last_good": ZNPP})
        self.assertFalse(got["p"]["current"])
        self.assertTrue(got["note"].endswith("does not state it. The IAEA was not read in this run."))

    def test_no_update_stating_it_is_not_read_as_calm(self):
        got = self.plant({"znpp": {"number": 381, "date": "2026-12-23", "state": "not_stated"}})
        self.assertEqual((got["short"], got["p"]["current"]), ("Not stated", False))
        self.assertIn("None of the IAEA updates read states it", got["note"])

    def test_nothing_ever_read_is_null(self):
        self.assertIsNone(self.plant({"znpp": None}))

    def test_the_power_label_names_only_what_was_read(self):
        got = js(("function powerLabel(", "function powerNote("),
                 run="[powerLabel({ eia: {}, odin: null, night: {} }), powerLabel({ eia: {}, odin: {}, night: {} }), powerLabel({})]")
        self.assertEqual(got, ["Power (US demand, city lights)", "Power (US demand, US outages, city lights)", "Power"])

    def test_the_power_figure_is_red_only_when_it_counts_something(self):
        tile = APP[APP.index('"#power", powerLabel(m)'):]
        self.assertTrue(tile[:tile.index("\n")].endswith("powerN > 0),"), tile[:120])
        css = (ROOT / "site_src" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".tile.say .n { display: block; }", css)  # a phone keeps the plant's date


class TestPublishedSnapshot(unittest.TestCase):
    """The snapshot on the site gives each lane's last success as of its own run."""

    def test_last_ok_and_failures_are_this_runs(self):
        old = "2026-12-28T13:46:00Z"
        snap = {**blackout_cli.build_snapshot(), "generated_at": "2026-12-28T17:46:18Z", "mode": "live",
                "collection": {"problems": [ODIN], "last_ok": {"ioda-gatech": old, "odin-ornl": "2026-12-11T17:45:51Z"},
                               "failures": {"ioda-gatech": 2, "odin-ornl": 184}}}
        health = feed.source_health(snap)
        col = blackout_cli.published_snapshot(snap, health)["collection"]
        self.assertEqual(col["last_ok"]["ioda-gatech"], snap["generated_at"])
        self.assertEqual(col["last_ok"]["odin-ornl"], "2026-12-11T17:45:51Z")
        self.assertEqual((col["failures"]["ioda-gatech"], col["failures"]["odin-ornl"]), (0, 185))
        self.assertEqual(col["problems"], [ODIN])
        # The working copy still holds the previous run's, so building twice counts the failure once.
        self.assertEqual(feed.source_health(snap)["odin-ornl"]["failures"], 185)

    def test_a_seed_snapshot_is_served_as_it_is(self):
        snap = blackout_cli.build_snapshot()
        self.assertIs(blackout_cli.published_snapshot({**snap, "collection": None}, {}).get("collection"), None)


class TestWakeTips(unittest.TestCase):
    """From Wake, Blackout takes AIS gaps and slow spells near a subsea line, and no ship counts."""

    def test_ship_counts_are_not_tips(self):
        header, items = doctrine_tips.load(str(FIX / "wake" / "feed_2026-12-30.geojson"))
        self.assertEqual({i["tier"] for i in items}, {"anomaly"})
        doc = json.loads((ROOT / "doctrine" / "interests.json").read_text(encoding="utf-8"))
        now = datetime(2026, 12, 30, 5, 55, tzinfo=timezone.utc)
        self.assertEqual([t["item_id"] for t in doctrine_tips.tips(items, doc, now)], ["wake:ais-gap:341432002:1798580771"])
        # A slow spell's title, as Wake words it (wake/feed.py ais_item).
        slow = {**items[0], "id": "wake:ais-slow:1", "title": "KALA 6 (cargo) under 1 kn for 70 min, 0.36 km from BCS North",
                "countries": ["LV"]}
        self.assertEqual(len(doctrine_tips.tips([slow], doc, now)), 1)

    def test_no_page_text_says_wake_is_not_live(self):
        page = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
        for text in (page, APP):
            self.assertNotRegex(text, r"(?i)wake is (not )?live|once wake is live")


class TestAkamaiNotices(unittest.TestCase):
    def test_a_notice_naming_a_cve_is_not_an_open_incident(self):
        rss = (FIX / "status" / "akamai_history_2026-12-30.rss").read_bytes()
        opened = [i["title"] for i in status_feeds.parse_statuspage_rss(rss)]
        self.assertEqual(len(opened), 2)
        self.assertTrue(opened[1].startswith("Microsoft IIS/ASP.NET Vulnerabilities (CVE-2026-142748"))
        self.assertEqual([i["title"] for i in status_feeds.parse_akamai_rss(rss)], ["Guardicore Service Update"])


if __name__ == "__main__":
    unittest.main()
