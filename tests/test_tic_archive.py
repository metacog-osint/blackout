"""Tests for tools/tic_archive.py (the private archive uploader). Runs against a local DirStore, never GitHub."""
import gzip
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
for cand in (HERE, HERE.parent / "tools", HERE.parent):
    if (cand / "tic_archive.py").exists():
        sys.path.insert(0, str(cand))
        break
import tic_archive as ta  # noqa: E402

T0 = datetime(2026, 11, 19, 6, 0, 0, tzinfo=timezone.utc)


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.src = root / "src"
        self.src.mkdir()
        self.store = ta.DirStore(root / "store")
        self.arch = ta.Archive(self.store, "testprog", "raw")

    def tearDown(self):
        self.td.cleanup()

    def write(self, rel, data):
        p = self.src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
        return p

    def put(self, now=T0, **kw):
        return self.arch.put(self.src, now=now, **kw)

    def restored(self, snapshot=None):
        dest = Path(self.td.name) / f"restore-{len(os.listdir(self.td.name))}"
        self.arch.restore(dest, snapshot)
        return {p.relative_to(dest).as_posix(): p.read_bytes() for p in dest.rglob("*") if p.is_file()}


class PutTests(Base):
    def test_first_put_uploads_tar_and_index_to_month_release(self):
        self.write("a/1.json", "one")
        self.write("b/2.xml", "two")
        r = self.put()
        self.assertEqual(r["status"], "uploaded")
        self.assertEqual(r["tag"], "testprog-raw-2026-11")
        names = sorted(self.store.assets("testprog-raw-2026-11"))
        self.assertEqual(len(names), 2)
        self.assertTrue(all(n.startswith("20261119T060000Z-") for n in names))
        self.assertEqual(sorted(n.split(".", 1)[1] for n in names), ["files.json", "tar.gz"])
        self.assertEqual(self.restored(), {"a/1.json": b"one", "b/2.xml": b"two"})

    def test_unchanged_snapshot_uploads_nothing(self):
        self.write("a.txt", "x")
        self.put()
        r = self.put(now=T0 + timedelta(hours=6))
        self.assertEqual(r["status"], "unchanged")
        self.assertEqual(len(self.store.assets("testprog-raw-2026-11")), 2)

    def test_second_put_uploads_only_new_content_and_index_lists_all(self):
        self.write("a.txt", "x")
        self.put()
        self.write("b.txt", "y")
        r = self.put(now=T0 + timedelta(hours=6))
        self.assertEqual(r["doc"]["new_files"], 1)
        self.assertEqual(r["doc"]["file_count"], 2)
        tar = [n for n in r["assets"] if n.endswith(".tar.gz")][0]
        with tarfile.open(self.store.root / r["tag"] / tar) as t:
            self.assertEqual(len(t.getmembers()), 1)
        self.assertEqual(self.restored(), {"a.txt": b"x", "b.txt": b"y"})

    def test_every_snapshot_restorable_after_files_change_or_vanish(self):
        self.write("a.txt", "v1")
        first = self.put()
        self.write("a.txt", "v2")
        (self.src / "a.txt").unlink()
        self.write("c.txt", "z")
        self.put(now=T0 + timedelta(hours=6))
        idx1 = [n for n in first["assets"] if n.endswith(".files.json")][0]
        self.assertEqual(self.restored(idx1), {"a.txt": b"v1"})
        self.assertEqual(self.restored(), {"c.txt": b"z"})

    def test_append_only_nothing_replaced(self):
        self.write("log.jsonl", "1\n")
        self.put()
        before = {n: (self.store.root / "testprog-raw-2026-11" / n).read_bytes()
                  for n in self.store.assets("testprog-raw-2026-11")}
        self.write("log.jsonl", "1\n2\n")
        self.put(now=T0 + timedelta(hours=1))
        after = self.store.assets("testprog-raw-2026-11")
        self.assertEqual(len(after), 4)
        for n, data in before.items():
            self.assertEqual((self.store.root / "testprog-raw-2026-11" / n).read_bytes(), data)

    def test_new_month_new_release_reuses_earlier_assets(self):
        self.write("a.txt", "x")
        self.put()
        self.write("b.txt", "y")
        r = self.put(now=datetime(2026, 12, 1, 0, 0, 1, tzinfo=timezone.utc))
        self.assertEqual(r["tag"], "testprog-raw-2026-12")
        self.assertEqual(r["doc"]["new_files"], 1)
        self.assertEqual(self.restored(), {"a.txt": b"x", "b.txt": b"y"})

    def test_tar_is_deterministic(self):
        self.write("a.txt", "x")
        self.write("d/b.txt", "y")
        r1 = self.put()
        other = ta.Archive(ta.DirStore(Path(self.td.name) / "store2"), "testprog", "raw")
        r2 = other.put(self.src, now=T0)
        t1 = [n for n in r1["assets"] if n.endswith(".tar.gz")]
        t2 = [n for n in r2["assets"] if n.endswith(".tar.gz")]
        self.assertEqual(t1, t2)

    def test_duplicate_content_stored_once(self):
        self.write("a.txt", "same")
        self.write("b.txt", "same")
        r = self.put()
        self.assertEqual(r["doc"]["new_files"], 1)
        self.assertEqual(self.restored(), {"a.txt": b"same", "b.txt": b"same"})

    def test_include_and_exclude(self):
        self.write("meta-network/x.md", "indicator")
        self.write("dfrlab-rss/y.xml", "reporter text")
        self.write("meta-readme/z.md", "table")
        self.write("index.jsonl", "{}")
        self.put(exclude=["meta-network/*", "dfrlab-rss/*"])
        self.assertEqual(sorted(self.restored()), ["index.jsonl", "meta-readme/z.md"])

    def test_several_named_sources(self):
        other = Path(self.td.name) / "other"
        (other / "x").mkdir(parents=True)
        (other / "x" / "o.txt").write_bytes(b"o")
        self.write("a.txt", "a")
        self.arch.put([("one", self.src), ("two", other)], now=T0)
        self.assertEqual(self.restored(), {"one/a.txt": b"a", "two/x/o.txt": b"o"})
        with self.assertRaises(ta.ArchiveError):
            self.arch.put([str(self.src), str(other)], now=T0)        # unnamed
        with self.assertRaises(ta.ArchiveError):
            self.arch.put([("one", self.src), ("one", other)], now=T0)  # duplicate name

    def test_missing_or_empty_source_fails(self):
        with self.assertRaises(ta.ArchiveError):
            self.arch.put(Path(self.td.name) / "nope", now=T0)
        with self.assertRaises(ta.ArchiveError):
            self.put()

    def test_dry_run_uploads_nothing(self):
        self.write("a.txt", "x")
        r = self.put(dry_run=True)
        self.assertEqual(r["status"], "dry-run")
        self.assertEqual(self.store.tags("testprog-"), [])

    def test_min_interval(self):
        self.write("a.txt", "x")
        self.put()
        self.write("a.txt", "y")
        self.assertEqual(self.put(now=T0 + timedelta(days=2), min_interval_hours=24 * 7)["status"], "too-soon")
        self.assertEqual(self.put(now=T0 + timedelta(days=8), min_interval_hours=24 * 7)["status"], "uploaded")

    def test_rollover_before_asset_limit(self):
        self.store.create("testprog-raw-2026-11")
        d = self.store.root / "testprog-raw-2026-11"
        for i in range(ta.ASSET_LIMIT - ta.ASSET_MARGIN - 1):
            (d / f"filler-{i}.bin").write_bytes(b"")
        self.write("a.txt", "x")
        r = self.put()
        self.assertEqual(r["tag"], "testprog-raw-2026-11.2")
        self.write("b.txt", "y")
        r = self.put(now=T0 + timedelta(hours=1))
        self.assertEqual(r["tag"], "testprog-raw-2026-11.2")
        self.assertEqual(self.restored(), {"a.txt": b"x", "b.txt": b"y"})

    def test_large_input_split_into_several_tars(self):
        for i in range(5):
            self.write(f"f{i}.bin", os.urandom(1000))
        r = self.put(max_tar_input=2500)
        self.assertEqual(sum(1 for n in r["assets"] if n.endswith(".tar.gz")), 3)
        self.assertEqual(len(self.restored()), 5)

    def test_existing_asset_name_never_clobbered(self):
        self.write("a.txt", "x")
        r = self.put()
        tar = [n for n in r["assets"] if n.endswith(".tar.gz")][0]
        with self.assertRaises(ta.ArchiveError):
            self.store.upload(r["tag"], [self.store.root / r["tag"] / tar])

    def test_bad_names_refused(self):
        with self.assertRaises(ta.ArchiveError):
            ta.Archive(self.store, "Orbit", "raw")
        with self.assertRaises(ta.ArchiveError):
            ta.Archive(self.store, "orbit", "raw/x")


