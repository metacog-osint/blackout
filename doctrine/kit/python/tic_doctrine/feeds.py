"""Feeds: Atom and JSON Feed files a reader can subscribe to, built from a program's tic-feed/2 feed. Standard
library only.

    python doctrine/kit/tic.py feeds site/data/feed.geojson --site https://orbit.theintelligence.company \\
        --out site/feeds [--title Orbit] [--by kind=id:2] [--by countries] \\
        [--view changes=id:2=relocation,maneuver] [--known kind=relocation,maneuver] [--min-tier anomaly]
    python doctrine/kit/tic.py feeds --check site/feeds

Each run writes, under --out:

- feed.xml (Atom 1.0) and feed.json (JSON Feed 1.1): every item in the feed;
- <view>.xml and <view>.json for each --view NAME=KEY=v1,v2: the items whose KEY has one of those values;
- <group>/<value>.xml and .json for each --by [GROUP=]KEY: one pair per value of KEY, such as one per region or
  per kind of item. --known GROUP=v1,v2 writes those values' files even when no item has them this run, so a
  reader's subscription never breaks;
- index.json (format tic-feeds/1): every file written, with its title and entry count, for the page's Subscribe
  link and for the sitecheck.

KEY is an item property (`countries`, `region`, a dotted path such as `measures.zone`; a list gives each of its
values) or `id:N`, the Nth colon-separated part of the item's subject_id, else its id (`id:2` of
`orbit:relocation:41745:2026-08-31` is `relocation`).

One entry per item and status. The status is the item's tier and response_stage (--status-key adds others, such as
`direction`), the same fields the history log (tic-history/1) counts as a change. An item that appears is a new
entry; when its level moves it gets a new entry, so a reader sees the move; an edit with no move updates the same
entry. Nothing is kept between runs: the entry id is made from the item's subject_id (else its id) and its status.
The entry's time is the item's last_change_at, else its event_start, else its published_at.
It opens the item's visual, else the item's link, else its first source with an address, else the home page.

Entries say what the item is, in the program's own words: its title and summary as published, its kind and tier,
and for a judgment its probability, likelihood term and confidence exactly as the item states them, never
reworded. The feed's rights line is the program's own licence line."""
import argparse
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

from .contract import web_address

FORMAT = "tic-feeds/1"
ATOM_NS = "http://www.w3.org/2005/Atom"
JSONFEED_VERSION = "https://jsonfeed.org/version/1.1"
STATUS_KEYS = ("tier", "response_stage")
TIER_RANK = {"routine": 0, "anomaly": 1, "warning": 2}
LIMIT = 100
TAG_YEAR = "2026"
TIER_WORDS = {"routine": "routine",
              "anomaly": "anomaly (unusual against this program's own baseline; not a warning)",
              "warning": "warning"}
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


# ---------------------------------------------------------------- small helpers

def _t(s) -> datetime | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean(v) -> str:
    """Text safe for XML 1.0: control characters a parser refuses are dropped."""
    return _BAD_XML.sub("", str(v))


def _x(v) -> str:
    return html.escape(_clean(v), quote=False)


def _xa(v) -> str:
    return html.escape(_clean(v), quote=True)


def slug(v) -> str:
    """A file-name part: lower case, letters and digits, runs of anything else as one hyphen."""
    s = re.sub(r"[^a-z0-9]+", "-", str(v).lower()).strip("-")
    return s or "none"


def values(feature: dict, key: str) -> list[str]:
    """The values of KEY on an item, as strings: an item property (dotted path allowed; a list gives each member) or
    id:N, the Nth colon-separated part of its subject_id, else its id."""
    p = (feature or {}).get("properties") or {}
    if key.startswith("id:"):
        try:
            n = int(key[3:])
        except ValueError:
            return []
        parts = str(p.get("subject_id") or p.get("id") or "").split(":")
        return [parts[n - 1]] if 0 < n <= len(parts) and parts[n - 1] else []
    v = p
    for part in key.split("."):
        v = v.get(part) if isinstance(v, dict) else None
    if v is None or v == "" or isinstance(v, dict):
        return []
    if isinstance(v, list):
        return [str(x) for x in v if x is not None and x != "" and not isinstance(x, (dict, list))]
    return [str(v)]


def status(p: dict, keys=STATUS_KEYS) -> list[str]:
    return [str(p.get(k)) for k in keys if p.get(k) not in (None, "")]


def entry_time(p: dict) -> datetime | None:
    for k in ("last_change_at", "event_start", "published_at"):
        dt = _t(p.get(k))
        if dt:
            return dt
    return None


