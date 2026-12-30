"""Empty results: keep "nothing found" apart from "could not see" (kit 0.6.49, docs/empty-results.md).

    python doctrine/kit/tic.py empty <files or folders>

result() reads the feed header's `health` for the sources a list depends on and returns one of four states with its
standard sentence: nothing_found, partly_read, not_read or not_covered. The wording is in vocab/empty_results.json,
and emptyResult() in js/tic-doctrine.js gives the same words.

A source counts as read when its own state is fresh, late or up, it has a last good read, and the program checked it
within max_age_hours. The history log asks a narrower question, whether the source was read on this very run, because
it ends items; a source that a program reads once a day can still speak for a list between two readings.

The command checks files that are already built. It prints errors and warnings and exits with 1 on any error:

- error    a feed or JSON file whose item list is empty and that gives no health state for its sources
- error    a file that states "nothing found" beside a source that the same file marks stale, failing or never read
- error    a page that opts in (data-empty-check on any element) with an element of class "empty" that shows text and
           has no data-empty-state; on any page, a data-empty-state value that is not one of the four states
- error    a path with no JSON or HTML file, or a file that cannot be parsed: a check that saw nothing must not pass
- warning  on a page that opts in, an element that says only "None" or "Nothing found" and has no data-empty-state
- warning  a stated "nothing found" that names no source, in a file with no health record
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
from pathlib import Path

from . import contract, vocab

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
JSON_TYPES, HTML_TYPES = {".json", ".geojson"}, {".html", ".htm"}
SKIP_DIRS = {".git", "node_modules", "__pycache__"}


def _v() -> dict:
    return vocab.load("empty_results")


def states() -> dict:
    """The four states: {id: {id, label, meaning, sentence}}."""
    return {s["id"]: s for s in _v()["states"]}


# ---------------------------------------------------------------- the state and its sentence

def _entry(health, lane) -> dict:
    e = health.get(lane) if isinstance(health, dict) else None
    return e if isinstance(e, dict) else {}


def _answered(entry: dict) -> bool:
    """The program's own verdict on a source: it answered with data current for its cadence."""
    return entry.get("state") in _v()["read_states"] and contract.parse_utc(entry.get("last_ok")) is not None


def _join(parts: list) -> str:
    return " and ".join(p for p in (", ".join(parts[:-1]), parts[-1]) if p) if parts else ""


def _time(iso: str, markup: bool) -> str:
    """A UTC time in words; as markup, a <time> element that the page's tic-time.js shows in the viewer's own zone."""
    d = contract.parse_utc(iso)
    text = f"{d.day} {MONTHS[d.month - 1]} {d.year}, {d:%H:%M} UTC"
    return f'<time datetime="{iso}" data-tic="datetime" data-tic-year>{text}</time>' if markup else text


def _sources(lanes: list, names: dict, health, markup: bool) -> str:
    """"IODA and OONI (last read 30 Dec 2026, 05:45 UTC)": the sources in order, those with one note sharing it."""
    notes, groups = _v()["source_notes"], {}
    for lane in lanes:
        e = _entry(health, lane)
        ok = e.get("last_ok")
        if contract.parse_utc(ok) is None:
            note = said = notes["never"]
        else:
            kind = notes["old_data" if e.get("state") == "stale" and ok == e.get("checked_at") else "read"]
            note, said = kind.format(time=_time(ok, False)), kind.format(time=_time(ok, markup))
        groups.setdefault(note, (said, []))[1].append(escape(names[lane]) if markup else names[lane])
    return _join([f"{_join(group)} ({said})" for said, group in groups.values()])


