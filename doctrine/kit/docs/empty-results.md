# Empty results

An empty list, a zero or the word "none" can mean two things. Either the sources were read and held
nothing, or they could not be read. A reader who sees only "no alerts" cannot tell which, and missing data then looks
like calm. Every program says which it is, in the same words.

## The rule

1. An empty list shows one of the four sentences below. They name what was looked for, the sources, and when each
   source was last read.
2. A count shows 0 only in the state `nothing_found`. Otherwise it shows a dash and the state's label.
3. Times are stored in UTC. The page shows them in the reader's time zone, with the zone named.

## The four states

| State | Label | When it applies | Sentence |
|---|---|---|---|
| `nothing_found` | Nothing found | Every source was read and nothing matched | A check of IODA and OONI (last read 30 Dec 2026, 05:46 UTC) found no country outages. |
| `partly_read` | Some sources not read | Nothing matched, but at least one source has no current data | A check of IODA (last read 30 Dec 2026, 05:46 UTC) found no country outages, but there are no current data from OONI (last read 29 Dec 2026, 14:00 UTC). |
| `not_read` | No current data | No source has current data | There are no current data from OONI (last read 29 Dec 2026, 14:00 UTC), so blocked sites could not be checked. |
| `not_covered` | Not covered | No source for this place or topic | No source that this program reads covers flight restrictions in Oman. |

The last three always continue with "An empty list here does not mean that nothing happened." The wording is kept in
[`vocab/empty_results.json`](../vocab/empty_results.json).

The state comes from the feed header's `health` ([feed contract](feed-contract-v2.md)). A source counts as read when
its `state` is `fresh`, `late` or `up`, it has a `last_ok` time, and the program checked it in the last 48 hours. The
last condition catches a page whose build has stopped. Unlike the [history log](history-log.md), this rule does not
require a good read on this run, so a source read once a day speaks for a list between two readings.

## Worked example

A page lists the ground stops on the FAA's status page, which last answered on 28 December at 14:00 UTC. The wrong
text is "No ground stops." The right text is "There are no current data from the FAA's status page (last read 28 Dec
2026, 14:00 UTC), so ground stops could not be checked. An empty list here does not mean that nothing happened."

## Using the function

```js
import { emptyResult } from "./tic-doctrine.js";
if (!stops.length) {
  box.innerHTML = emptyResult(feed.health, { "faa-nas-status": "the FAA's status page" }, "ground stops").html;
  TicTime.renderAll(box);   // shows the times in the reader's own zone
}
```

```python
from tic_doctrine import empty
page += empty.result(feed["health"], {"faa-nas-status": "the FAA's status page"}, "ground stops")["html"]
```

The second argument maps each lane in `health` to a name that a reader knows, and is empty when no source covers the
topic. The third is a phrase that follows "found no". Both functions also take the current time and a limit other than
48 hours. The result holds `state`, `label`, `sentence` (plain text), `html` (escaped, with the attribute
`data-empty-state`), and the lanes in `read` and `not_read`. A JSON file can carry it as its `empty_state` member.

## Running the test

Add this line to CI after the build:

```
python doctrine/kit/tic.py empty site
```

An error means that the file itself shows the fault, and the command exits with 1. A warning means that a person has to
look.

| Finding | Result | Reason |
|---|---|---|
| A feed or JSON file with an empty `features` or `items` list and no `health` state for its sources | Error | It does not say whether they were read |
| A stated `nothing_found` beside a source that the same file marks stale, failing or never read | Error | The file contradicts itself |
| A `data-empty-state` value outside the four | Error | It is a spelling mistake |
| Text in an element of class `empty` with no `data-empty-state` (pages that opt in) | Error | The page has promised to state it |
| A path with no JSON or HTML file, or a file that cannot be parsed | Error | A check that saw nothing must not pass |
| A paragraph, list item or full-width cell that says only "None" (pages that opt in) | Warning | It can be a plain value |
| A stated `nothing_found` with no source and no health record | Warning | Nothing can confirm it |

A page opts in with `data-empty-check` on any element, such as `<html data-empty-check>`.

## Limits

- The linter does not apply this rule, so a build does not change until the program adds the command.
- A list that a script fills is empty in the built HTML. Test it on a copy of the page saved from the browser.
- JSON Feed files and `ended.geojson` are skipped, because they have no place for a health record.
- The command cannot see that a zero in a tile rests on a failed source.
