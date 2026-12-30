#!/usr/bin/env python3
"""tic_archive.py: copy licence-restricted raw data into TIC's private archive, metacog-osint/tic-archive.

Rule: no TIC program loses data. Live views may filter; storage keeps everything. Data whose
licence bars public redistribution (Space-Track, WHO, ReliefWeb, private watch configuration, ...) cannot go into
the public program repos, so it goes here. Same file in every program repo (tools/tic_archive.py); the reference
copy and its tests live in tic-archive itself.

Storage is GitHub release assets in the PRIVATE repo. One release per program, lane and month:
    <program>-<lane>-YYYY-MM          (a full release, 1,000 assets, rolls over to <tag>.2, <tag>.3, ...)
Each `put` takes a snapshot of one folder and uploads:
    <stamp>-<sha12>.tar.gz            files whose content is not in the lane's previous snapshot (deterministic tar)
    <stamp>-<sha12>.files.json        the WHOLE snapshot: every file's path, bytes, sha256 and the asset holding it
<stamp> is the UTC time (YYYYMMDDTHHMMSSZ) and sha12 the content hash, so names are unique and nothing is ever
replaced (no --clobber). A snapshot identical to the previous one is skipped. `restore` rebuilds any snapshot.
A .gz file is matched on its uncompressed bytes (content_sha256), so a reply gzipped again with a new header time
reuses the member already stored; its index entry then gives the stored member's sha256 and bytes (what `restore`
writes) and the found file's own sha256 as source_sha256, so a restored .gz can differ from the program's own
record of that file: compare source_sha256, or the uncompressed bytes. The snapshot's bytes total is what restore
writes. A .gz file that does not decompress is matched and stored on its own bytes.

Logs of public repos are public: this script prints counts, bytes and asset names only, never file contents or paths.

    python tools/tic_archive.py put --program orbit --lane raw --src data/raw [--exclude 'gcat/*'] [--dry-run]
    python tools/tic_archive.py restore --program orbit --lane raw --dest /tmp/x [--snapshot NAME.files.json]
    python tools/tic_archive.py list --program orbit --lane raw

Credentials: the gh CLI reads GH_TOKEN (in Actions: secrets.TIC_ARCHIVE_TOKEN, a fine-grained token with
contents:write on tic-archive only) or the local gh login (the PC). Every failure exits non-zero with ::error::.
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path

REPO = os.environ.get("TIC_ARCHIVE_REPO", "metacog-osint/tic-archive")
ASSET_LIMIT = 1000          # GitHub's per-release asset limit
ASSET_MARGIN = 10           # roll over before the limit
MAX_TAR_INPUT = 1_500_000_000   # bytes of input per tar; GitHub's asset limit is 2 GiB
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SCHEMA = "tic-archive-snapshot-1"
# GitHub now and then fails a call with nothing wrong on either side: HTTP 502 or 504, "couldn't respond in time", a
# cancelled stream. A read that fails that way is tried again after each of these waits, in seconds.
PASSING = re.compile(r"HTTP 5\d\d|couldn't respond|something went wrong while executing|timeout|timed out|stream error"
                     r"|\bcancel|connection reset|unexpected EOF|TLS handshake", re.IGNORECASE)
RETRY_WAITS = (5, 20)
# Release tags are listed through GraphQL: a REST page of releases also carries every release's whole asset list,
# and GitHub times out building it once releases hold hundreds of assets. `gh --paginate` follows $endCursor.
TAGS_QUERY = ("query($owner:String!,$name:String!,$endCursor:String){repository(owner:$owner,name:$name){"
              "releases(first:100,after:$endCursor){pageInfo{hasNextPage endCursor} nodes{tagName}}}}")


class ArchiveError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(f"tic-archive: {msg}", flush=True)


def error(msg: str) -> None:
    # ::error:: makes a red annotation in GitHub Actions; on the PC it is just a log line.
    print(f"::error::tic-archive: {msg}", file=sys.stderr, flush=True)


def utc_stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# What a damaged .gz raises: OSError (BadGzipFile, a CRC or size check), EOFError (cut off) and zlib.error (bad
# deflate data, which is not an OSError).
GZIP_ERRORS = (OSError, EOFError, zlib.error)


def gunzip_sha256(f: dict) -> str | None:
    """sha256 of a .gz file's uncompressed bytes, or None when it is not a .gz file or does not decompress
    (not gzip, damaged deflate data or cut off): such a file is matched and stored on its own bytes.

    Programs write .gz copies whose header carries the write time, so the same reply gzipped on two runs has two
    different sha256s. Keying on the uncompressed bytes lets an unchanged reply reuse the member already stored.
    """
    if not f["path"].endswith(".gz"):
        return None
    h = hashlib.sha256()
    try:
        fh = gzip.GzipFile(fileobj=io.BytesIO(f["_data"])) if "_data" in f else gzip.open(f["_src"], "rb")
        with fh:
            for b in iter(lambda: fh.read(1 << 20), b""):
                h.update(b)
    except GZIP_ERRORS:
        return None
    return h.hexdigest()


def stage(f: dict, dest: Path) -> None:
    """Copy a file and describe the copy: a running program may rewrite a file after the scan hashed it, so the
    bytes that are stored are the ones hashed here. Sets sha256, bytes, content_sha256 and _src from the copy."""
    h, size = hashlib.sha256(), 0
    with open(f["_src"], "rb") as src, open(dest, "wb") as out:
        for b in iter(lambda: src.read(1 << 20), b""):
            h.update(b)
            size += len(b)
            out.write(b)
    f.update(sha256=h.hexdigest(), bytes=size, _src=dest)
    f.pop("content_sha256", None)
    c = gunzip_sha256(f)
    if c:
        f["content_sha256"] = c


def content_key(f: dict) -> str:
    """The key a file is matched on: its uncompressed sha256 for a .gz file, else the sha256 of its bytes."""
    return f.get("content_sha256") or f["sha256"]


# --- stores ----------------------------------------------------------------------------------------------------

class GhStore:
    """Release assets in a GitHub repo, through the gh CLI."""

    def __init__(self, repo: str = REPO, runner=None, sleep=None):
        self.repo = repo
        self.run = runner or self._run
        self.sleep = sleep or (lambda seconds: time.sleep(seconds))
        self._private = False

    def check_private(self) -> None:
        """Raise ArchiveError unless GitHub reports the target repo as private. Asked once, before the first write:
        release assets in a public repo can be downloaded by anyone, and the licences behind these lanes bar public
        redistribution. TIC_ARCHIVE_REPO can point the tool anywhere, so the target is checked, not assumed."""
        if self._private:
            return
        vis = self.read(["api", f"repos/{self.repo}", "--jq", ".visibility"]).strip()
        if vis != "private":
            raise ArchiveError(f"{self.repo} is not a private repository (GitHub reports visibility "
                               f"{vis or 'unknown'!r}); nothing is written to it")
        self._private = True

    @staticmethod
    def _run(args: list[str]) -> str:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            # gh's stderr carries no secrets (it never echoes the token); trim it anyway, keeping the words read()
            # decides on if the trim would cut them off.
            msg = r.stderr.strip()
            kept, m = msg[:400], PASSING.search(msg)
            if m and not PASSING.search(kept):
                kept += f" [{m.group(0)}]"
            raise ArchiveError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed: {kept}")
        return r.stdout

    def read(self, args: list[str], before_retry=None) -> str:
        """A call that changes nothing on GitHub (a list, a lookup, a download), tried again when it fails the way
        GitHub does for a moment (PASSING): up to len(RETRY_WAITS) more times. Any other failure (not found, not
        allowed), and the last passing one, is raised as it is. `before_retry` runs before each new try."""
        for wait in (*RETRY_WAITS, None):
            try:
                return self.run(args)
            except ArchiveError as e:
                m = PASSING.search(str(e))
                if wait is None or not m:
                    raise
                log(f"gh {args[0]}: GitHub failed for a moment ({m.group(0)}); trying again in {wait} s")
                if before_retry:
                    before_retry()
                self.sleep(wait)
        raise AssertionError("unreachable")

    def tags(self, prefix: str) -> list[str]:
        owner, _, name = self.repo.partition("/")
        out = self.read(["api", "graphql", "--paginate", "-f", f"owner={owner}", "-f", f"name={name}",
                         "-f", f"query={TAGS_QUERY}", "--jq", ".data.repository.releases.nodes[].tagName"])
        return sorted(t for t in out.split() if t.startswith(prefix))

    def assets(self, tag: str) -> dict[str, int]:
        rid = self.read(["api", f"repos/{self.repo}/releases/tags/{tag}", "--jq", ".id"]).strip()
        out = self.read(["api", "--paginate", f"repos/{self.repo}/releases/{rid}/assets?per_page=100",
                         "--jq", '.[] | "\\(.size) \\(.name)"'])
        found = {}
        for line in out.splitlines():
            if line.strip():
                size, _, name = line.strip().partition(" ")
                found[name] = int(size)
        return found

    def create(self, tag: str) -> None:
        self.check_private()
        for wait in (*RETRY_WAITS, None):
            try:
                self.run(["release", "create", tag, "-R", self.repo, "--title", tag, "--latest=false", "--notes",
                          "TIC private archive (tools/tic_archive.py). Licence-restricted: never redistribute."])
                return
            except ArchiveError as e:
                # Two runs may race to create the same month's release, and a failed reply may hide a release that
                # was made: if it exists now, carry on. Otherwise a passing failure is tried again.
                if tag in self.tags(tag):
                    return
                if wait is None or not PASSING.search(str(e)):
                    raise
                log(f"gh release create: GitHub failed for a moment; trying again in {wait} s")
                self.sleep(wait)

    def upload(self, tag: str, paths: list[Path]) -> None:
        self.check_private()
        self.run(["release", "upload", tag, "-R", self.repo, *[str(p) for p in paths]])

    def download(self, tag: str, name: str, dest_dir: Path) -> Path:
        got = Path(dest_dir) / name
        args = ["release", "download", tag, "-R", self.repo, "-p", name, "-D", str(dest_dir)]

        def fresh_folder():   # gh will not write over the part a failed try left, so each new try has its own folder
            args[-1] = tempfile.mkdtemp(prefix="retry-", dir=dest_dir)

        self.read(args, before_retry=fresh_folder)
        if args[-1] != str(dest_dir):
            os.replace(Path(args[-1]) / name, got)
            os.rmdir(args[-1])
        return got


class DirStore:
    """A local stand-in for tests: <root>/<tag>/<asset>."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def tags(self, prefix: str) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and p.name.startswith(prefix))

    def assets(self, tag: str) -> dict[str, int]:
        d = self.root / tag
        if not d.is_dir():
            raise ArchiveError(f"release {tag} not found")
        return {p.name: p.stat().st_size for p in d.iterdir()}

    def create(self, tag: str) -> None:
        (self.root / tag).mkdir(exist_ok=True)

    def upload(self, tag: str, paths: list[Path]) -> None:
        d = self.root / tag
        if not d.is_dir():
            raise ArchiveError(f"release {tag} not found")
        for p in paths:
            if (d / p.name).exists():
                raise ArchiveError(f"asset {p.name} already exists")  # gh behaves the same without --clobber
            shutil.copyfile(p, d / p.name)

    def download(self, tag: str, name: str, dest_dir: Path) -> Path:
        src = self.root / tag / name
        if not src.exists():
            raise ArchiveError(f"asset {name} not in {tag}")
        shutil.copyfile(src, Path(dest_dir) / name)
        return Path(dest_dir) / name