def result(health, lanes, what: str, now=None, max_age_hours: float | None = None) -> dict:
    """What an empty list means, from the feed header's `health`.

    health  the feed header's health member, {lane: {state, checked_at, last_ok, ...}}
    lanes   the sources the list depends on: {lane: the name a reader knows}, or a list of lane ids. None or an empty
            list means that the program reads no source for this place or topic (not_covered)
    what    what was looked for, as a phrase that follows "found no": "ground stops", "flight restrictions in Oman"
    now     the current time, a datetime or ISO 8601 UTC text (default: the clock)
    max_age_hours  how long after its last check the record still speaks for the source (default 48)

    Returns {state, label, sentence, html, looked_for, read, not_read}. `read` and `not_read` map each lane to its
    last good read in UTC (null for none). `sentence` gives times in UTC; `html` is the same sentence in a
    <p class="empty" data-empty-state="..."> with <time> elements."""
    if not isinstance(what, str) or not what.strip():
        raise ValueError("say what was looked for, such as 'ground stops'")
    lanes = [lanes] if isinstance(lanes, str) else lanes or []
    names = {k: str((lanes[k] if isinstance(lanes, dict) else None) or k) for k in lanes}
    at = contract.parse_utc(now) if isinstance(now, str) else now or datetime.now(timezone.utc)
    if at is None:
        raise ValueError(f"now={now!r} is not ISO 8601 UTC ending in Z")
    limit = timedelta(hours=_v()["max_age_hours"] if max_age_hours is None else max_age_hours)
    read, not_read = {}, {}
    for lane in names:
        e = _entry(health, lane)
        ok = e.get("last_ok") if contract.parse_utc(e.get("last_ok")) else None
        checked = contract.parse_utc(e.get("checked_at"))
        good = _answered(e) and checked is not None and at - checked <= limit
        (read if good else not_read)[lane] = ok
    state = ("not_covered" if not names else "nothing_found" if not not_read else
             "partly_read" if read else "not_read")
    s = states()[state]

    def say(markup: bool) -> str:
        return s["sentence"].format(what=escape(what.strip()) if markup else what.strip(),
                                    read=_sources(list(read), names, health, markup),
                                    not_read=_sources(list(not_read), names, health, markup))

    return {"state": state, "label": s["label"], "sentence": say(False),
            "html": f'<p class="empty" {_v()["attribute"]}="{state}">{say(True)}</p>',
            "looked_for": what.strip(), "read": read, "not_read": not_read}


# ---------------------------------------------------------------- the check: JSON files

def _items(doc):
    """A file's item list: a feed's `features`, a JSON object's `items`, or the file itself when it is a list. None
    for a file with no item list, and for two formats that have no place for a health record: a JSON Feed and the
    history log's list of ended items."""
    if isinstance(doc, list):
        return doc
    if not isinstance(doc, dict) or str(doc.get("version")).startswith("https://jsonfeed.org/") \
            or str(doc.get("format")).startswith("tic-history/"):
        return None
    return next((doc[k] for k in ("features", "items") if isinstance(doc.get(k), list)), None)


def _claims(node, health=None):
    """Every object in a file that states an empty result, with the nearest health record above it."""
    if isinstance(node, dict):
        health = node["health"] if isinstance(node.get("health"), dict) else health
        if node.get("state") in ("nothing_found", "partly_read"):
            yield node, health
    for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
        yield from _claims(child, health)


def check_json(doc) -> list[tuple[str, str]]:
    """(severity, message) for one parsed JSON file."""
    out = []
    head = doc if isinstance(doc, dict) else {}
    items, health, stated = _items(doc), head.get("health"), head.get("empty_state")
    stated = stated if isinstance(stated, dict) else {}
    speaks = stated.get("state") in ("not_read", "not_covered") or bool(stated.get("read"))
    if items == [] and not (speaks and stated.get("state") in states()):
        if not isinstance(health, dict) or not health:
            out.append(("error", "the item list is empty and the file has no health record, so a reader cannot tell "
                                 "whether its sources were read"))
        else:
            blank = [k for k in health if _entry(health, k).get("state") not in vocab.enum("health_state")]
            if blank:
                out.append(("error", "the item list is empty and the health record gives no state for "
                                     + _join(blank)))
    for claim, record in _claims(doc):
        named = [k for part in ("read", "not_read") for k in claim.get(part) or []]
        if not named and not record:
            out.append(("warning", f"an object states {claim['state']} and names no source, so it was not checked"))
        if not record:
            continue
        lanes = named or list(record)
        unread = [k for k in lanes if not _answered(_entry(record, k))]
        if unread and (claim["state"] == "nothing_found" or len(unread) == len(lanes)):
            why = _join([f"{k} ({_entry(record, k).get('state') or 'not in the health record'})" for k in unread])
            out.append(("error", f"an object states {claim['state']}, but the same file's health record marks {why}"))
    return out