def host(site: str) -> str:
    return urlsplit(site).hostname or "theintelligence.company"


# ---------------------------------------------------------------- entries

def entry_url(props: dict, site: str) -> str:
    """The page an entry opens: the item's visual, its `link`, the first source with an address, or the home page."""
    vis = props.get("visual")
    urls = [vis.get("url") if isinstance(vis, dict) else None, props.get("link")]
    urls += [s.get("url") for s in props.get("sources") or [] if isinstance(s, dict)]
    return next((u for u in urls if web_address(u)), site.rstrip("/") + "/")


def entry(feature: dict, site: str, status_keys=STATUS_KEYS) -> dict | None:
    """One feed entry for an item, or None for an item with no id or no time."""
    p = (feature or {}).get("properties") or {}
    key = p.get("subject_id") or p.get("id")
    when = entry_time(p)
    if not key or not when:
        return None
    st = status(p, status_keys)
    eid = f"tag:{host(site)},{TAG_YEAR}:" + quote(str(key), safe=":-._~@") + "".join(
        "/" + quote(s, safe=":-._~") for s in st)
    url = entry_url(p, site)
    title = str(p.get("title") or key)
    summary = str(p.get("summary") or "")
    facts = [f"Kind: {p.get('kind') or 'observation'}.", f"Tier: {TIER_WORDS.get(p.get('tier'), p.get('tier') or 'routine')}."]
    if p.get("response_stage"):
        facts.append(f"Stage: {p['response_stage']}.")
    for k in status_keys:
        if k not in STATUS_KEYS and p.get(k) not in (None, ""):
            facts.append(f"{k.replace('_', ' ').capitalize()}: {p[k]}.")
    if p.get("last_change"):
        facts.append(f"Last change: {p['last_change']}.")
    if p.get("probability") is not None:
        judged = f"Probability {p['probability']}"
        if p.get("likelihood_term"):
            judged += f" ({p['likelihood_term']})"
        if p.get("confidence"):
            judged += f"; confidence {p['confidence']}"
        facts.append(judged + ".")
    elif p.get("confidence"):
        facts.append(f"Confidence {p['confidence']}.")
    pubs = []
    for s in p.get("sources") or []:
        name = (s or {}).get("publisher") or (s or {}).get("title")
        if name and name not in pubs:
            pubs.append(str(name))
    tags = [t for t in [p.get("tier"), p.get("kind")] + values(feature, "id:2") if t]
    content = (f"<p>{_x(summary)}</p>" if summary else "") + f"<p>{_x(' '.join(facts))}</p>"
    if pubs:
        content += f"<p>Sources: {_x(', '.join(pubs))}.</p>"
    content += f'<p><a href="{_xa(url)}">{_x(url)}</a></p>'
    return {"id": eid, "key": key, "status": st, "url": url, "title": title, "summary": summary,
            "content_html": content, "updated": when, "tags": list(dict.fromkeys(tags)), "feature": feature}


def entries(feed: dict, site: str, status_keys=STATUS_KEYS, min_tier: str | None = None) -> list[dict]:
    """Every item's entry, newest first. min_tier leaves out items below that tier."""
    floor = TIER_RANK.get(min_tier or "routine", 0)
    out, seen = [], set()
    for f in (feed or {}).get("features") or []:
        p = (f or {}).get("properties") or {}
        if TIER_RANK.get(p.get("tier"), 0) < floor:
            continue
        e = entry(f, site, status_keys)
        if e and e["id"] not in seen:
            seen.add(e["id"])
            out.append(e)
    out.sort(key=lambda e: (e["updated"], e["id"]), reverse=True)
    return out


# ---------------------------------------------------------------- writers