# --- snapshot --------------------------------------------------------------------------------------------------

def check_name(kind: str, value: str) -> None:
    if not NAME_RE.match(value):
        raise ArchiveError(f"{kind} {value!r} must be lower-case letters, digits and hyphens")


def lane_prefix(program: str, lane: str) -> str:
    return f"{program}-{lane}-"


def lane_tags(store, prefix: str) -> list[str]:
    """The lane's own releases: <prefix>YYYY-MM or <prefix>YYYY-MM.N. The store's prefix match alone also returns
    the releases of a lane whose name extends this one with a hyphen (lane `state` would see `state-daily`'s)."""
    rx = re.compile(re.escape(prefix) + r"\d{4}-\d{2}(?:\.\d+)?")
    return [t for t in store.tags(prefix) if rx.fullmatch(t)]


def tag_month(tag: str, prefix: str) -> str:
    return tag[len(prefix):len(prefix) + 7]


def tag_sort_key(tag: str, prefix: str):
    rest = tag[len(prefix):]
    month, _, part = rest.partition(".")
    return (month, int(part) if part.isdigit() else 1)


class Redactor:
    """Removes a secret echoed back by a source (ReliefWeb echoes the appname in href/links) before archiving."""

    def __init__(self, env_names: list[str], params: list[str], optional_env: list[str] = ()):
        from urllib.parse import quote, quote_plus
        self.values: list[bytes] = []
        for name in [*env_names, *optional_env]:
            v = os.environ.get(name, "")
            if not v.strip():
                if name in optional_env:
                    continue          # not set, so the collection never had it to leak
                raise ArchiveError(f"--redact-env {name}: the variable is empty, so the archive would keep it "
                                   "unredacted; pass it to this step")
            if len(v) < 8:
                raise ArchiveError(f"--redact-env {name}: under 8 characters, too short to replace safely")
            for form in {v, quote(v, safe=""), quote_plus(v)}:
                self.values.append(form.encode("utf-8"))
        self.params = [re.compile(rb"(?i)\b(" + re.escape(p.encode()) + rb")=[^&\"'\s<>#;]+") for p in params]

    @property
    def active(self) -> bool:
        return bool(self.values or self.params)

    def apply(self, data: bytes) -> bytes:
        for v in sorted(self.values, key=len, reverse=True):
            data = data.replace(v, b"REDACTED")
        for rx in self.params:
            data = rx.sub(rb"\1=REDACTED", data)
        return data

    def file_bytes(self, p: Path) -> tuple[bytes, bool]:
        """(bytes to archive, whether anything was replaced). A .gz file is redacted inside the gzip."""
        raw = p.read_bytes()
        if p.name.endswith(".gz"):
            try:
                inner = gzip.decompress(raw)
            except GZIP_ERRORS:
                inner = None        # damaged: redacted below as plain bytes
            if inner is not None:
                red = self.apply(inner)
                return (raw, False) if red == inner else (gzip.compress(red, 6, mtime=0), True)
        red = self.apply(raw)
        return red, red != raw