# ---------------------------------------------------------------- the check: built pages

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
NOT_SHOWN = {"script", "style", "template", "noscript", "title"}
SAME_ENDS = {"p": {"p"}, "li": {"li"}, "td": {"td", "th"}, "th": {"td", "th"}}   # a new one closes the one before it
# A paragraph, list item, box or full-width table cell that says only this is very likely an empty result. It can also
# be a plain value, so it is a warning, and an ordinary table cell is left alone.
BARE = re.compile(r"(none|nothing)( (found|here|listed|recorded|reported|to show|today|now|yet|at present))?\.?|"
                  r"no (results?|data|items?|entries|records?|matches|alerts?|events?)( found)?\.?", re.I)


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.opted_in, self.open, self.found, self.unknown = False, [], [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.opted_in |= _v()["page_opt_in"] in a
        if self.open and self.open[-1]["tag"] in SAME_ENDS.get(tag, ()):
            self.handle_endtag(self.open[-1]["tag"])
        up = self.open[-1] if self.open else {"skip": False, "above": False}
        stated = _v()["attribute"] in a
        if stated:
            if a[_v()["attribute"]] not in states():
                self.unknown.append((self.getpos()[0], a[_v()["attribute"]]))
            for e in self.open:
                e["inside"] = True
        if tag not in VOID:
            # A message that is itself hidden waits for a script. One inside a hidden panel, such as a closed tab, is
            # read, because the reader sees it on opening the tab.
            shown = "hidden" not in a
            self.open.append({"tag": tag, "line": self.getpos()[0], "text": [], "above": stated or up["above"],
                              "inside": False, "skip": up["skip"] or tag in NOT_SHOWN, "told": False,
                              "block": shown and (tag in ("p", "li", "div") or tag == "td" and "colspan" in a),
                              "empty": shown and "empty" in (a.get("class") or "").split()})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.open and self.open[-1]["tag"] == tag:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.open and not self.open[-1]["skip"]:
            self.open[-1]["text"].append(data)

    def handle_endtag(self, tag):
        if not any(e["tag"] == tag for e in self.open):
            return
        while self.open:
            e = self.open.pop()
            text = "".join(e["text"])
            if self.open:
                self.open[-1]["text"].append(text)
            text = " ".join(text.split())
            if text and not (e["above"] or e["inside"] or e["skip"]):
                if e["empty"]:
                    self.found.append(("error", e["line"], text))
                elif e["block"] and not e["told"] and BARE.fullmatch(text):
                    self.found.append(("warning", e["line"], text))
                    for up in self.open:
                        up["told"] = True
            if e["tag"] == tag:
                break


def check_html(text: str) -> tuple[list[tuple[str, str]], bool]:
    """([(severity, message)], whether the page opted in) for one built page."""
    page = _Page()
    page.feed(text)
    page.close()
    while page.open:
        page.handle_endtag(page.open[-1]["tag"])
    attr = _v()["attribute"]
    out = [("error", f"line {n}: {attr}={value!r} is not one of {', '.join(states())}") for n, value in page.unknown]
    if page.opted_in:
        out += [(sev, f"line {n}: {said[:80]!r} has no {attr}, so a reader cannot tell whether the source was read")
                for sev, n, said in sorted(page.found, key=lambda f: f[1])]
    return out, page.opted_in


# ---------------------------------------------------------------- command line

def _files(paths) -> tuple[list[Path], list[str]]:
    """The JSON and HTML files under each path, and the paths that hold none."""
    out, barren = [], []
    for p in map(Path, paths):
        got = [p] if p.is_file() else sorted(
            f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in JSON_TYPES | HTML_TYPES
            and not SKIP_DIRS & set(f.relative_to(p).parts))
        out += got
        if not got:
            barren.append(str(p))
    return out, barren


def check_paths(paths) -> dict:
    """{"errors": [...], "warnings": [...], "json": n, "pages": n, "opted_in": n} for files and folders."""
    rep = {"error": [], "warning": [], "json": 0, "pages": 0, "opted_in": 0}
    files, barren = _files(paths)
    rep["error"] += [f"{p}: no JSON or HTML file was found, so nothing was checked" for p in barren]
    for f in files:
        raw = f.read_text(encoding="utf-8-sig", errors="replace")
        found = []
        if f.suffix.lower() in HTML_TYPES:
            rep["pages"] += 1
            if _v()["attribute"] in raw or _v()["page_opt_in"] in raw:
                found, opted_in = check_html(raw)
                rep["opted_in"] += opted_in
        else:
            rep["json"] += 1
            try:
                found = check_json(json.loads(raw))
            except (ValueError, RecursionError) as e:
                found = [("error", f"not readable as JSON, so it was not checked: {e}")]
        for sev, msg in found:
            rep[sev].append(f"{f}: {msg}")
    return {"errors": rep["error"], "warnings": rep["warning"], **{k: rep[k] for k in ("json", "pages", "opted_in")}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tic empty", description="Check that every empty list says whether its sources "
                                                               "were read (docs/empty-results.md).")
    ap.add_argument("paths", nargs="+", help="built feeds, JSON files and pages, or folders of them")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a Windows console cannot print every page's text; never crash on it
        sys.stdout.reconfigure(errors="replace")
    rep = check_paths(a.paths)
    for kind in ("errors", "warnings"):
        for line in rep[kind]:
            print(f"empty: {kind[:-1]}: {line}")
    print(f"empty: {rep['json']} JSON files and {rep['pages']} pages read ({rep['opted_in']} pages opted in): "
          f"{len(rep['errors'])} errors, {len(rep['warnings'])} warnings")
    return 1 if rep["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