class TruncatedTarTests(Base):
    def test_truncated_tar_raises_archive_error(self):
        self.write("a.txt", "x" * 5000)
        r = self.put()
        tar = next(n for n in r["assets"] if n.endswith(".tar.gz"))
        path = self.store.root / r["tag"] / tar
        data = path.read_bytes()
        path.write_bytes(data[: len(data) // 2])
        with self.assertRaises(ta.ArchiveError):
            self.arch.restore(Path(self.td.name) / "bad")


class LaneNameTests(Base):
    """A lane whose name extends another's with a hyphen (raw and raw-daily) shares its tag prefix
    (testprog-raw-). Each lane must still see only its own releases."""

    def other(self, lane, files, now):
        src = Path(self.td.name) / f"src-{lane}-{now:%H%M%S}"
        for rel, data in files.items():
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            (src / rel).write_bytes(data)
        return ta.Archive(self.store, "testprog", lane).put(src, now=now)

    def test_restore_returns_this_lane_not_a_longer_lane_with_the_same_prefix(self):
        self.write("f.txt", "raw lane")
        self.put()
        self.other("raw-daily", {"f.txt": b"raw-daily lane"}, T0 - timedelta(days=1))
        self.assertEqual(sorted(p.name for p in self.store.root.iterdir()),
                         ["testprog-raw-2026-11", "testprog-raw-daily-2026-11"])
        self.assertEqual(self.restored(), {"f.txt": b"raw lane"})
        doc = ta.Archive(self.store, "testprog", "raw-daily").restore(Path(self.td.name) / "daily")
        self.assertEqual(doc["lane"], "raw-daily")

    def test_put_compares_with_its_own_lane_only(self):
        # The longer lane holds the same bytes first: this lane's put must still upload its own snapshot,
        # not call it unchanged against the other lane's.
        self.other("raw-daily", {"f.txt": b"same"}, T0 - timedelta(days=1))
        self.write("f.txt", "same")
        r = self.put()
        self.assertEqual(r["status"], "uploaded")
        self.assertEqual(r["doc"]["previous"], None)
        self.assertEqual({f["release"] for f in r["doc"]["files"]}, {"testprog-raw-2026-11"})

    def test_snapshot_by_name_and_list_stay_in_the_lane(self):
        r = self.other("raw-daily", {"f.txt": b"daily"}, T0)
        (index,) = [n for n in r["assets"] if n.endswith(".files.json")]
        self.write("f.txt", "raw")
        self.put(now=T0 + timedelta(hours=1))
        with self.assertRaises(ta.ArchiveError):
            self.restored(index)
        self.assertEqual(ta.lane_tags(self.store, ta.lane_prefix("testprog", "raw")), ["testprog-raw-2026-11"])

    def test_month_and_rollover_tags_are_the_lane_s(self):
        for t in ("testprog-raw-2026-11", "testprog-raw-2026-11.2", "testprog-raw-2026-12", "testprog-raw-x-2026-11",
                  "testprog-raw-2026-11-2026-11", "testprog-raw-2026-1"):
            self.store.create(t)
        self.assertEqual(ta.lane_tags(self.store, "testprog-raw-"),
                         ["testprog-raw-2026-11", "testprog-raw-2026-11.2", "testprog-raw-2026-12"])


def gz(data: bytes, mtime: int) -> bytes:
    """gzip as a program writes it: the header carries the write time, so equal content gives unequal bytes."""
    return gzip.compress(data, 6, mtime=mtime)


def damaged_gz(data: bytes) -> bytes:
    """A valid gzip header followed by damaged deflate data: decompressing it raises zlib.error, not OSError."""
    g = bytearray(gz(data, 1))
    for i in range(12, 40):
        g[i] ^= 0xFF
    return bytes(g)


class GzipMatchTests(Base):
    def index(self, r):
        return {f["path"]: f for f in r["doc"]["files"]}

    def test_same_content_new_gzip_header_is_unchanged(self):
        self.write("who/a.json.gz", gz(b'{"n": 1}', 1000))
        self.put()
        self.write("who/a.json.gz", gz(b'{"n": 1}', 2000))
        r = self.put(now=T0 + timedelta(hours=6))
        self.assertEqual(r["status"], "unchanged")
        self.assertEqual(len(self.store.assets("testprog-raw-2026-11")), 2)

    def test_only_real_changes_uploaded_and_restore_gives_stored_gzip(self):
        first_a = gz(b"A" * 5000, 1000)
        self.write("a.json.gz", first_a)
        self.write("b.json.gz", gz(b"B1", 1000))
        self.put()
        self.write("a.json.gz", gz(b"A" * 5000, 2000))
        self.write("b.json.gz", gz(b"B2", 2000))
        r = self.put(now=T0 + timedelta(hours=6))
        self.assertEqual((r["doc"]["new_files"], r["doc"]["file_count"]), (1, 2))
        e = self.index(r)["a.json.gz"]
        self.assertEqual(e["sha256"], ta.hashlib.sha256(first_a).hexdigest())
        self.assertEqual(e["bytes"], len(first_a))
        self.assertEqual(e["source_sha256"], ta.hashlib.sha256((self.src / "a.json.gz").read_bytes()).hexdigest())
        self.assertEqual(e["content_sha256"], ta.hashlib.sha256(b"A" * 5000).hexdigest())
        self.assertNotIn("source_sha256", self.index(r)["b.json.gz"])
        out = self.restored()
        self.assertEqual(out["a.json.gz"], first_a)
        self.assertEqual(gzip.decompress(out["a.json.gz"]), b"A" * 5000)
        self.assertEqual(gzip.decompress(out["b.json.gz"]), b"B2")

    def test_every_snapshot_still_restores_after_reuse(self):
        self.write("x.gz", gz(b"x1", 1))
        r1 = self.put()
        self.write("x.gz", gz(b"x1", 2))
        self.write("y.txt", "y")
        r2 = self.put(now=T0 + timedelta(hours=1))
        self.write("x.gz", gz(b"x2", 3))
        self.put(now=T0 + timedelta(hours=2))
        name = lambda r: [n for n in r["assets"] if n.endswith(".files.json")][0]
        self.assertEqual(gzip.decompress(self.restored(name(r1))["x.gz"]), b"x1")
        self.assertEqual({k: gzip.decompress(v) if k.endswith(".gz") else v
                          for k, v in self.restored(name(r2)).items()}, {"x.gz": b"x1", "y.txt": b"y"})
        self.assertEqual(gzip.decompress(self.restored()["x.gz"]), b"x2")

    def test_repeat_gzip_in_one_snapshot_stored_once(self):
        self.write("a.gz", gz(b"same", 1))
        self.write("b.gz", gz(b"same", 2))
        r = self.put()
        self.assertEqual(r["doc"]["new_files"], 1)
        out = self.restored()
        self.assertEqual(gzip.decompress(out["a.gz"]), gzip.decompress(out["b.gz"]))

    def test_gzip_and_plain_file_never_share_a_member(self):
        self.write("plain.json", b"X" * 100)
        self.put()
        self.write("packed.json.gz", gz(b"X" * 100, 1))
        r = self.put(now=T0 + timedelta(hours=1))
        self.assertEqual(r["doc"]["new_files"], 1)
        out = self.restored()
        self.assertEqual(out["plain.json"], b"X" * 100)
        self.assertEqual(gzip.decompress(out["packed.json.gz"]), b"X" * 100)

    def test_index_from_before_content_keys(self):
        # An index written before content_sha256 existed: exact bytes still match; a new header uploads once.
        self.write("a.gz", gz(b"a", 1))
        self.write("b.gz", gz(b"b", 1))
        r = self.put()
        d = self.store.root / r["tag"]
        idx = [n for n in r["assets"] if n.endswith(".files.json")][0]
        doc = json.loads((d / idx).read_text(encoding="utf-8"))
        for f in doc["files"]:
            f.pop("content_sha256", None)
        doc["snapshot_sha256"] = "0" * 64
        (d / idx).write_text(json.dumps(doc), encoding="utf-8")
        self.write("b.gz", gz(b"b", 2))
        r = self.put(now=T0 + timedelta(hours=1))
        self.assertEqual(r["doc"]["new_files"], 1)
        self.write("b.gz", gz(b"b", 3))
        self.assertEqual(self.put(now=T0 + timedelta(hours=2))["status"], "unchanged")

    def test_file_named_gz_that_is_not_gzip_matched_on_its_bytes(self):
        self.write("broken.gz", b"not gzip at all")
        r = self.put()
        self.assertNotIn("content_sha256", self.index(r)["broken.gz"])
        self.assertEqual(self.put(now=T0 + timedelta(hours=1))["status"], "unchanged")
        self.assertEqual(self.restored(), {"broken.gz": b"not gzip at all"})

    def test_damaged_or_truncated_gzip_archived_on_its_bytes_and_the_run_goes_on(self):
        bad = damaged_gz(os.urandom(2000) + b"x" * 3000)
        with self.assertRaises(zlib.error):
            gzip.decompress(bad)
        cut = gz(b"y" * 5000, 1)[:30]
        self.write("bad.json.gz", bad)
        self.write("cut.json.gz", cut)
        self.write("ok.json.gz", gz(b"ok", 1))
        r = self.put()
        self.assertEqual((r["status"], r["doc"]["new_files"]), ("uploaded", 3))
        self.assertNotIn("content_sha256", self.index(r)["bad.json.gz"])
        self.assertNotIn("content_sha256", self.index(r)["cut.json.gz"])
        self.assertIn("content_sha256", self.index(r)["ok.json.gz"])
        self.assertEqual(self.put(now=T0 + timedelta(hours=1))["status"], "unchanged")
        out = self.restored()
        self.assertEqual((out["bad.json.gz"], out["cut.json.gz"]), (bad, cut))

    def test_snapshot_bytes_total_is_what_restore_writes(self):
        # Same content gzipped at another level: the found file is smaller than the stored member it reuses.
        data = os.urandom(500) + b"abc" * 4000
        self.write("a.gz", gzip.compress(data, 1, mtime=1))
        self.write("n.txt", "1")
        self.put()
        self.write("a.gz", gzip.compress(data, 9, mtime=2))
        self.write("n.txt", "2")
        r = self.put(now=T0 + timedelta(hours=1))
        self.assertNotEqual(self.index(r)["a.gz"]["bytes"], (self.src / "a.gz").stat().st_size)
        self.assertEqual(r["doc"]["bytes"], sum(f["bytes"] for f in r["doc"]["files"]))
        self.assertEqual(r["doc"]["bytes"], sum(len(v) for v in self.restored().values()))

    def test_large_snapshot_restores_quickly_and_exactly(self):
        # About 1,000 files in one tar. Reading members in path order inflated the gzip stream again for most of
        # them (a 4 MB tar of 1,000 files: about 80 s). Restore must open each tar once, as a stream ("r|gz"), which
        # cannot seek backwards at all; the time bound is a loose second check.
        import time
        from unittest import mock
        want = {}
        for i in range(1000):
            rel = f"site/d{i % 37:02d}/f{i:04d}.html"
            want[rel] = os.urandom(1000) + b"x" * 3000
            self.write(rel, want[rel])
        self.write("site/dup-a.txt", "same")
        self.write("site/dup-b.txt", "same")
        want["site/dup-a.txt"] = want["site/dup-b.txt"] = b"same"
        self.put()
        real_open, modes = tarfile.open, []

        def spy(*args, **kw):
            modes.append(kw.get("mode", args[1] if len(args) > 1 else "r"))
            return real_open(*args, **kw)

        t0 = time.monotonic()
        with mock.patch.object(ta.tarfile, "open", spy):
            got = self.restored()
        self.assertLess(time.monotonic() - t0, 60)
        self.assertEqual(modes, ["r|gz"])
        self.assertEqual(got, want)

    def test_restore_refuses_a_tampered_member(self):
        self.write("a.txt", "one")
        r = self.put()
        doc = r["doc"]
        doc["files"][0]["sha256"] = "0" * 64
        name = next(n for n in self.store.assets(r["tag"]) if n.endswith(".files.json"))
        path = self.store.root / r["tag"] / name
        path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(ta.ArchiveError):
            self.restored()

    def rewrite_after_scan(self, rel, data):
        """Put once with the file rewritten between the scan and the tar, as a running collector would."""
        latest = self.arch.latest

        def hooked(work):
            self.write(rel, data)
            return latest(work)

        self.arch.latest = hooked
        try:
            return self.put()
        finally:
            self.arch.latest = latest

    def test_file_rewritten_during_put_is_indexed_as_stored(self):
        for rel, old, new in (("status.json", b"old", b"newer"), ("s.gz", gz(b"old", 1), gz(b"newer", 2))):
            with self.subTest(rel):
                self.write(rel, old)
                r = self.rewrite_after_scan(rel, new)
                self.assertEqual(self.index(r)[rel]["sha256"], ta.hashlib.sha256(new).hexdigest())
                self.assertEqual(self.restored()[rel], new)
                (self.src / rel).unlink()
                self.tearDown()
                self.setUp()

    def test_restore_writes_good_files_and_reports_the_bad_one(self):
        self.write("a.txt", "one")
        self.write("b.txt", "two")
        r = self.put()
        doc = r["doc"]
        doc["files"][0]["sha256"] = "0" * 64
        name = next(n for n in self.store.assets(r["tag"]) if n.endswith(".files.json"))
        (self.store.root / r["tag"] / name).write_text(json.dumps(doc), encoding="utf-8")
        dest = Path(self.td.name) / "partial"
        with self.assertRaisesRegex(ta.ArchiveError, "sha256 mismatch"):
            self.arch.restore(dest)
        self.assertEqual([p.name for p in dest.iterdir()], ["b.txt"])

    def test_dry_run_with_reuse(self):
        self.write("a.gz", gz(b"a", 1))
        self.put()
        self.write("a.gz", gz(b"a", 2))
        self.write("n.txt", "new")
        r = self.put(now=T0 + timedelta(hours=1), dry_run=True)
        self.assertEqual(r["doc"]["new_files"], 1)
        self.assertTrue(self.index(r)["n.txt"]["asset"].endswith("-part0.tar.gz"))


class RedactTests(Base):
    def test_env_value_and_param_removed_from_plain_and_gz(self):
        os.environ["TA_TEST_APPNAME"] = "secret-app-name"
        try:
            red = ta.Redactor(["TA_TEST_APPNAME"], ["appname"])
            self.write("rw/1.json", '{"href":"https://api.reliefweb.int/v1/x?appname=secret-app-name&limit=1"}')
            self.write("rw/2.json.gz", gzip.compress(b'{"links":{"self":"...?appname=other-value"}, "n": "secret-app-name"}'))
            self.put(redactor=red)
        finally:
            del os.environ["TA_TEST_APPNAME"]
        out = self.restored()
        plain = out["rw/1.json"]
        inner = gzip.decompress(out["rw/2.json.gz"])
        for blob in (plain, inner):
            self.assertNotIn(b"secret-app-name", blob)
            self.assertNotIn(b"other-value", blob)
            self.assertIn(b"REDACTED", blob)
        self.assertIn(b"limit=1", plain)

    def test_gzip_header_change_unchanged_with_redaction_on(self):
        os.environ["TA_TEST_APPNAME"] = "secret-app-name"
        try:
            red = ta.Redactor(["TA_TEST_APPNAME"], ["appname"])
            self.write("rw/1.json.gz", gz(b"?appname=secret-app-name", 1))
            self.write("who/2.json.gz", gz(b"no secret here", 1))
            self.put(redactor=red)
            self.write("rw/1.json.gz", gz(b"?appname=secret-app-name", 2))
            self.write("who/2.json.gz", gz(b"no secret here", 2))
            r = self.put(now=T0 + timedelta(hours=1), redactor=red)
        finally:
            del os.environ["TA_TEST_APPNAME"]
        self.assertEqual(r["status"], "unchanged")
        self.assertNotIn(b"secret-app-name", gzip.decompress(self.restored()["rw/1.json.gz"]))

    def test_damaged_or_truncated_gzip_redacted_on_its_raw_bytes(self):
        # A gzip header, then plain text where the deflate data should be (zlib.error), and a cut-off gzip
        # (EOFError): both are archived, redacted as plain bytes, and the run goes on.
        header = gz(b"", 0)[:10]
        os.environ["TA_TEST_APPNAME"] = "secret-app-name"
        try:
            red = ta.Redactor(["TA_TEST_APPNAME"], [])
            self.write("rw/bad.json.gz", header + b"?appname=secret-app-name&x=1")
            self.write("rw/cut.json.gz", gz(b"z" * 5000, 1)[:30])
            r = self.put(redactor=red)
        finally:
            del os.environ["TA_TEST_APPNAME"]
        self.assertEqual(r["status"], "uploaded")
        out = self.restored()
        self.assertEqual(out["rw/bad.json.gz"], header + b"?appname=REDACTED&x=1")
        self.assertEqual(out["rw/cut.json.gz"], gz(b"z" * 5000, 1)[:30])

    def test_missing_env_value_refuses(self):
        os.environ.pop("TA_TEST_UNSET", None)
        with self.assertRaises(ta.ArchiveError):
            ta.Redactor(["TA_TEST_UNSET"], [])

    def test_source_files_not_modified(self):
        os.environ["TA_TEST_APPNAME"] = "abc123def"
        try:
            p = self.write("x.json", "?appname=abc123def")
            self.put(redactor=ta.Redactor(["TA_TEST_APPNAME"], []))
        finally:
            del os.environ["TA_TEST_APPNAME"]
        self.assertEqual(p.read_bytes(), b"?appname=abc123def")

    def test_redacted_files_marked_in_index(self):
        os.environ["TA_TEST_APPNAME"] = "abc123def"
        try:
            self.write("x.json", "?appname=abc123def")
            self.write("y.json", "nothing here")
            r = self.put(redactor=ta.Redactor(["TA_TEST_APPNAME"], []))
        finally:
            del os.environ["TA_TEST_APPNAME"]
        marks = {f["path"]: f.get("redacted", False) for f in r["doc"]["files"]}
        self.assertEqual(marks, {"x.json": True, "y.json": False})

    def test_optional_env_skipped_when_unset_and_short_values_refused(self):
        os.environ.pop("TA_TEST_UNSET", None)
        self.assertFalse(ta.Redactor([], [], ["TA_TEST_UNSET"]).active)
        os.environ["TA_TEST_SHORT"] = "abc"
        try:
            with self.assertRaises(ta.ArchiveError):
                ta.Redactor([], [], ["TA_TEST_SHORT"])
        finally:
            del os.environ["TA_TEST_SHORT"]


class GhStoreTests(unittest.TestCase):
    def test_commands_target_the_private_repo_without_clobber(self):
        calls = []

        def runner(args):
            calls.append(args)
            if args[:2] == ["api", "--paginate"] and "assets" in args[2]:
                return "12 a.tar.gz\n3 b.files.json\n"
            if args[0] == "api" and args[1].endswith("/releases/tags/t"):
                return "99\n"
            if args[:2] == ["api", "repos/metacog-osint/tic-archive"]:
                return "private\n"
            if args[:2] == ["api", "graphql"]:
                return "orbit-raw-2026-11\nrelief-raw-2026-11\n"
            return ""

        s = ta.GhStore("metacog-osint/tic-archive", runner)
        self.assertEqual(s.tags("orbit-"), ["orbit-raw-2026-11"])
        self.assertEqual(s.assets("t"), {"a.tar.gz": 12, "b.files.json": 3})
        s.upload("t", [Path("x.tar.gz")])
        self.assertTrue(all("--clobber" not in c for c in calls))
        self.assertIn("metacog-osint/tic-archive", calls[-1])

    def gh(self, visibility: str):
        calls = []

        def runner(args):
            calls.append(args)
            if args[:2] == ["api", "repos/o/r"]:
                return visibility + "\n"
            return ""
        return ta.GhStore("o/r", runner), calls

    def test_no_write_to_a_repo_that_is_not_private(self):
        for vis in ("public", "internal", ""):
            s, calls = self.gh(vis)
            with self.assertRaises(ta.ArchiveError):
                s.upload("t", [Path("x.tar.gz")])
            with self.assertRaises(ta.ArchiveError):
                s.create("t")
            self.assertFalse([c for c in calls if c[0] == "release"], vis)

    def test_a_private_repo_is_asked_once(self):
        s, calls = self.gh("private")
        s.create("t")
        s.upload("t", [Path("x.tar.gz")])
        s.upload("t", [Path("y.tar.gz")])
        self.assertEqual(sum(1 for c in calls if c[:2] == ["api", "repos/o/r"]), 1)
        self.assertEqual([c[:2] for c in calls if c[0] == "release"],
                         [["release", "create"], ["release", "upload"], ["release", "upload"]])

    def test_reads_need_no_visibility_check(self):
        s, calls = self.gh("public")
        s.download("t", "a.tar.gz", Path("."))
        self.assertFalse([c for c in calls if c[:2] == ["api", "repos/o/r"]])

    def test_tags_are_listed_through_graphql_page_after_page(self):
        calls = []

        def runner(args):
            calls.append(args)
            return "cop-raw-2026-11\nnf-raw-2026-11\n" + "cop-raw-2026-12\n"    # gh prints one page after another

        s = ta.GhStore("metacog-osint/tic-archive", runner)
        self.assertEqual(s.tags("cop-"), ["cop-raw-2026-11", "cop-raw-2026-12"])
        (args,) = calls
        self.assertEqual(args[:3], ["api", "graphql", "--paginate"])
        self.assertIn("owner=metacog-osint", args)
        self.assertIn("name=tic-archive", args)
        query = next(a for a in args if a.startswith("query="))
        # what `gh --paginate` needs to ask for the next page
        for part in ("$endCursor:String", "after:$endCursor", "pageInfo{hasNextPage endCursor}"):
            self.assertIn(part, query)


class GhReadTests(unittest.TestCase):
    """Reads are tried again when GitHub fails for a moment; other failures are raised at once. Writes: an upload is
    never repeated by the store, and a release is made again only when it is not there."""

    def flaky(self, fail: dict, calls: list, waits: list, repo: str = "x/y"):
        """A store whose calls fail `fail[kind]` times with that kind's message before they succeed. The kind is
        "list", "lookup", "assets", "create", "upload" or "download"."""
        left = dict(fail)

        def runner(args):
            if args[-2:] == ["--jq", ".visibility"]:   # the private-target check before a write; not counted
                return "private\n"
            if args[0] != "api":
                kind = args[1]
            elif args[1] == "graphql":
                kind = "list"
            else:
                kind = "lookup" if "/releases/tags/" in args[1] else "assets"
            calls.append(kind)
            n, msg = left.get(kind, (0, ""))
            if n:
                left[kind] = (n - 1, msg)
                raise ta.ArchiveError(f"gh {args[0]} {args[1]} failed: {msg}")
            return {"list": "relief-appeals-2026-12\n", "lookup": "99\n", "assets": "12 a.tar.gz\n"}.get(kind, "")
        return ta.GhStore(repo, runner, sleep=waits.append)

    def test_a_passing_failure_is_read_again(self):
        for msg in ("gh: Bad Gateway (HTTP 502)", "HTTP 504", "Sorry, we couldn't respond to your request in time",
                    "stream error: stream ID 1; CANCEL; received from peer", "net/http: TLS handshake timeout",
                    "read: connection reset by peer", "unexpected EOF"):
            calls, waits = [], []
            s = self.flaky({"list": (2, msg)}, calls, waits)
            self.assertEqual(s.tags("relief-"), ["relief-appeals-2026-12"], msg)
            self.assertEqual((calls, waits), (["list"] * 3, list(ta.RETRY_WAITS)), msg)

    def test_the_release_lookup_and_asset_list_are_read_again_too(self):
        calls, waits = [], []
        s = self.flaky({"lookup": (1, "HTTP 503"), "assets": (1, "HTTP 502")}, calls, waits)
        self.assertEqual(s.assets("relief-appeals-2026-12"), {"a.tar.gz": 12})
        self.assertEqual(calls, ["lookup", "lookup", "assets", "assets"])
        self.assertEqual(waits, [ta.RETRY_WAITS[0]] * 2)

    def test_it_gives_up_after_the_last_wait(self):
        calls, waits = [], []
        s = self.flaky({"list": (9, "gh: Bad Gateway (HTTP 502)")}, calls, waits)
        with self.assertRaisesRegex(ta.ArchiveError, "HTTP 502"):
            s.tags("relief-")
        self.assertEqual((len(calls), waits), (1 + len(ta.RETRY_WAITS), list(ta.RETRY_WAITS)))

    def test_other_failures_are_not_tried_again(self):
        for msg in ("gh: Not Found (HTTP 404)", "HTTP 401: Bad credentials", "HTTP 403: rate limit exceeded",
                    "could not resolve host"):
            calls, waits = [], []
            s = self.flaky({"list": (1, msg)}, calls, waits)
            with self.assertRaises(ta.ArchiveError):
                s.tags("relief-")
            self.assertEqual((calls, waits), (["list"], []), msg)

    def test_the_default_wait_is_time_sleep(self):
        waits = []
        sleep, ta.time.sleep = ta.time.sleep, waits.append
        try:
            ta.GhStore("x/y", lambda args: "").sleep(3)
        finally:
            ta.time.sleep = sleep
        self.assertEqual(waits, [3])

    def test_a_download_is_tried_again_in_a_folder_of_its_own(self):
        waits = []
        with tempfile.TemporaryDirectory() as td:
            seen = []

            def runner(args):
                part = Path(args[-1]) / "a.tar.gz"
                seen.append(part.exists())
                if len(seen) == 1:
                    part.write_bytes(b"half")
                    raise ta.ArchiveError("gh release download failed: HTTP 502")
                part.write_bytes(b"whole")
                return ""

            got = ta.GhStore("x/y", runner, sleep=waits.append).download("t", "a.tar.gz", Path(td))
            self.assertEqual((got.read_bytes(), seen, waits), (b"whole", [False, False], [ta.RETRY_WAITS[0]]))
            self.assertEqual([p.name for p in Path(td).iterdir()], ["a.tar.gz"])

    def test_the_reason_survives_the_trim_of_a_long_error(self):
        class Done:
            returncode, stdout = 1, ""
            stderr = "<html>" + "x" * 900 + "</html>\ngh: Bad Gateway (HTTP 502)"
        run, ta.subprocess.run = ta.subprocess.run, lambda *a, **k: Done()
        try:
            with self.assertRaises(ta.ArchiveError) as cm:
                ta.GhStore._run(["api", "repos/x/y/releases"])  # noqa: SLF001
        finally:
            ta.subprocess.run = run
        self.assertLess(len(str(cm.exception)), 480)
        self.assertTrue(ta.PASSING.search(str(cm.exception)))

    def test_an_upload_is_never_repeated_by_the_store(self):
        # A repeated upload would meet "asset already exists" (no --clobber); Archive._upload_checked decides what
        # is still missing and tries those again itself.
        calls, waits = [], []
        s = self.flaky({"upload": (1, "HTTP 502")}, calls, waits)
        with self.assertRaises(ta.ArchiveError):
            s.upload("t", [Path("x.tar.gz")])
        self.assertEqual((calls, waits), (["upload"], []))

    def test_create_survives_a_passing_failure_and_a_lost_race(self):
        calls, waits = [], []
        s = self.flaky({"create": (1, "HTTP 502")}, calls, waits)
        s.create("relief-state-2027-01")            # the release is not there, so it is made again
        self.assertEqual((calls, waits), (["create", "list", "create"], [ta.RETRY_WAITS[0]]))
        del calls[:], waits[:]
        s = self.flaky({"create": (1, "HTTP 422: already_exists")}, calls, waits)
        s.create("relief-appeals-2026-12")          # another run made it first
        self.assertEqual((calls, waits), (["create", "list"], []))
        del calls[:]
        s = self.flaky({"create": (1, "HTTP 403: forbidden")}, calls, waits)
        with self.assertRaises(ta.ArchiveError):
            s.create("relief-state-2027-01")
        self.assertEqual((calls, waits), (["create", "list"], []))


if __name__ == "__main__":
    unittest.main()
