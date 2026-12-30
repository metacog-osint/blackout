"""The Overview's zeros: "nothing found" is kept apart from "not read" (the kit's docs/empty-results.md)."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from blackout import feed

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")
KIT_JS = ROOT / "doctrine" / "kit" / "js" / "tic-doctrine.js"
NOW = "2026-12-30T22:00:00Z"


def entry(state="fresh", last_ok="2026-12-30T21:21:30Z", checked="2026-12-30T21:21:30Z"):
    return {"state": state, "checked_at": checked, "last_ok": last_ok}


# ODIN's record on the live feed of 30 Dec 2026, 21:21 UTC: failing since 11 December.
ODIN_DOWN = entry("failing", "2026-12-11T17:45:51Z")


class TestEmptyStates(unittest.TestCase):
    def sort(self, health, now=NOW):
        """sortZeros from app.js under node, for a Power, a routing and a country outage figure that are all zero."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        part = APP[APP.index("const SOURCE = {"):APP.index("// The kit's sentence as nodes")]
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(KIT_JS, Path(tmp) / "kit.mjs")
            (Path(tmp) / "run.mjs").write_text(
                'import { emptyResult } from "./kit.mjs";\n'
                f"const S = {{ feed: {{ health: {json.dumps(health)} }} }};\n" + part +
                'const tiles = [{ k: "Power", what: "power losses", lanes: sources("eia-930", "odin-ornl", "nasa-black-marble") },\n'
                '  { k: "Routing", what: "leaks", lanes: sources("cloudflare-radar-bgp") },\n'
                '  { k: "Outages", what: "country outages", lanes: sources("ioda-gatech") }];\n'
                f"const got = sortZeros(tiles, {json.dumps(now)});\n"
                "console.log(JSON.stringify({ found: got.found.map((x) => x.t.k),\n"
                "  unread: got.unread.map((x) => [x.t.k, x.r.state, x.r.sentence]) }));\n", encoding="utf-8")
            out = subprocess.run([node, str(Path(tmp) / "run.mjs")], capture_output=True, text=True, check=True,
                                 encoding="utf-8")
        return json.loads(out.stdout)

    def test_a_zero_with_one_source_unread_is_not_nothing_found(self):
        health = {k: entry() for k in ("eia-930", "nasa-black-marble", "cloudflare-radar-bgp", "ioda-gatech")}
        got = self.sort({**health, "odin-ornl": ODIN_DOWN})
        self.assertEqual(got["found"], ["Routing", "Outages"])
        (name, state, sentence), = got["unread"]
        self.assertEqual((name, state), ("Power", "partly_read"))
        self.assertIn("no current data from ODIN (US outages) (last read 11 Dec 2026, 17:45 UTC)", sentence)
        self.assertIn("An empty list here does not mean that nothing happened.", sentence)

    def test_a_zero_whose_only_source_is_unread_has_no_current_data(self):
        got = self.sort({"ioda-gatech": entry("failing", None)})
        self.assertEqual(got["found"], [])
        self.assertEqual({k: s for k, s, _ in got["unread"]},
                         {"Power": "not_read", "Routing": "not_read", "Outages": "not_read"})

    def test_a_page_whose_build_stopped_finds_nothing(self):
        lanes = ("eia-930", "nasa-black-marble", "odin-ornl", "cloudflare-radar-bgp", "ioda-gatech")
        health = {k: entry() for k in lanes}
        self.assertEqual(len(self.sort(health)["found"]), 3)
        self.assertEqual(self.sort(health, "2027-01-02T21:22:00Z")["found"], [])

    def test_every_tab_count_names_the_sources_behind_it(self):
        calls = re.findall(r"  setCount\((.*?)\);\n", APP, re.S)
        self.assertEqual(len(calls), 6)
        for call in calls:
            self.assertIn("sources(", call)

    def test_every_source_the_page_names_is_a_health_lane(self):
        block = APP[APP.index("const SOURCE = {"):APP.index("const sources = ")]
        named = re.findall(r'"([a-z0-9-]+)": "', block)
        self.assertGreater(len(named), 20)
        self.assertEqual(set(named) - set(feed.LANES), set())
        self.assertEqual(set(feed.STATUS_LANES.values()) - set(named), set())
        tiles = APP[APP.index("  const all = ["):APP.index("// A tile with something in it")]
        for lane in re.findall(r'"([a-z0-9]+(?:-[a-z0-9]+)+)"', " ".join(re.findall(r"sources\(([^)]*)\)", tiles))):
            self.assertIn(lane, named)

    def test_the_build_publishes_the_kits_functions(self):
        self.assertIn('from "./tic-doctrine.js"', APP)
        self.assertIn('files["tic-doctrine.js"]', (ROOT / "tools" / "blackout.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
