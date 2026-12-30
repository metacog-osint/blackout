"""The dated reading in the served HTML, and the page's own counts beside it."""
from __future__ import annotations

import gzip
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from blackout import static_reading as sr  # noqa: E402

_spec = importlib.util.spec_from_file_location("blackout_cli_static", ROOT / "tools" / "blackout.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)
APP = (ROOT / "site_src" / "app.js").read_text(encoding="utf-8")


def node(code: str):
    exe = shutil.which("node")
    if not exe:
        raise unittest.SkipTest("node not installed")
    return json.loads(subprocess.run([exe, "-e", code], capture_output=True, text=True, check=True, encoding="utf-8").stdout)


def outage(cc: str, ind: str) -> dict:
    return {"properties": {"id": f"blackout:outage:{cc}:2026-12-28T00", "indicator_id": ind}}


class Reading(unittest.TestCase):
    SNAP = {"mode": "live", "generated_at": "2026-12-30T10:29:20Z", "collection": {"problems": []}}

    def test_the_outage_part_is_the_pages_own(self):
        js = APP[APP.index("function outageReading("):APP.index("// The sentence that follows the reading")]
        cases = [(0, 0), (1, 0), (15, 0), (2, 1), (15, 2), (3, 3), (1, 1)]
        got = node("const fmt = (v) => String(v);" + js + f"console.log(JSON.stringify({json.dumps(cases)}.map(([t, i]) => "
                   "{ const r = outageReading(t, i); return r && r.map((x) => typeof x === 'string' ? x : x.b).join(''); })))")
        self.assertEqual(got, [sr.outage_words(t, i) for t, i in cases])

    def test_a_run_is_dated_and_counted(self):
        feed_doc = {"features": [outage("ls", "BO-IND-1"), outage("pf", "BO-IND-4")]}
        snap = {**self.SNAP, "censorship": [{"anomaly_rate": 0.4, "measurement_count": 900}, {"anomaly_rate": 0.4, "measurement_count": 9}],
                "provider_incidents": [{"long_running": True}, {"long_running": False}]}
        self.assertEqual(sr.reading(snap, feed_doc),
                         "At 10:29 UTC on 30 Dec 2026: 1 outage met the outage rule, and 1 single-signal dip did not, measured by "
                         "IODA; 1 country at or above 15% in OONI’s censorship measurements; 1 provider incident open on the "
                         "providers’ own status pages.")

    def test_an_unread_source_is_unknown_and_not_zero(self):
        snap = {**self.SNAP, "collection": {"problems": [{"source": "ioda", "error": "x"}, {"source": "ooni", "error": "x"}]}}
        text = sr.reading(snap, {"features": []})
        self.assertIn("country outages are unknown, not zero", text)
        self.assertIn("censorship is unknown, not zero", text)
        snap["collection"]["problems"] = [{"source": "ioda", "country": "VE", "error": "x"}]  # one country, not the source
        self.assertNotIn("unknown", sr.reading(snap, {"features": []}))


class Record(unittest.TestCase):
    def test_the_log_counts_each_outage_once_and_names_the_burst(self):
        text = sr.record(ROOT / "history" / "log")
        self.assertRegex(text, r"^Since 18 Nov 2026, \d+ country outages have met the outage rule\. 7 of them began in a half hour")

    def test_a_shutdown_or_corridor_item_changes_the_sentence(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertIsNone(sr.record(tmp))
        rows = [{"id": "blackout:outage:ls:2027-01-01T00", "item": {"properties": {"indicator_id": "BO-IND-1", "hypothesis_id": "BO-H-1A",
                                                                                "direction": "supports"}}},
                {"id": "blackout:corridor:red-sea:2027-01-01", "item": {"properties": {}}}]
        with gzip.open(tmp / "01.jsonl.gz", "wt", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(sr.record(tmp), "Since 18 Nov 2026, 1 country outage has met the outage rule. 1 outage supported a "
                                         "shutdown, and 1 cable-corridor judgment has been published.")


class Page(unittest.TestCase):
    PAGE = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")

    def test_the_served_page_has_the_reading_and_a_seed_build_says_it_is_test_data(self):
        page = sr.fill(self.PAGE, Reading.SNAP, {"features": []}, ROOT / "history" / "log")
        self.assertIn('id="reading" aria-live="polite">At 10:29 UTC on 30 Dec 2026: no outage', page)
        self.assertIn('id="record">Since 18 Nov 2026', page)
        seed = sr.fill(self.PAGE, {"mode": "seed"}, {"features": []}, ROOT / "history" / "log")
        self.assertIn("made-up test data", seed)
        self.assertNotIn("Since 18 Nov 2026", seed)
        with self.assertRaises(ValueError):
            sr.fill("<html></html>", {"mode": "seed"}, {}, ROOT)

    def test_the_outages_tab_says_what_it_counts(self):
        js = APP[APP.index("function outageCount("):APP.index("function setCount(")]
        got = node("const outageSplit = (o) => ({ count: o.length }), telescope = () => null; const fmt = String;"
                   "const plural = (n, one, many) => `${fmt(n)} ${n === 1 ? one : many || one + 's'}`;" + js +
                   "const m = (a, b, c, d) => outageCount({ outages: Array(a), annotations: Array(b), anomalies: Array(c), accessDrops: Array(d) });"
                   "console.log(JSON.stringify([m(1, 2, 1, 1), m(0, 0, 0, 0)]))")
        self.assertEqual(got[0], {"total": 5, "text": "This tab lists 5 items: 1 country outage or dip from IODA, 2 outages and 1 traffic "
                                                      "anomaly from Cloudflare Radar, and 1 drop on national access networks."})
        self.assertEqual(got[1], {"total": 0, "text": ""})


if __name__ == "__main__":
    unittest.main()
