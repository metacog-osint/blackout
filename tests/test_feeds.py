"""Subscribable feeds: the build writes Atom and JSON Feed files under site/feeds/ with the kit's builder, from the
same items as data/feed.geojson, check_all validates them, and the page links them."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "doctrine" / "kit" / "python"))

from blackout import feed  # noqa: E402
from tic_doctrine import feeds  # noqa: E402

_spec = importlib.util.spec_from_file_location("blackout_cli_feeds", ROOT / "tools" / "blackout.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


class Feeds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = Path(tempfile.mkdtemp())
        try:
            shutil.copytree(ROOT / "doctrine", tmp / "doctrine")
            shutil.copytree(ROOT / "site_src", tmp / "site_src")
            files = cli.build_site(tmp)
            cls.fc = json.loads(files["data/feed.geojson"])
            out = tmp / "site" / "feeds"
            cls.problems = feeds.check_dir(out)
            cls.check = cli.check_all(tmp)
            cls.index = json.loads((out / "index.json").read_text(encoding="utf-8"))
            cls.main = (out / "feed.xml").read_text(encoding="utf-8")
            (out / "feed.xml").write_text("<feed>", encoding="utf-8")
            cls.check_broken = cli.check_all(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_every_file_is_valid_and_listed(self):
        self.assertEqual(self.problems, [])
        self.assertEqual(self.check, [])
        paths = {f["path"] for f in self.index["feeds"]}
        for p in ("feeds/feed.xml", "feeds/feed.json", "feeds/anomalies.xml", "feeds/anomalies.json"):
            self.assertIn(p, paths)
        for kind in cli.FEED_KINDS:      # written even with no item of that kind
            self.assertIn(f"feeds/kind/{kind}.xml", paths)
            self.assertIn(f"feeds/kind/{kind}.json", paths)

    def test_check_all_catches_a_broken_feed(self):
        self.assertTrue(any(e.startswith("feeds: ") for e in self.check_broken), self.check_broken)

    def test_the_feeds_carry_the_items(self):
        n = {f["path"]: f["entries"] for f in self.index["feeds"]}
        items = self.fc["features"]
        self.assertGreater(len(items), 0)
        self.assertEqual(n["feeds/feed.xml"], min(len(items), feeds.LIMIT))
        flagged = [f for f in items if f["properties"].get("tier") in ("anomaly", "warning")]
        self.assertEqual(n["feeds/anomalies.xml"], min(len(flagged), feeds.LIMIT))
        self.assertIn(f"{feed.SITE}/feeds/feed.xml", self.main)

    def test_every_kind_the_builder_emits_has_a_known_feed(self):
        # The kinds named in blackout/feed.py's item ids, so a new kind cannot ship without its feed file.
        src = (ROOT / "blackout" / "feed.py").read_text(encoding="utf-8")
        emitted = set(re.findall(r'f"blackout:([a-z-]+):', src))
        self.assertTrue(emitted)
        self.assertEqual(emitted, set(cli.FEED_KINDS))

    def test_the_page_links_the_feeds(self):
        page = (ROOT / "site_src" / "index.html").read_text(encoding="utf-8")
        self.assertIn('type="application/atom+xml" title="Blackout: new items and level changes" '
                      'href="feeds/feed.xml"', page)
        self.assertIn('<p class="subscribe">Subscribe:', page)
        for href in ("feeds/feed.xml", "feeds/feed.json", "feeds/anomalies.xml", "feeds/kind/outage.xml",
                     "feeds/index.json"):
            self.assertIn(f'href="{href}"', page)
        for kind in re.findall(r'href="feeds/kind/([a-z-]+)\.xml"', page):
            self.assertIn(kind, cli.FEED_KINDS)


if __name__ == "__main__":
    unittest.main()
