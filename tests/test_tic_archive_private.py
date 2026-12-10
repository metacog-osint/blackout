"""GhStore writes only to a repo GitHub reports as private: release assets in a public repo can be downloaded by
anyone. Reads are not checked."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
for cand in (HERE, HERE.parent / "tools", HERE.parent):
    if (cand / "tic_archive.py").exists():
        sys.path.insert(0, str(cand))
        break
import tic_archive as ta  # noqa: E402


def gh(visibility: str):
    calls = []

    def runner(args):
        calls.append(args)
        if args[:2] == ["api", "repos/o/r"]:
            return visibility + "\n"
        return ""
    return ta.GhStore("o/r", runner), calls


class PrivateTargetTests(unittest.TestCase):
    def test_no_write_to_a_repo_that_is_not_private(self):
        for vis in ("public", "internal", ""):
            s, calls = gh(vis)
            with self.assertRaises(ta.ArchiveError):
                s.upload("t", [Path("x.tar.gz")])
            with self.assertRaises(ta.ArchiveError):
                s.create("t")
            self.assertFalse([c for c in calls if c[0] == "release"], vis)

    def test_a_private_repo_is_asked_once(self):
        s, calls = gh("private")
        s.create("t")
        s.upload("t", [Path("x.tar.gz")])
        s.upload("t", [Path("y.tar.gz")])
        self.assertEqual(sum(1 for c in calls if c[:2] == ["api", "repos/o/r"]), 1)
        self.assertEqual([c[:2] for c in calls if c[0] == "release"],
                         [["release", "create"], ["release", "upload"], ["release", "upload"]])


if __name__ == "__main__":
    unittest.main()
