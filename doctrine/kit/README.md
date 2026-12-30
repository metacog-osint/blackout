# tic-doctrine

tic-doctrine holds the analytic rules shared by The Intelligence Company's public monitoring programs, which cover
subjects from GPS interference to internet outages. It gives them one format for findings, one set of words for
likelihood and confidence, and a linter that checks each finding for the fields that the nine tradecraft standards of US
Intelligence Community Directive (ICD) 203 need.

<a href="https://github.com/metacog-osint/tic-doctrine/blob/main/docs/crisis-leadup-replay.md"><img width="600"
src="https://raw.githubusercontent.com/metacog-osint/tic-doctrine/main/docs/crisis-leadup/crises-and-controls.svg"
alt="Dot chart of eight public sources at three time scales. It compares the share of crises and of control periods in
which each source moved beforehand. The widest gap is 31% to 0%, for Wikipedia views in the days before."></a>

*The chart shows how often public sources moved before crises and before matched controls. No difference passed the
test.*

## A forecast before and after correction

This made-up forecast says "very likely" for a probability of 70%. It names no alternative explanation, and it gives no
rule to score it by.

```json
"title": "GPS interference over the Gulf of Finland very likely continues through 6 November",
"kind": "forecast",
"probability": 0.7,
"likelihood_term": "very_likely",
```

The linter fails it under three standards (output shortened):

```text
$ python tic.py lint tests/fixtures/forecast-fails.geojson
  [FAIL] 2. Properly expresses and explains uncertainties ...
         ... error: likelihood_term should be 'likely' for probability 0.7
  [FAIL] 4. Incorporates analysis of alternatives: ...
         ... error: a judgment needs alternatives[]
  [FAIL] 8. Makes accurate judgments and assessments: ...
         ... error: forecast needs resolution.rule
Result: FAIL
```

These changes correct it, and it passes:

```diff
-"title": "GPS interference over the Gulf of Finland very likely continues through 6 November",
+"title": "GPS interference over the Gulf of Finland likely continues through 6 November",
-"likelihood_term": "very_likely",
+"likelihood_term": "likely",
+"alternatives": [
+  { "hypothesis": "A faulty receiver shows errors that are not there",
+    "tell_apart": "Other receivers show none in the same hours" }
+],
+"resolution": {
+  "rule": "Over 20% of aircraft show severe GPS error on at least 5 of 7 days",
+  "source": "the program's daily maps",
+  "resolve_by": "2026-11-07"
+},
```

```text
$ python tic.py lint tests/fixtures/forecast-passes.geojson
  ...
Result: PASS
```

The linter checks that the fields are present and agree with each other. It cannot tell whether an alternative is a
good one. The [Tradecraft page](https://theintelligence.company/tradecraft/) shows which fields carry each standard, and
the [crisis replay](https://github.com/metacog-osint/tic-doctrine/blob/main/docs/crisis-leadup-replay.md) describes the
test behind the chart.

## Quick start

The kit needs only Python 3.12 or later.

```sh
git clone https://github.com/metacog-osint/tic-doctrine.git
cd tic-doctrine
python tic.py lint tests/fixtures/good.geojson --doctrine templates/doctrine
```

The last command checks four example items and ends with `Result: PASS`.

## How the kit is checked

[Continuous integration](https://github.com/metacog-osint/tic-doctrine/actions/workflows/ci.yml) runs on every push and
pull request. On 30 December 2026 it ran 308 Python tests and a script that tests the JavaScript module. Its privacy
guard reads every tracked file for local paths, machine names and private file names.

## Programs that run the linter

The update workflows of nine programs lint each new feed and deploy it only when it passes (checked on 30 December
2026): [Blackout](https://blackout.theintelligence.company/) (internet and power outages),
[Cordon](https://cordon.theintelligence.company/) (travel, airspace and sea warnings),
[Elements](https://elements.theintelligence.company/) (natural hazards),
[Headwind](https://headwind.theintelligence.company/) (currencies, prices and sanctions),
[Launch](https://launch.theintelligence.company/) (rocket launches),
[Orbit](https://orbit.theintelligence.company/) (satellites),
[Relief](https://relief.theintelligence.company/) (humanitarian appeals),
[Undertow](https://undertow.theintelligence.company/) (influence operations) and
[Vis](https://vis.theintelligence.company/) (weather in conflict zones).
[Noisefloor](https://noisefloor.theintelligence.company/) (GPS interference) runs the linter from its own script and
keeps its last published feed when a new one fails.

## What is in the repository

|Path|Contents|
|---|---|
|`docs/`|The [feed contract](docs/feed-contract-v2.md), the [key to likelihood and confidence terms](docs/language-key.md), the [confidence rubric](docs/confidence-rubric.md), the [event ladder](docs/event-ladder.md) and the [history log format](docs/history-log.md)|
|`vocab/`, `schema/`|Word lists from published doctrine, the register of programs, and the contract as JSON Schema|
|`geo/`|Outlines of countries, US states and sea areas|
|`python/`, `js/`|The linter and other modules, without dependencies|
|`templates/`|The registers that a new program fills in|
|`tools/`|The sync, build and crisis replay scripts|
|`cards/`, `catalog/`, `corrections/`|Each program's method card and dataset list, and the log of published errors|

The [changelog](https://github.com/metacog-osint/tic-doctrine/blob/main/CHANGELOG.md) describes each version.

## Adopting the kit in a program

1. Run `python tools/sync.py ../<program>` in this repository. It copies the kit into the program's `doctrine/kit/`
   folder and records the version and file hashes in `KIT.json`.
2. Copy the [template registers](https://github.com/metacog-osint/tic-doctrine/tree/main/templates/doctrine) into the
   program's `doctrine/` folder, and fill in its requirements, indicators, assumptions and sources.
3. Run these commands in the program's workflow before it deploys:

   ```sh
   python doctrine/kit/tic.py kitcheck
   python doctrine/kit/tic.py registers doctrine
   python doctrine/kit/tic.py lint <feed>.geojson --doctrine doctrine
   ```

`kitcheck` fails when the copy was edited by hand. `python tic.py --help` lists the other commands.

## Adding the privacy guard to a program

The guard fails a pull request, or a push to `main`, that adds a local path, a machine name or a private file name. Save
this as `.github/workflows/privacy-guard.yml` in the program, with its own default branch in `branches`.

```yaml
name: privacy-guard
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  guard:
    uses: metacog-osint/tic-doctrine/.github/workflows/privacy-guard.yml@main
```

## Claims and licence

**Claims.** The suite takes as its checklist the analytic tradecraft standards that ICD 203 publishes, but the directive
binds Intelligence Community elements only, and nobody has certified or assessed the suite against it. This is an
independent, non-commercial research effort. Only released doctrine is cited.

Code: MIT. Vocabulary files restate public US government and allied publications, credited in each file.

## AI assistance

The Intelligence Company builds and maintains this repository with AI coding agents (Anthropic's Claude Code).
Automated tests run on each pull request.