def parse_sources(src) -> list[tuple[str, Path]]:
    """One folder (a path), or several as [(name, path)] / ["name=path"]; a named folder's files are under name/."""
    if isinstance(src, (str, Path)):
        return [("", Path(src))]
    out = []
    for s in src:
        if isinstance(s, str):
            name, sep, path = s.partition("=")
            if not sep:
                if len(src) > 1:
                    raise ArchiveError(f"with several --src, name each one (name=path): {s}")
                name, path = "", s
            s = (name, path)
        name, path = s
        if name:
            check_name("source name", name)
        out.append((name, Path(path)))
    if len({n for n, _ in out}) != len(out):
        raise ArchiveError("source names must be unique")
    return out


def scan(src, include: list[str], exclude: list[str], redactor: Redactor | None) -> list[dict]:
    """Every regular file under the source folder(s) (symlinks skipped), as posix relative paths, sorted."""
    files = []
    for name, root in parse_sources(src):
        files.extend(_scan_one(root, name, include, exclude, redactor))
    return sorted(files, key=lambda f: f["path"])


def _scan_one(src: Path, name: str, include, exclude, redactor) -> list[dict]:
    files = []
    for p in sorted(src.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        rel = p.relative_to(src).as_posix()
        if name:
            rel = f"{name}/{rel}"
        if include and not any(fnmatch.fnmatch(rel, g) for g in include):
            continue
        if any(fnmatch.fnmatch(rel, g) for g in exclude):
            continue
        if redactor is not None and redactor.active:
            data, changed = redactor.file_bytes(p)
            f = {"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "_data": data}
            if changed:
                f["redacted"] = True      # the archived bytes differ from the fetched ones (index.jsonl's sha256)
            files.append(f)
        else:
            files.append({"path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p), "_src": p})
    return files


def add_content_keys(files: list[dict], prev: dict | None) -> None:
    """Set content_sha256 on every .gz file that decompresses. A file whose exact bytes the previous snapshot
    already holds takes the uncompressed hash recorded there, so unchanged files are not decompressed again."""
    known = {}
    for p in (prev or {}).get("files", []):
        if p.get("content_sha256"):
            known[p["sha256"]] = p["content_sha256"]
            if p.get("source_sha256"):
                known[p["source_sha256"]] = p["content_sha256"]
    for f in files:
        c = known.get(f["sha256"]) if f["path"].endswith(".gz") else None
        c = c or gunzip_sha256(f)
        if c:
            f["content_sha256"] = c


def index_entry(f: dict) -> dict:
    """A file's line in the snapshot index. bytes and sha256 are the stored member's (what restore writes); when
    an earlier gzip of the same content was reused, source_sha256 is the sha256 of the file as found this run."""
    loc = f["_loc"]
    e = {"path": f["path"], "bytes": loc["bytes"], "sha256": loc["sha256"], "release": loc["release"],
         "asset": loc["asset"], "member": loc["member"]}
    if f.get("content_sha256"):
        e["content_sha256"] = f["content_sha256"]
    if f["sha256"] != loc["sha256"]:
        e["source_sha256"] = f["sha256"]
    if f.get("redacted"):
        e["redacted"] = True
    return e


def snapshot_hash(files: list[dict]) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(f"{f['path']}\0{content_key(f)}\n".encode("utf-8"))
    return h.hexdigest()


def write_tar(members: list[dict], dest: Path) -> None:
    """Deterministic tar.gz: sorted members, mtime 0, owner 0, mode 0644, gzip mtime 0."""
    with open(dest, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=6) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as t:
            for f in sorted(members, key=lambda m: m["member"]):
                ti = tarfile.TarInfo(f["member"])
                ti.size, ti.mtime, ti.mode, ti.uid, ti.gid, ti.uname, ti.gname = f["bytes"], 0, 0o644, 0, 0, "", ""
                if "_data" in f:
                    t.addfile(ti, io.BytesIO(f["_data"]))
                else:
                    with open(f["_src"], "rb") as fh:
                        t.addfile(ti, fh)


def chunks(files: list[dict], limit: int) -> list[list[dict]]:
    out, cur, size = [], [], 0
    for f in files:
        if f["bytes"] > limit:
            raise ArchiveError(f"a file of {f['bytes']:,} bytes is over the {limit:,}-byte tar limit")
        if cur and size + f["bytes"] > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(f)
        size += f["bytes"]
    if cur:
        out.append(cur)
    return out


class Archive:
    def __init__(self, store, program: str, lane: str):
        check_name("program", program)
        check_name("lane", lane)
        self.store, self.program, self.lane = store, program, lane
        self.prefix = lane_prefix(program, lane)

    # The previous snapshot is the newest files.json in the lane, in any month.
    def latest(self, workdir: Path) -> dict | None:
        tags = sorted(lane_tags(self.store, self.prefix), key=lambda t: tag_sort_key(t, self.prefix), reverse=True)
        for tag in tags:
            names = sorted(n for n in self.store.assets(tag) if n.endswith(".files.json"))
            if names:
                p = self.store.download(tag, names[-1], workdir)
                doc = json.loads(p.read_text(encoding="utf-8"))
                if doc.get("schema") != SCHEMA:
                    raise ArchiveError(f"{names[-1]}: unknown schema {doc.get('schema')!r}")
                return doc
        return None

    def target_tag(self, month: str, need: int) -> tuple[str, dict[str, int]]:
        """This month's release with room for `need` more assets, creating it (or the next part) if needed."""
        base = f"{self.prefix}{month}"
        existing = [t for t in self.store.tags(base) if t == base or t.startswith(base + ".")]
        parts = sorted(existing, key=lambda t: tag_sort_key(t, self.prefix))
        if parts:
            tag = parts[-1]
            assets = self.store.assets(tag)
            if len(assets) + need <= ASSET_LIMIT - ASSET_MARGIN:
                return tag, assets
            n = tag_sort_key(tag, self.prefix)[1] + 1
            tag = f"{base}.{n}"
        else:
            tag = base
        self.store.create(tag)
        return tag, self.store.assets(tag)

    def put(self, src: Path, include=(), exclude=(), redactor: Redactor | None = None, dry_run=False,
            min_interval_hours: float = 0, now: datetime | None = None, max_tar_input: int = MAX_TAR_INPUT) -> dict:
        for _, root in parse_sources(src):
            if not root.is_dir():
                raise ArchiveError(f"source folder {root} does not exist")
        now = now or datetime.now(timezone.utc)
        stamp = utc_stamp(now)
        files = scan(src, list(include), list(exclude), redactor)
        if not files:
            raise ArchiveError("the source folder(s) hold no files to archive (after include/exclude)")
        with tempfile.TemporaryDirectory(prefix="tic-archive-") as td:
            work = Path(td)
            prev = self.latest(work)
            add_content_keys(files, prev)
            snap = snapshot_hash(files)
            if prev and prev.get("snapshot_sha256") == snap:
                log(f"{self.prefix}*: unchanged since {prev['stamp']} ({len(files)} files); nothing uploaded")
                return {"status": "unchanged", "files": len(files)}
            if prev and min_interval_hours:
                age = (now - datetime.strptime(prev["stamp"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc))
                if age.total_seconds() < min_interval_hours * 3600:
                    log(f"{self.prefix}*: last snapshot {prev['stamp']} is under {min_interval_hours:g} h old; skipped")
                    return {"status": "too-soon", "files": len(files)}
            # Where each content already sits. by_bytes: exact bytes of a stored member. by_gz: the uncompressed
            # bytes of a stored .gz member (kept apart, so a .gz file never reuses a plain member or the reverse).
            by_bytes, by_gz = {}, {}
            for p in (prev or {}).get("files", []):
                loc = {k: p[k] for k in ("release", "asset", "member", "sha256", "bytes")}
                by_bytes.setdefault(p["sha256"], loc)
                if p.get("content_sha256"):
                    by_gz.setdefault(p["content_sha256"], loc)
            def stored(f):
                c = f.get("content_sha256")
                return (by_gz.get(c) if c else None) or by_bytes.get(f["sha256"])

            new = []
            for i, f in enumerate(files):
                loc = stored(f)
                if loc is None and "_data" not in f and not dry_run:
                    stage(f, work / f"file{i}")
                    loc = stored(f)          # the file may have changed back to something already stored
                c = f.get("content_sha256")
                if loc is None:                  # content not stored yet (a repeat in this snapshot is stored once)
                    f["member"] = f"{f['sha256'][:2]}/{f['sha256']}"
                    loc = {"release": None, "asset": None, "member": f["member"], "sha256": f["sha256"],
                           "bytes": f["bytes"]}
                    by_bytes[f["sha256"]] = loc
                    if c:
                        by_gz[c] = loc
                    new.append(f)
                f["_loc"] = loc
            groups = chunks(new, max_tar_input) if new else []
            tag, assets = (None, {}) if dry_run else self.target_tag(now.strftime("%Y-%m"), len(groups) + 1)
            tag = tag or f"{self.prefix}{now.strftime('%Y-%m')}"
            uploads = []
            for i, g in enumerate(groups):
                if dry_run:      # no tar is built (it may be GBs): the part is named by its number only
                    for f in g:
                        f["_loc"].update(release=tag, asset=f"{stamp}-part{i}.tar.gz")
                    continue
                tmp = work / f"part{i}.tar.gz"
                write_tar(g, tmp)
                for f in g:             # the staged copies are in the tar now; free the disk
                    if "_data" not in f:
                        f["_src"].unlink(missing_ok=True)
                name = f"{stamp}-{sha256_file(tmp)[:12]}.tar.gz"
                if name in assets:
                    raise ArchiveError(f"asset {name} already exists in {tag}")
                final = work / name
                tmp.rename(final)
                uploads.append(final)
                for f in g:
                    f["_loc"].update(release=tag, asset=name)
            snap = snapshot_hash(files)      # again: staging may have found newer bytes than the scan did
            doc = {"schema": SCHEMA, "program": self.program, "lane": self.lane, "stamp": stamp,
                   "snapshot_sha256": snap, "file_count": len(files),
                   "bytes": sum(f["_loc"]["bytes"] for f in files),      # the stored members: what restore writes
                   "new_files": len(new), "new_bytes": sum(f["bytes"] for f in new),
                   "previous": prev["stamp"] if prev else None,
                   "files": [index_entry(f) for f in files]}
            index = work / f"{stamp}-{snap[:12]}.files.json"
            index.write_text(json.dumps(doc, indent=0, sort_keys=True) + "\n", encoding="utf-8")
            sizes = {p.name: p.stat().st_size for p in uploads + [index]}
            if dry_run:
                log(f"dry run {tag}: {len(files)} files, {len(new)} new ({doc['new_bytes']:,} bytes) in "
                    f"{len(groups)} tar(s) and one index")
                return {"status": "dry-run", "tag": tag, "assets": sizes, "doc": doc}
            # Tars first, then the index, so an index on the release always means its tars are there.
            if uploads:
                self._upload_checked(tag, uploads)
            self._upload_checked(tag, [index])
            log(f"{tag}: snapshot {stamp}, {len(files)} files ({doc['bytes']:,} bytes), {len(new)} new "
                f"({doc['new_bytes']:,} bytes); uploaded {', '.join(f'{n} ({s:,} B)' for n, s in sizes.items())}")
            return {"status": "uploaded", "tag": tag, "assets": sizes, "doc": doc}

    def _upload_checked(self, tag: str, paths: list[Path]) -> None:
        want = {p.name: p.stat().st_size for p in paths}
        last = None
        for attempt in range(3):
            try:
                self.store.upload(tag, paths)
                last = None
                break
            except ArchiveError as e:
                last = e
                have = self.store.assets(tag)
                paths = [p for p in paths if have.get(p.name) != want[p.name]]
                if not paths:
                    last = None
                    break
                time.sleep(5 * (attempt + 1))
        if last is not None:
            raise last
        have = self.store.assets(tag)
        bad = [n for n, s in want.items() if have.get(n) != s]
        if bad:
            raise ArchiveError(f"upload to {tag} did not verify: {', '.join(bad)}")

    def restore(self, dest: Path, snapshot: str | None = None) -> dict:
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="tic-archive-") as td:
            work = Path(td)
            if snapshot:
                tag = next((t for t in lane_tags(self.store, self.prefix) if snapshot in self.store.assets(t)), None)
                if tag is None:
                    raise ArchiveError(f"snapshot {snapshot} not found")
                doc = json.loads(self.store.download(tag, snapshot, work).read_text(encoding="utf-8"))
            else:
                doc = self.latest(work)
                if doc is None:
                    raise ArchiveError(f"no snapshots for {self.prefix}*")
            # Group the files by tar and member, then read each tar once, front to back. Reading members in path
            # order seeks backwards in the gzip stream, which inflates it again from the start each time.
            root = dest.resolve()
            wanted: dict[tuple[str, str], dict[str, list[tuple[Path, str]]]] = {}
            for f in doc["files"]:
                out = (dest / f["path"]).resolve()
                if root not in out.parents:
                    raise ArchiveError(f"refusing a path outside {dest}")
                members = wanted.setdefault((f["release"], f["asset"]), {})
                members.setdefault(f["member"], []).append((out, f["sha256"]))
            bad = []                 # asset names and member hashes only: paths are never printed
            for (release, asset), members in wanted.items():
                left = dict(members)
                try:
                    with tarfile.open(self.store.download(release, asset, work), "r|gz") as tf:
                        for ti in tf:
                            outs = left.pop(ti.name, None)
                            if outs is None:
                                continue
                            r = tf.extractfile(ti)
                            data = r.read() if r else b""
                            digest = hashlib.sha256(data).hexdigest()
                            for out, sha in outs:
                                if digest != sha:
                                    bad.append(f"sha256 mismatch: member {ti.name} of {asset}")
                                    continue
                                out.parent.mkdir(parents=True, exist_ok=True)
                                out.write_bytes(data)
                            if not left:
                                break
                except (tarfile.TarError, EOFError, zlib.error, ArchiveError) as e:   # truncated, corrupt or gone
                    bad.append(f"cannot read {asset}: {e}")
                    continue
                if left:
                    bad.append(f"{len(left)} member(s) missing from {asset}")
        if bad:
            raise ArchiveError(f"snapshot {doc['stamp']} restored in part, every good file is written; "
                               f"{len(bad)} problem(s): " + "; ".join(bad))
        log(f"restored snapshot {doc['stamp']} of {self.prefix}*: {len(doc['files'])} files")
        return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("put", "restore", "list"):
        s = sub.add_parser(name)
        s.add_argument("--program", required=True)
        s.add_argument("--lane", required=True)
        if name == "put":
            s.add_argument("--src", action="append", required=True,
                           help="folder to snapshot; repeat as name=path for several (files go under name/)")
            s.add_argument("--include", action="append", default=[], help="glob on the relative path (repeat)")
            s.add_argument("--exclude", action="append", default=[], help="glob on the relative path (repeat)")
            s.add_argument("--redact-env", action="append", default=[],
                           help="env var whose value is replaced by REDACTED in every file (must be set)")
            s.add_argument("--redact-env-if-set", action="append", default=[],
                           help="as --redact-env, but an unset variable is skipped")
            s.add_argument("--redact-param", action="append", default=[],
                           help="query parameter whose value is replaced by REDACTED (e.g. appname)")
            s.add_argument("--min-interval-hours", type=float, default=0)
            s.add_argument("--dry-run", action="store_true")
        if name == "restore":
            s.add_argument("--dest", required=True)
            s.add_argument("--snapshot", help="a .files.json asset name; default the newest")
    a = ap.parse_args(argv)
    try:
        arch = Archive(GhStore(), a.program, a.lane)
        if a.cmd == "put":
            red = Redactor(a.redact_env, a.redact_param, a.redact_env_if_set)
            arch.put(a.src, a.include, a.exclude, red, a.dry_run, a.min_interval_hours)
        elif a.cmd == "restore":
            arch.restore(Path(a.dest), a.snapshot)
        else:
            for t in sorted(lane_tags(arch.store, arch.prefix), key=lambda t: tag_sort_key(t, arch.prefix)):
                assets = arch.store.assets(t)
                n_snap = sum(1 for n in assets if n.endswith(".files.json"))
                print(f"{t}\t{len(assets)} assets\t{n_snap} snapshots\t{sum(assets.values()):,} bytes")
        return 0
    except (ArchiveError, OSError) as e:
        error(f"{a.cmd} {a.program}/{a.lane}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
