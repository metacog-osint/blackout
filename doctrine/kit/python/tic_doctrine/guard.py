"""Stop local machine details reaching a public repo.

    python tic.py guard --base <sha>   check the lines added since <sha>, the file names and commit messages
    python tic.py guard --all          check every tracked file
    python tic.py guard --hash         read terms from stdin, one per line, and print their hashes

The blocked terms are stored only as salted hashes, so this public file does not list them. Each line is
split into candidate tokens (drive paths, words, word pairs, and the pieces of words joined by "-" or "_", up
to three in a row),
and each token's hash is looked up. A finding
names the file and line and never echoes the term. A second list is not applied to data files (DATA_PATHS). To add a term, run --hash and paste the result below.

--base needs the base commit in the clone (actions/checkout with fetch-depth: 0). When the base is empty, all
zeros (a push that creates a branch) or not in the clone, the guard says so and checks the last commit against
its parent, or every file when the parent is not there either.
"""

import hashlib
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote

SALT = "tic-guard-v1:"
BLOCKED = frozenset({
    "3e3c4ebde112a8d09f5cfb91",
    "403869729819a91eb12b12b0",
    "492e301cf9e9941f20226cb8",
    "58b19abc4406ecc9b0cfb72e",
    "622397776ad699d22fc0d3fe",
    "6299e7f4a78ab3734ef5da00",
    "62c7271c71912f8b876b1034",
    "7736224760aba4c13e1f8ecd",
    "92597705883abfe2507e36cb",
    "ab2539576baec054534450bb",
    "bab06b422217b06807120466",
    "bbe0082345ef8df7aa8faff6",
    "ce586f0a8e106f149a9d8302",
    "ced17e593cb19080cc21811a",
    "d02faba4532ec033685e77cb",
    "e861a48b27a03823f674f909",
})

# Terms that are private in prose but ordinary in data: they are not looked up in DATA_PATHS.
BLOCKED_IN_TEXT = frozenset({
    "3f84f56f6b279b397e4d61ca",
    "45c816d155782f5315b292cc",
    "7e990064a09dce5956e1498a",
    "ba1491a6cf84fefe0bb6eecd",
    "bca3aad08d5f1363ceba4181",
    "c12d789d10dc4da50db0584e",
})
DATA_PATHS = re.compile(r"(?:^|/)data/|\.(?:geojson|csv)$|^(?:site/veterans/|veterans-day/|tests/veterans)")

DRIVE = re.compile(r"(?<![A-Za-z])([A-Za-z]):[\\/]+([^\\/\s\"'`<>|:*?]+)")
POSIX_DRIVE = re.compile(r"(?<![\w.-])/([a-z])/([\w.~-]+)")
WSL_DRIVE = re.compile(r"/mnt/([a-z])/([\w.~-]+)")
# Hyphens and dashes that read as "-" (U+2010 to U+2015, the minus sign U+2212).
DASHES = dict.fromkeys([*range(0x2010, 0x2016), 0x2212], "-")
WORD = re.compile(r"[A-Za-z0-9_~-]+")
PIECE = re.compile(r"[A-Za-z0-9]+")


def digest(term: str) -> str:
    return hashlib.sha256((SALT + term).encode("utf-8")).hexdigest()[:24]


def plain(line: str) -> list[str]:
    """The line, and its URL-decoded reading when that differs, with look-alike characters made plain."""
    forms = [line, unquote(line)] if "%" in line else [line]
    return [unicodedata.normalize("NFKC", f).translate(DASHES) for f in forms]


def tokens(line: str):
    """Yield every candidate token of a line. Words appear as written and in lower case; pieces of words
    (split at "-", "_" and "~") and pairs of neighbouring pieces in lower case."""
    for rx in (DRIVE, POSIX_DRIVE, WSL_DRIVE):
        for m in rx.finditer(line):
            yield f"{m.group(1)}:/{m.group(2)}".lower()
    words = WORD.findall(line)
    for i, w in enumerate(words):
        yield w
        yield w.lower()
        if i + 1 < len(words):
            yield f"{w} {words[i + 1]}".lower()
    pieces = [p.lower() for p in PIECE.findall(line)]
    for i, p in enumerate(pieces):
        yield p
        if i + 1 < len(pieces):
            yield f"{p} {pieces[i + 1]}"
        if i + 2 < len(pieces):
            yield f"{p} {pieces[i + 1]} {pieces[i + 2]}"