def atom(es: list[dict], *, site: str, path: str, title: str, subtitle: str, author: str, rights: str | None,
         fallback_updated: datetime) -> str:
    base = site.rstrip("/")
    updated = max((e["updated"] for e in es), default=fallback_updated)
    fid = f"tag:{host(site)},{TAG_YEAR}:" + quote(path.rsplit(".", 1)[0], safe="/-._~")
    out = ['<?xml version="1.0" encoding="utf-8"?>', f'<feed xmlns="{ATOM_NS}">',
           f"  <id>{_x(fid)}</id>", f"  <title>{_x(title)}</title>", f"  <subtitle>{_x(subtitle)}</subtitle>",
           f'  <link rel="self" type="application/atom+xml" href="{_xa(base + "/" + path)}"/>',
           f'  <link rel="alternate" type="text/html" href="{_xa(base + "/")}"/>',
           f"  <updated>{_stamp(updated)}</updated>", f"  <author><name>{_x(author)}</name></author>"]
    if rights:
        out.append(f"  <rights>{_x(rights)}</rights>")
    for e in es:
        out += ["  <entry>", f"    <id>{_x(e['id'])}</id>", f"    <title>{_x(e['title'])}</title>",
                f'    <link rel="alternate" type="text/html" href="{_xa(e["url"])}"/>',
                f"    <updated>{_stamp(e['updated'])}</updated>"]
        out += [f'    <category term="{_xa(t)}"/>' for t in e["tags"]]
        if e["summary"]:
            out.append(f"    <summary>{_x(e['summary'])}</summary>")
        out += [f'    <content type="html">{_x(e["content_html"])}</content>', "  </entry>"]
    out.append("</feed>")
    return "\n".join(out) + "\n"


def jsonfeed(es: list[dict], *, site: str, path: str, title: str, subtitle: str, author: str) -> dict:
    base = site.rstrip("/")
    return {"version": JSONFEED_VERSION, "title": title, "description": subtitle, "home_page_url": base + "/",
            "feed_url": base + "/" + path, "authors": [{"name": author, "url": base + "/"}], "language": "en",
            "items": [{"id": e["id"], "url": e["url"], "title": e["title"], "content_html": e["content_html"],
                       **({"summary": e["summary"]} if e["summary"] else {}),
                       "date_published": _stamp(e["updated"]), "date_modified": _stamp(e["updated"]),
                       "tags": e["tags"]} for e in es]}


def _spec(text: str) -> tuple[str, str]:
    """NAME=KEY or KEY (the name is then the key's own slug; id:N is named kind for N=2, else idN)."""
    if "=" in text and not text.startswith("id:"):
        name, key = text.split("=", 1)
        return slug(name), key
    return ("kind" if text == "id:2" else slug(text.replace(":", ""))), text


def build(feed: dict, out: Path, *, site: str, title: str | None = None, by: list | None = None,
          views: list | None = None, known: dict | None = None, status_keys=STATUS_KEYS,
          min_tier: str | None = None, limit: int = LIMIT) -> dict:
    """Write every feed file under `out` and return the index (also written as index.json).
    by: [(group name, key)]; views: [(view name, key, [values])]; known: {group name: [values]}."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    program = feed.get("program") or "program"
    title = title or program.capitalize()
    author = f"{title}, The Intelligence Company"
    rights = feed.get("licence")
    fallback = _t(feed.get("generated_at")) or datetime.now(timezone.utc)
    rel = out.name                       # the files are served at <site>/<out's own folder name>/...
    every = entries(feed, site, status_keys, min_tier)
    index = {"format": FORMAT, "program": program, "generated_at": _stamp(fallback), "feeds": []}

    def write(sub: str, es: list[dict], ftitle: str, subtitle: str, **meta):
        es = es[:limit]
        for ext in ("xml", "json"):
            path = f"{rel}/{sub}.{ext}"
            target = out / f"{sub}.{ext}"
            target.parent.mkdir(parents=True, exist_ok=True)
            if ext == "xml":
                text = atom(es, site=site, path=path, title=ftitle, subtitle=subtitle, author=author, rights=rights,
                            fallback_updated=fallback)
            else:
                text = json.dumps(jsonfeed(es, site=site, path=path, title=ftitle, subtitle=subtitle, author=author),
                                  ensure_ascii=False, indent=1) + "\n"
            target.write_text(text, encoding="utf-8", newline="\n")
            index["feeds"].append({"path": path, "type": "atom" if ext == "xml" else "json", "title": ftitle,
                                   "entries": len(es), **meta})

    write("feed", every, f"{title}: new items and level changes",
          f"Each new item {title} publishes, and each change in its level, from its public feed.")
    for name, key, wanted in views or []:
        want = set(wanted)
        es = [e for e in every if want & set(values(e["feature"], key))]
        write(slug(name), es, f"{title}: {name.replace('-', ' ')}",
              f"{title} items: {', '.join(wanted)}.", view=slug(name))
    for name, key in by or []:
        groups: dict[str, list] = {v: [] for v in (known or {}).get(name, [])}
        for e in every:
            for v in values(e["feature"], key):
                groups.setdefault(v, []).append(e)
        used = {}
        for v in sorted(groups):
            s = slug(v)
            if s in used:           # two values with one slug share a file
                continue
            used[s] = v
            write(f"{name}/{s}", [e for e in every if any(slug(x) == s for x in values(e["feature"], key))],
                  f"{title}: {v}", f"{title} items, {name} {v}.", group=name, value=v)
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                                    newline="\n")
    return index


# ---------------------------------------------------------------- page links

def alternate_links(index: dict, site: str, main_only: bool = True) -> str:
    """<link rel="alternate"> tags for a page's head: the main feed pair and each view (not each group, by default)."""
    base = site.rstrip("/")
    tags = []
    for f in index.get("feeds") or []:
        if main_only and "group" in f:
            continue
        kind = "application/atom+xml" if f["type"] == "atom" else "application/feed+json"
        tags.append(f'<link rel="alternate" type="{kind}" title="{_xa(f["title"])}" href="{_xa(base + "/" + f["path"])}">')
    return "\n".join(tags)