def blocked(line: str, terms=BLOCKED) -> bool:
    return any(digest(t) in terms for form in plain(line) for t in tokens(form))


def flagged(path: str, line: str) -> bool:
    """True when a line of this file, or the file's own name, has a term that is blocked there."""
    return blocked(line, BLOCKED if DATA_PATHS.search(path) else BLOCKED | BLOCKED_IN_TEXT)


def added_lines(diff: str):
    """Yield (path, line number, text) for each added line of a zero-context unified diff, and each new path.

    A "+++ " line names a file only in a file's header, before its first hunk. Inside a hunk it is an added
    line whose own text starts "++ ".
    """
    path, num, header = None, 0, True
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            path, header = None, True
        elif header and raw.startswith("+++ "):
            name = raw[4:].strip().strip('"')
            path = None if name == "/dev/null" else name[2:] if name.startswith("b/") else name
            if path:
                yield path, 0, path
        elif raw.startswith("@@"):
            header = False
            m = re.search(r"\+(\d+)", raw)
            num = int(m.group(1)) if m else 0
        elif raw.startswith("+") and path:
            yield path, num, raw[1:]
            num += 1


def git(*args) -> str:
    done = subprocess.run(["git", *args], stdin=subprocess.DEVNULL, capture_output=True, check=True)
    return done.stdout.decode("utf-8", "replace")


def known(rev: str) -> bool:
    """True when rev names a commit this clone holds."""
    if not rev or rev.startswith("-") or not rev.strip("0"):
        return False
    done = subprocess.run(["git", "rev-parse", "--verify", "--quiet", rev + "^{commit}"], capture_output=True)
    return done.returncode == 0


def since(base: str):
    """Return (lines to check, note) for what HEAD adds over base.

    The note is None when base is a commit in this clone. Otherwise it says what was checked instead: the last
    commit against its parent, or every file and every commit message when HEAD has no parent here.
    """
    note = None
    if known(base):
        log = f"{base}..HEAD"
    elif known("HEAD^"):
        base, log = "HEAD^", "HEAD^..HEAD"
        note = "no usable base commit; checking the last commit only"
    else:
        base, log = git("hash-object", "-t", "tree", "--stdin").strip(), "HEAD"
        note = "no usable base commit and no parent; checking every file"
    diff = git("-c", "core.quotepath=off", "diff", "--unified=0", "--no-color", "--no-ext-diff", base, "HEAD")
    messages = git("log", "--format=%B", log).splitlines()
    return [*added_lines(diff), *(("commit message", i, text) for i, text in enumerate(messages, 1))], note


def scan_all():
    for name in git("ls-files", "-z").split("\0"):
        if not name:
            continue
        yield name, 0, name
        p = Path(name)
        if not p.is_file():
            continue
        raw = p.read_bytes()
        if b"\0" in raw[:8000]:
            continue
        for i, text in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
            yield name, i, text


def main(argv) -> int:
    if "--hash" in argv:
        for term in sys.stdin.read().splitlines():
            if term.strip():
                print(digest(term.strip()))
        return 0
    if "--all" in argv:
        lines = scan_all()
    elif "--base" in argv and argv.index("--base") + 1 < len(argv):
        lines, note = since(argv[argv.index("--base") + 1])
        if note:
            print(f"guard: {note}")
    else:
        print(__doc__)
        return 2
    found = [(path, num) for path, num, text in lines if flagged(path, text)]
    for path, num in found:
        where = f"{path}:{num}" if num else f"{path} (file name)"
        print(f"guard: {where} has a local path, machine name, private file name or private term. Remove it.")
    print(f"guard: {len(found)} finding(s)")
    return 1 if found else 0