def subscribe_html(index: dict, site: str) -> str:
    """A list of every feed, for a Subscribe section: the Atom file linked by its title, its JSON Feed beside it."""
    base = site.rstrip("/")
    pairs: dict[str, dict] = {}
    for f in index.get("feeds") or []:
        pairs.setdefault(f["path"].rsplit(".", 1)[0], {})[f["type"]] = f
    rows = []
    for stem, pair in pairs.items():
        a, j = pair.get("atom"), pair.get("json")
        head = a or j
        links = []
        if a:
            links.append(f'<a href="{_xa(base + "/" + a["path"])}">{_x(head["title"])}</a> (Atom)')
        if j:
            links.append(f'<a href="{_xa(base + "/" + j["path"])}">JSON Feed</a>')
        rows.append(f"<li>{', '.join(links)}: {head['entries']} entries</li>")
    return "<ul class=\"tic-feeds\">\n" + "\n".join(rows) + "\n</ul>"


# ---------------------------------------------------------------- checks

def check_atom(text: str) -> list[str]:
    """Problems with an Atom document (RFC 4287): what a reader needs to subscribe and to tell entries apart."""
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError as e:
        return [f"not well-formed XML: {e}"]
    a = "{%s}" % ATOM_NS
    if root.tag != a + "feed":
        return [f"root element is {root.tag}, not an Atom feed"]
    bad = []

    def need(el, name, where):
        found = el.find(a + name)
        if found is None or not (found.text or "").strip():
            bad.append(f"{where}: no {name}")
        return found

    for name in ("id", "title", "updated"):
        need(root, name, "feed")
    u = root.find(a + "updated")
    if u is not None and u.text and not _RFC3339.match(u.text.strip()):
        bad.append(f"feed: updated {u.text!r} is not an RFC 3339 time")
    if not any(l.get("rel") == "self" for l in root.findall(a + "link")):
        bad.append("feed: no link rel=self")
    feed_author = root.find(a + "author") is not None
    ids = set()
    for i, e in enumerate(root.findall(a + "entry")):
        where = f"entry {i + 1}"
        for name in ("id", "title", "updated"):
            need(e, name, where)
        eid = (e.findtext(a + "id") or "").strip()
        if eid in ids:
            bad.append(f"{where}: id {eid} repeated")
        ids.add(eid)
        eu = (e.findtext(a + "updated") or "").strip()
        if eu and not _RFC3339.match(eu):
            bad.append(f"{where}: updated {eu!r} is not an RFC 3339 time")
        if e.find(a + "content") is None and not any(
                (l.get("rel") or "alternate") == "alternate" for l in e.findall(a + "link")):
            bad.append(f"{where}: neither content nor an alternate link")
        if not feed_author and e.find(a + "author") is None:
            bad.append(f"{where}: no author, and the feed has none")
    return bad


def check_jsonfeed(doc) -> list[str]:
    """Problems with a JSON Feed 1.1 document."""
    if not isinstance(doc, dict):
        return ["not a JSON object"]
    bad = []
    if doc.get("version") != JSONFEED_VERSION:
        bad.append(f"version is {doc.get('version')!r}, not {JSONFEED_VERSION}")
    if not doc.get("title"):
        bad.append("no title")
    items = doc.get("items")
    if not isinstance(items, list):
        return bad + ["items is not a list"]
    ids = set()
    for i, it in enumerate(items):
        where = f"item {i + 1}"
        if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not it["id"]:
            bad.append(f"{where}: id missing or not a string")
            continue
        if it["id"] in ids:
            bad.append(f"{where}: id {it['id']} repeated")
        ids.add(it["id"])
        if not (it.get("content_html") or it.get("content_text")):
            bad.append(f"{where}: neither content_html nor content_text")
        for k in ("date_published", "date_modified"):
            if k in it and not _RFC3339.match(str(it[k])):
                bad.append(f"{where}: {k} {it[k]!r} is not an RFC 3339 time")
    return bad


def check_dir(out: Path) -> list[str]:
    """Problems with a folder of feeds: index.json present and every file it lists there and valid."""
    out = Path(out)
    idx = out / "index.json"
    if not idx.exists():
        return [f"{idx}: missing"]
    index = json.loads(idx.read_text(encoding="utf-8"))
    if index.get("format") != FORMAT:
        return [f"{idx}: format is {index.get('format')!r}, not {FORMAT}"]
    bad = []
    for f in index.get("feeds") or []:
        path = out / f["path"].split("/", 1)[1]
        if not path.exists():
            bad.append(f"{f['path']}: listed in index.json, not written")
            continue
        text = path.read_text(encoding="utf-8")
        if f["type"] == "atom":
            probs = check_atom(text)
        else:
            try:
                probs = check_jsonfeed(json.loads(text))
            except ValueError as e:
                probs = [f"not JSON: {e}"]
        bad += [f"{f['path']}: {p}" for p in probs]
    return bad


# ---------------------------------------------------------------- command line

def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tic.py feeds", description="Atom and JSON Feed files from a tic-feed/2 feed.")
    ap.add_argument("feed", nargs="?", help="the feed just built (a tic-feed/2 FeatureCollection)")
    ap.add_argument("--site", help="the site's address, e.g. https://orbit.theintelligence.company")
    ap.add_argument("--out", default="site/feeds", help="folder to write; served at <site>/<its name>/ (default: "
                                                         "site/feeds)")
    ap.add_argument("--title", help="the program's name in feed titles (default: the feed's program id)")
    ap.add_argument("--by", action="append", default=[], metavar="[GROUP=]KEY",
                    help="one feed per value of KEY under GROUP/, e.g. kind=id:2 or region; repeat as needed")
    ap.add_argument("--view", action="append", default=[], metavar="NAME=KEY=V1,V2",
                    help="a feed NAME of the items whose KEY is one of the values; repeat as needed")
    ap.add_argument("--known", action="append", default=[], metavar="GROUP=V1,V2",
                    help="values of a --by group to write even when no item has them this run")
    ap.add_argument("--status-key", action="append", default=[], metavar="PROPERTY",
                    help="a property whose change makes a new entry, beside tier and response_stage")
    ap.add_argument("--min-tier", choices=sorted(TIER_RANK, key=TIER_RANK.get), help="leave out lower tiers")
    ap.add_argument("--limit", type=int, default=LIMIT, help=f"entries per file (default {LIMIT})")
    ap.add_argument("--check", metavar="DIR", help="check a folder of feeds written earlier and exit")
    a = ap.parse_args(argv)
    if a.check:
        bad = check_dir(Path(a.check))
        for b in bad:
            print(f"feeds: {b}")
        print(f"feeds: {a.check} {'has ' + str(len(bad)) + ' problems' if bad else 'valid'}")
        return 1 if bad else 0
    if not a.feed or not a.site:
        ap.error("a feed and --site are needed (or --check DIR)")
    feed = json.loads(Path(a.feed).read_text(encoding="utf-8"))
    by = [_spec(s) for s in a.by]
    views = []
    for v in a.view:
        parts = v.split("=", 2)
        if len(parts) != 3 or not parts[2]:
            ap.error(f"--view {v!r}: give NAME=KEY=V1,V2")
        views.append((parts[0], parts[1], [x for x in parts[2].split(",") if x]))
    known = {}
    for k in a.known:
        name, _, vals = k.partition("=")
        known.setdefault(slug(name), []).extend(x for x in vals.split(",") if x)
    index = build(feed, Path(a.out), site=a.site, title=a.title, by=by, views=views, known=known,
                  status_keys=STATUS_KEYS + tuple(a.status_key), min_tier=a.min_tier, limit=a.limit)
    bad = check_dir(Path(a.out))
    for b in bad:
        print(f"feeds: {b}")
    main_n = next((f["entries"] for f in index["feeds"] if f["path"].endswith("/feed.xml")), 0)
    print(f"feeds: {len(index['feeds'])} files, {main_n} entries in the main feed -> {a.out}"
          + (f"; {len(bad)} problems" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
